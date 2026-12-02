"""Isolated CAPTCHA solver proof of concept for REMAJU.

This tool is not used by the production refresh workflow and never publishes data.
It exists to measure whether a browser-solved session can be reused by requests.
"""

import argparse
import asyncio
import json
import mimetypes
import os
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import requests
from selectolax.lexbor import LexborHTMLParser as HTMLParser

COLLECTOR = Path(__file__).resolve().parents[1] / "collector"
if str(COLLECTOR) not in sys.path:
    sys.path.insert(0, str(COLLECTOR))

from utils.archive import utc_now, write_json  # noqa: E402
from utils.debugger import diagnostic_error, diagnostic_url  # noqa: E402
from utils.verification import detect_verification  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
VAR = ROOT / "var"
LIST_URL = "https://remaju.pj.gob.pe/remaju/pages/publico/remateExterno.xhtml"
LIST_FORM = "formBuscarRemateExterno"
LIST_ID = "formBuscarRemateExterno:listaRemate"
DEFAULT_USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36"
DEFAULT_IMPERSONATE = "chrome145"
DEFAULT_VERTEX_LOCATION = "global"
DEFAULT_VERTEX_MODEL = "gemini-3.5-flash"
SUBMIT_SELECTORS = ('input[type="submit"]', 'button[type="submit"]', 'button:has-text("Continuar")', 'button:has-text("Verificar")', 'button:has-text("Submit")')
READY = f"""() => !!document.querySelector('form[id="{LIST_FORM}"]')"""
CARDS = f"""() => document.querySelectorAll('[id="{LIST_ID}"] .card.azul').length > 0"""


def inspect_html(html: str, url: str, status: int) -> dict[str, Any]:
    tree = HTMLParser(html)
    verification = detect_verification(html, status, url)
    host = urlsplit(url).hostname or ""
    form = tree.css_first(f'form[id="{LIST_FORM}"]') is not None if host == urlsplit(LIST_URL).hostname else False
    cards = len(tree.css(f'[id="{LIST_ID}"] .card.azul'))
    return {
        "url": diagnostic_url(url),
        "http_status": status,
        "listing_form": form,
        "listing_available": form and cards > 0 and verification is None,
        "cards": cards,
        "verification": verification,
    }


def page_urls(page: Any) -> list[str]:
    hosts = []
    for frame in page.frames:
        host = urlsplit(frame.url).hostname
        if host and host not in hosts:
            hosts.append(host)
    return hosts


async def page_summary(page: Any) -> dict[str, Any]:
    summary: dict[str, Any] = {"url": diagnostic_url(page.url), "title": "", "frames": page_urls(page), "buttons": [], "inputs": 0, "forms": 0}
    try:
        summary["title"] = (await page.title())[:200]
    except Exception:
        pass
    try:
        summary["forms"] = await page.locator("form").count()
        summary["inputs"] = await page.locator("input").count()
    except Exception:
        pass
    for selector in ('button', 'input[type="submit"]'):
        try:
            locator = page.locator(selector)
            count = await locator.count()
            for index in range(min(count, 10)):
                item = locator.nth(index)
                value = (await item.get_attribute("value")) or (await item.inner_text())
                text = " ".join((value or "").split())[:80]
                if text:
                    summary["buttons"].append(text)
        except Exception:
            continue
    return summary


async def observe(page: Any, phase: str, response: Any, report: dict[str, Any]) -> dict[str, Any]:
    html = await page.content()
    status = getattr(response, "status", 0) if response is not None else 0
    observation = inspect_html(html, page.url, status)
    observation["phase"] = phase
    report["observations"].append(observation)
    return observation


def load_api_key() -> str:
    value = os.environ.get("GEMINI_API_KEY", "").strip()
    if value:
        return value
    for path in (Path.cwd() / ".env", ROOT / ".env"):
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            key, separator, item = line.partition("=")
            if separator and key.strip() == "GEMINI_API_KEY":
                item = item.strip().strip('"').strip("'")
                if item:
                    return item
    raise ValueError("GEMINI_API_KEY not found in the environment or .env")


def validate_api_key(api_key: str) -> None:
    from google import genai

    client = genai.Client(api_key=api_key)
    models = client.models.list()
    next(iter(models), None)


def validate_vertex(project: str) -> str:
    import google.auth
    from google.auth.transport.requests import Request

    credentials, detected = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    if not credentials.valid:
        credentials.refresh(Request())
    resolved = project or detected or ""
    if not resolved:
        raise ValueError("GOOGLE_CLOUD_PROJECT or --project is required for --auth vertex")
    return resolved


