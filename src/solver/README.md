# REMAJU CAPTCHA solver proof of concept

This is an isolated experiment. It is **not** part of the refresh workflow, it never publishes data, and it is not used by `make test`. It contacts REMAJU and Google Gemini/Vertex AI, so run it only with authorization from the source operator.

The solver opens the listing in Chromium, solves the hCaptcha challenge through `hcaptcha-challenger`, saves the browser cookies to a private file, and then checks whether a plain `requests.Session` or a `curl_cffi` session with Chrome's TLS fingerprint can reuse those cookies. The answer to that last question decides whether this approach can be wired into the collector.

## Credentials

The solver supports two Gemini backends:

- `--auth api-key` (default): reads `GEMINI_API_KEY` from the environment or `.env`. This is the Gemini Developer API.
- `--auth vertex`: uses Application Default Credentials and Vertex AI, with no API key. This is the path intended for GitHub Actions through Workload Identity Federation.

`hcaptcha-challenger` uploads challenge images with the Developer API Files API. The Vertex adapter in `solver.py` sends the images inline instead, because Vertex AI does not support that Files API.

### Local Vertex AI

```sh
gcloud auth application-default login
make solver-vertex GOOGLE_CLOUD_PROJECT=<project> ARGS="--confirm --timeout 240"
```

The target mounts the ADC file read-only and runs the solver with `--auth vertex`. If the file is not at `~/.config/gcloud/application_default_credentials.json`, pass `ADC_FILE=<path>`.

The default is the `global` endpoint and `gemini-3.5-flash`, because the newest Gemini models are not served from every regional endpoint. Override them with `--location` and `--model`; `--model` applies to every solver role.

### API key

```sh
# put a Google AI Studio API key in GEMINI_API_KEY at the repo root
make solver-image
make solver ARGS="--confirm --timeout 240"
```

The key is validated before the solver contacts REMAJU.

## Setup

```sh
make solver-image
```

The image includes Chromium, `curl_cffi` for the TLS-impersonation probe, and the GPL-3.0 `hcaptcha-challenger`, which is why it is separate from the collector image and lockfile.

## Run

Headless mode is the default. Use `--headed` only on a machine with a display. The first run creates `var/private/solver/profile`; later runs reuse it, so the challenge may not appear every time.

Outputs are written under `var/private/solver/`:

- `report.json` is sanitized and safe to inspect. It contains no cookies, HTML, screenshots, or credentials. Its `requests_probe` and `curl_cffi_probe` fields show what each HTTP client received.
- `session.json` contains browser cookies and must stay private. Do not upload it or commit it.
- `profile/` is a persistent browser profile and must also stay private.

Exit codes:

- `0`: the browser listing worked and at least one HTTP client reused the cookies.
- `3`: the browser listing worked but both HTTP clients were rejected.
- `4`: the challenge was not solved or the browser failed.

## Results so far

Two live runs on 2026-12-01 and 2026-12-02 against the public listing:

- Radware served an hCaptcha challenge on the first run, and `hcaptcha-challenger` solved it through Vertex AI with `gemini-3.5-flash` on the `global` endpoint. The browser then reached the listing with 4 auction cards.
- Replaying the 44 saved cookies through a plain `requests.Session` was redirected back to `validate.perfdrive.com` and saw the CAPTCHA again.
- The second run reused the browser profile, needed no challenge, and reached the listing directly with 37 cookies. Both `requests` and `curl_cffi` with the `chrome145` TLS profile sent the same 20 applicable cookies, and both were redirected to the same CAPTCHA page.

The practical conclusion is that an integration cannot copy cookies into the existing `requests` collector, and Chrome TLS impersonation alone is not enough. The verification state that Radware needs is not fully contained in the cookies, so the browser has to stay in the loop. The production workflow remains unchanged.

## GCP infrastructure

Vertex AI, the `remaju-solver` service account, the GitHub OIDC workload identity pool and the monthly budget live in the separate Terraform repository [`enfasis/enfatizados`](https://github.com/enfasis/enfatizados), under `remaju-gcp/`. They use the HCP Terraform workspace `remaju-gcp` and create no service account keys.

The eventual workflow authenticates with repository variables, not secrets:

```yaml
permissions:
  contents: read
  id-token: write
steps:
  - uses: google-github-actions/auth@v3
    with:
      workload_identity_provider: ${{ vars.GCP_WORKLOAD_IDENTITY_PROVIDER }}
      service_account: ${{ vars.GCP_SERVICE_ACCOUNT }}
```

The WIF provider only accepts `refs/heads/main` in `mejorame/remaju`. The deployed project is `remaju-mejorame`; the budget is USD 5/month with alerts at 50%, 90% and 100%, and it is an alerting budget, not a hard spending cap.

## Isolation

The production `refresh.yml` still refuses to solve CAPTCHAs, and `browser_probe.py` still reports `captcha_solver_used: false`. Wiring the solver into collection is a separate decision that requires a successful proof of concept and an update to the existing workflow tests.
