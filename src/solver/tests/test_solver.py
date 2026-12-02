import json
import stat
import sys

import requests

from solver import (
    LIST_FORM,
    LIST_ID,
    LIST_URL,
    apply_cookies,
    apply_curl_cookies,
    finalize,
    inspect_html,
    load_api_key,
    parse_args,
    resolve_model,
    write_session,
)


def listing(cards: int = 2) -> str:
    body = "".join('<div class="card azul"></div>' for _ in range(cards))
    return f'<form id="{LIST_FORM}"></form><div id="{LIST_ID}">{body}</div>'


def test_listing_selectors_match_the_source_markup():
    assert LIST_FORM == "formBuscarRemateExterno"
    assert LIST_ID == "formBuscarRemateExterno:listaRemate"


def test_listing_requires_cards_and_the_expected_form():
    result = inspect_html(listing(2), LIST_URL, 200)
    assert result["listing_form"] is True
    assert result["listing_available"] is True
    assert result["cards"] == 2
    assert result["verification"] is None


def test_listing_without_cards_is_not_available():
    result = inspect_html(f'<form id="{LIST_FORM}"></form><div id="{LIST_ID}"></div>', LIST_URL, 200)
    assert result["listing_form"] is True
    assert result["listing_available"] is False
    assert result["cards"] == 0


def test_captcha_is_detected_and_the_query_is_redacted():
    result = inspect_html('<div class="h-captcha"></div>', "https://validate.perfdrive.com/?token=private-token", 200)
    assert result["verification"]["provider"] == "hcaptcha"
    assert result["verification"]["kind"] == "captcha"
    assert result["listing_available"] is False
    assert "private-token" not in json.dumps(result)


def test_cookies_and_headers_are_loaded_into_requests():
    document = {
        "headers": {"User-Agent": "test-agent", "Accept-Language": "es-PE"},
        "cookies": [
            {"name": "session", "value": "private", "domain": "remaju.pj.gob.pe", "path": "/", "secure": True},
            {"name": "session-cookie", "value": "private", "domain": ".pj.gob.pe", "path": "/", "expires": -1},
        ],
    }
    session = requests.Session()
    apply_cookies(session, document)
    assert session.headers["User-Agent"] == "test-agent"
    assert session.headers["Accept-Language"] == "es-PE"
    cookies = {cookie.name: cookie for cookie in session.cookies}
    assert cookies["session"].value == "private"
    assert cookies["session"].secure is True
    assert cookies["session-cookie"].expires is None


def test_curl_cookies_and_headers_are_loaded():
    from curl_cffi import requests as curl_requests

    document = {
        "headers": {"User-Agent": "test-agent", "Accept-Language": "es-PE"},
        "cookies": [
            {"name": "session", "value": "private", "domain": "remaju.pj.gob.pe", "path": "/", "secure": True},
            {"name": "session-cookie", "value": "private", "domain": ".pj.gob.pe", "path": "/"},
        ],
    }
    session = curl_requests.Session(impersonate="chrome145")
    apply_curl_cookies(session, document)
    assert session.headers["User-Agent"] == "test-agent"
    assert session.headers["Accept-Language"] == "es-PE"
    cookies = {cookie.name: cookie for cookie in session.cookies.jar}
    assert cookies["session"].value == "private"
    assert cookies["session"].secure is True
    assert cookies["session-cookie"].domain == ".pj.gob.pe"
    session.close()


def test_finalize_accepts_either_probe():
    report = {"status": "solved", "requests_probe": {"listing_available": False}, "curl_cffi_probe": {"listing_available": True}}
    finalize(report)
    assert report["exit_code"] == 0
    assert report["session_reusable"] is True


def test_finalize_reports_when_both_probes_fail():
    report = {"status": "solved", "requests_probe": {"listing_available": False}, "curl_cffi_probe": {"listing_available": False}}
    finalize(report)
    assert report["exit_code"] == 3
    assert report["session_reusable"] is False


def test_api_key_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "from-environment")
    assert load_api_key() == "from-environment"


def test_session_file_is_private(tmp_path):
    path = tmp_path / "session.json"
    document = {"cookies": [{"name": "session", "value": "private"}]}
    write_session(path, document)
    assert json.loads(path.read_text()) == document
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_vertex_defaults_to_the_global_endpoint_and_a_current_model(monkeypatch):
    monkeypatch.delenv("GOOGLE_CLOUD_LOCATION", raising=False)
    monkeypatch.setattr(sys, "argv", ["solver.py", "--auth", "vertex"])
    args = parse_args()
    assert args.location == "global"
    assert resolve_model(args) == "gemini-3.5-flash"
    args.auth = "api-key"
    assert resolve_model(args) == ""


def test_vertex_provider_inlines_challenge_images(monkeypatch, tmp_path):
    import asyncio

    import google.genai
    from hcaptcha_challenger.tools.internal.providers.gemini import GeminiProvider
    from pydantic import BaseModel

    from solver import install_vertex_provider

    class Answer(BaseModel):
        ok: bool

    calls = []

    class FakeModels:
        async def generate_content(self, **kwargs):
            calls.append(kwargs)

            class Response:
                parsed = Answer(ok=True)
                text = '{"ok": true}'

            return Response()

    class FakeClient:
        aio = type("Aio", (), {"models": FakeModels()})()

        def __init__(self, **kwargs):
            self.kwargs = kwargs

    monkeypatch.setattr(google.genai, "Client", FakeClient)
    install_vertex_provider("test-project", "global")
    image = tmp_path / "challenge.png"
    image.write_bytes(b"not-a-real-png")
    provider = GeminiProvider(api_key="vertex", model="gemini-3.5-flash")
    answer = asyncio.run(provider.generate_with_images(images=[image], response_schema=Answer, user_prompt="solve", description="system"))
    assert answer.ok is True
    assert calls[0]["model"] == "gemini-3.5-flash"
    assert calls[0]["contents"][0].parts[0].inline_data.mime_type == "image/png"

    monkeypatch.setattr(sys, "argv", ["solver.py", "--auth", "vertex", "--project", "test-project", "--model", "gemini-3.5-flash"])
    args = parse_args()
    assert args.auth == "vertex"
    assert args.project == "test-project"
    assert args.model == "gemini-3.5-flash"