def resolve_model(args: argparse.Namespace) -> str:
    if args.model:
        return args.model
    return DEFAULT_VERTEX_MODEL if args.auth == "vertex" else ""


def install_vertex_provider(project: str, location: str) -> None:
    from google import genai
    from google.genai import types
    from hcaptcha_challenger.tools.internal.providers.gemini import GeminiProvider, extract_first_json_block
    from pydantic import BaseModel
    from tenacity import retry, stop_after_attempt, wait_fixed

    def client(self: Any) -> Any:
        if self._client is None:
            self._client = genai.Client(vertexai=True, project=project, location=location)
        return self._client

    @retry(stop=stop_after_attempt(3), wait=wait_fixed(3), reraise=True)
    async def generate_with_images(self: Any, *, images: list[Path], response_schema: Any, user_prompt: str | None = None, description: str | None = None, **kwargs: Any) -> Any:
        parts = []
        for image in images:
            path = Path(image)
            if not path.exists():
                continue
            mime_type = mimetypes.guess_type(path.name)[0] or "image/png"
            parts.append(types.Part.from_bytes(data=path.read_bytes(), mime_type=mime_type))
        if user_prompt:
            parts.append(types.Part.from_text(text=user_prompt))
        contents = [types.Content(role="user", parts=parts)]
        config = types.GenerateContentConfig(
            system_instruction=description,
            media_resolution=types.MediaResolution.MEDIA_RESOLUTION_HIGH,
            response_mime_type="application/json",
            response_schema=response_schema,
        )
        self._set_thinking_config(config)
        self._response = await self.client.aio.models.generate_content(model=self._model, contents=contents, config=config)
        if self._response.parsed:
            parsed = self._response.parsed
            if isinstance(parsed, BaseModel):
                return response_schema(**parsed.model_dump())
            if isinstance(parsed, dict):
                return response_schema(**parsed)
        if response_text := self._response.text:
            json_data = extract_first_json_block(response_text)
            if json_data:
                return response_schema(**json_data)
        raise ValueError(f"Failed to parse response: {response_text}")

    GeminiProvider.client = property(client)
    GeminiProvider.generate_with_images = generate_with_images


def apply_cookies(session: requests.Session, document: dict[str, Any]) -> None:
    session.headers.update(document.get("headers") or {})
    for cookie in document.get("cookies") or []:
        name = cookie.get("name")
        value = cookie.get("value")
        if not name or value is None:
            continue
        expires = cookie.get("expires")
        session.cookies.set(
            name,
            value,
            domain=cookie.get("domain") or None,
            path=cookie.get("path") or "/",
            secure=bool(cookie.get("secure")),
            expires=expires if isinstance(expires, int) and expires > 0 else None,
        )


def apply_curl_cookies(session: Any, document: dict[str, Any]) -> None:
    session.headers.update(document.get("headers") or {})
    for cookie in document.get("cookies") or []:
        name = cookie.get("name")
        value = cookie.get("value")
        if not name or value is None:
            continue
        session.cookies.set(
            name,
            value,
            domain=cookie.get("domain") or "",
            path=cookie.get("path") or "/",
            secure=bool(cookie.get("secure")),
        )


def probe_curl_cffi(document: dict[str, Any], timeout: float = 30) -> dict[str, Any]:
    from curl_cffi import requests as curl_requests

    session = curl_requests.Session(impersonate=DEFAULT_IMPERSONATE)
    try:
        apply_curl_cookies(session, document)
        response = session.get(LIST_URL, timeout=timeout, allow_redirects=True)
        observation = inspect_html(response.text, str(response.url), response.status_code)
        return {
            "http_status": response.status_code,
            "final_url": diagnostic_url(str(response.url)),
            "listing_available": observation["listing_available"],
            "cards": observation["cards"],
            "verification": observation["verification"],
            "bytes": len(response.content),
        }
    except Exception as error:
        return {"error": {"type": type(error).__name__, "message": diagnostic_error(error)}}
    finally:
        session.close()


def probe_requests(document: dict[str, Any], timeout: float = 30) -> dict[str, Any]:
    session = requests.Session()
    apply_cookies(session, document)
    try:
        response = session.get(LIST_URL, timeout=(10, timeout), allow_redirects=True)
        observation = inspect_html(response.text, response.url, response.status_code)
        return {
            "http_status": response.status_code,
            "final_url": diagnostic_url(response.url),
            "listing_available": observation["listing_available"],
            "cards": observation["cards"],
            "verification": observation["verification"],
            "bytes": len(response.content),
        }
    except Exception as error:
        return {"error": {"type": type(error).__name__, "message": diagnostic_error(error)}}
    finally:
        session.close()


async def wait_for_listing(page: Any, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            if await page.evaluate(READY):
                return True
        except Exception:
            pass
        await page.wait_for_timeout(750)
    return False


async def wait_for_cards(page: Any, seconds: float = 15) -> bool:
    try:
        await page.wait_for_function(CARDS, timeout=seconds * 1000)
        return True
    except Exception:
        return False


async def submit_verification(page: Any) -> str | None:
    for selector in SUBMIT_SELECTORS:
        try:
            locator = page.locator(selector).first
            if await locator.count() and await locator.is_visible():
                await locator.click(timeout=5000)
                return selector
        except Exception:
            continue
    return None


async def solve_captcha(page: Any, api_key: str, args: argparse.Namespace, report: dict[str, Any]) -> bool:
    from hcaptcha_challenger.agent import AgentConfig, AgentV

    if args.auth == "vertex":
        install_vertex_provider(args.project, args.location)
        api_key = "vertex"
    model = resolve_model(args)
    models = {
        name: model
        for name in ("IMAGE_CLASSIFIER_MODEL", "SPATIAL_POINT_REASONER_MODEL", "SPATIAL_PATH_REASONER_MODEL", "CHALLENGE_CLASSIFIER_MODEL")
        if model
    }
    config = AgentConfig(
        GEMINI_API_KEY=api_key,
        RETRY_ON_FAILURE=False,
        EXECUTION_TIMEOUT=args.timeout,
        RESPONSE_TIMEOUT=60.0,
        **models,
        cache_dir=args.workdir / "cache",
        challenge_dir=args.workdir / "challenge",
        captcha_response_dir=args.workdir / "captcha",
    )
    agent = AgentV(page=page, agent_config=config)
    report["captcha_solver_used"] = True
    await agent.robotic_arm.click_checkbox()
    signal = await agent.wait_for_challenge()
    report["challenge_signal"] = getattr(signal, "value", str(signal))
    report["challenge_passed"] = report["challenge_signal"] == "success" or bool(agent.cr_list)
    return report["challenge_passed"]


async def capture_session(page: Any, context: Any) -> dict[str, Any]:
    cookies = await context.cookies()
    user_agent = await page.evaluate("() => navigator.userAgent")
    language = await page.evaluate("() => navigator.language || 'es-PE'")
    return {
        "schema_version": 1,
        "created_at": utc_now(),
        "source": "remaju-captcha-solver",
        "verified": True,
        "url": diagnostic_url(page.url),
        "user_agent": user_agent,
        "headers": {
            "User-Agent": user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": f"{language},es;q=0.9,en;q=0.8",
        },
        "cookies": [
            {key: cookie.get(key) for key in ("name", "value", "domain", "path", "expires", "httpOnly", "secure", "sameSite")}
            for cookie in cookies
        ],
    }


def write_session(path: Path, document: dict[str, Any]) -> None:
    write_json(path, document)
    path.chmod(0o600)


async def browser_flow(args: argparse.Namespace, api_key: str, report: dict[str, Any]) -> None:
    from playwright.async_api import async_playwright

    async with async_playwright() as playwright:
        context = await playwright.chromium.launch_persistent_context(
            user_data_dir=str(args.profile),
            headless=not args.headed,
            args=["--disable-dev-shm-usage", "--no-sandbox"],
            locale="es-PE",
            timezone_id="America/Lima",
            viewport={"width": 1366, "height": 900},
            user_agent=args.user_agent or DEFAULT_USER_AGENT,
        )
        try:
            page = context.pages[0] if context.pages else await context.new_page()
            page.set_default_timeout(30000)
            response = await page.goto(LIST_URL, wait_until="domcontentloaded", timeout=60000)
            initial = await observe(page, "initial", response, report)
            report["verification"] = initial["verification"]
            if not initial["listing_available"] and (initial["verification"] or {}).get("kind") != "captcha":
                await page.wait_for_timeout(3000)
                initial = await observe(page, "after-wait", response, report)
            if initial["listing_available"]:
                report["status"] = "listing-accessible-without-solve"
            elif (initial["verification"] or {}).get("kind") == "captcha":
                report["captcha_detected"] = True
                try:
                    passed = await solve_captcha(page, api_key, args, report)
                except Exception as error:
                    report["status"] = "solver-failed"
                    report["error"] = {"type": type(error).__name__, "message": diagnostic_error(error)}
                    passed = False
                if passed:
                    await wait_for_listing(page, 15)
                    if "perfdrive.com" in page.url:
                        report["submit_selector"] = await submit_verification(page)
                        await wait_for_listing(page, 15)
                    await wait_for_cards(page, 15)
                    current = await observe(page, "after-solve", None, report)
                    report["verification"] = current["verification"]
                    if current["listing_available"]:
                        report["status"] = "solved"
                    else:
                        report["status"] = "blocked"
                        report["page"] = await page_summary(page)
                elif report["status"] != "solver-failed":
                    report["status"] = "blocked"
                    report["page"] = await page_summary(page)
            else:
                report["status"] = "blocked" if initial["verification"] else "unexpected-page"
                report["page"] = await page_summary(page)
            if report["status"] in {"solved", "listing-accessible-without-solve"}:
                document = await capture_session(page, context)
                write_session(args.output, document)
                report["session_written"] = True
                report["session_path"] = str(args.output)
                report["cookie_count"] = len(document["cookies"])
                report["requests_probe"] = probe_requests(document, args.timeout)
                report["curl_cffi_probe"] = probe_curl_cffi(document, args.timeout)
        finally:
            await context.close()


async def run(args: argparse.Namespace, api_key: str, report: dict[str, Any]) -> None:
    report["started_at"] = utc_now()
    try:
        await browser_flow(args, api_key, report)
    except Exception as error:
        report["status"] = "browser-failed"
        report["error"] = {"type": type(error).__name__, "message": diagnostic_error(error)}


def finalize(report: dict[str, Any]) -> None:
    report["finished_at"] = utc_now()
    if report["status"] in {"solved", "listing-accessible-without-solve"}:
        probes = (report.get("requests_probe"), report.get("curl_cffi_probe"))
        reusable = any((probe or {}).get("listing_available") for probe in probes)
        report["session_reusable"] = reusable
        report["exit_code"] = 0 if reusable else 3
    else:
        report["session_reusable"] = False
        report["exit_code"] = 4


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Solve REMAJU source verification and test session reuse. Use only with authorization.")
    parser.add_argument("--confirm", action="store_true", help="Confirm that source access has been authorized")
    parser.add_argument("--headed", action="store_true", help="Show the browser window instead of running headless")
    parser.add_argument("--auth", choices=("api-key", "vertex"), default="api-key", help="Gemini credential source")
    parser.add_argument("--project", default=os.environ.get("GOOGLE_CLOUD_PROJECT", ""), help="GCP project for Vertex AI")
    parser.add_argument("--location", default=os.environ.get("GOOGLE_CLOUD_LOCATION", DEFAULT_VERTEX_LOCATION), help="Vertex AI location")
    parser.add_argument("--model", default="", help="Override every Gemini model used by the solver")
    parser.add_argument("--timeout", type=float, default=180, help="Challenge and request timeout in seconds")
    parser.add_argument("--user-agent", default="", help="Override the browser user agent")
    parser.add_argument("--output", type=Path, default=VAR / "private/solver/session.json", help="Private session file for the collector")
    parser.add_argument("--report", type=Path, default=VAR / "private/solver/report.json", help="Sanitized solver report")
    parser.add_argument("--profile", type=Path, default=VAR / "private/solver/profile", help="Persistent browser profile")
    parser.add_argument("--workdir", type=Path, default=VAR / "private/solver/work", help="Challenge cache directory")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if not args.confirm:
        raise SystemExit("Refusing to contact the source without --confirm; use only with authorized access")
    report: dict[str, Any] = {
        "started_at": None,
        "finished_at": None,
        "status": "failed",
        "publishable": False,
        "captcha_detected": False,
        "captcha_solver_used": False,
        "challenge_passed": False,
        "verification": None,
        "auth": args.auth,
        "model": resolve_model(args) or "library-default",
        "session_written": False,
        "session_reusable": False,
        "requests_probe": None,
        "curl_cffi_probe": None,
        "observations": [],
        "notice": "Experimental. Not used by the production refresh and never publishes data. Use only with authorization from the source operator.",
    }
    try:
        api_key = ""
        if args.auth == "vertex":
            args.project = validate_vertex(args.project)
            report["project"] = args.project
            report["location"] = args.location
        else:
            api_key = load_api_key()
            validate_api_key(api_key)
        asyncio.run(run(args, api_key, report))
    except Exception as error:
        report["status"] = "failed"
        report["error"] = {"type": type(error).__name__, "message": diagnostic_error(error)}
    finally:
        finalize(report)
        write_json(args.report, report)
        print(json.dumps(report, ensure_ascii=False))
    raise SystemExit(report["exit_code"])


if __name__ == "__main__":
    main()
