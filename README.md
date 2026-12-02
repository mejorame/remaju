# remaju

A collector for Peru's REMAJU judicial auction listings and a static web explorer for the collected data.

## Data

- [Explorer](https://remaju.mejora.me/)
- [Available auctions (JSON)](https://data.remaju.mejora.me/available.json)
- [Auction history (JSON)](https://data.remaju.mejora.me/history.json)

## Usage

Everything runs through the Makefile:

```sh
make help
```

## Source verification

Blocked refreshes preserve published data and record the verification provider in the run trace and Actions summary. A separate, credential-free Chromium job checks whether normal browser navigation works and whether an explicit CAPTCHA is present.

This diagnostic never solves CAPTCHAs, resumes collection, or publishes data. Its `browser-verification-*` artifact contains only `browser-probe.json`, without browser cookies, page HTML, or screenshots.

A successful diagnostic job means it completed its diagnosis, including identifying a verification block; it does not mean the refresh recovered. Blocked refreshes still fail and preserve published data. Browser errors and unexpected responses still fail the diagnostic. Request authorized automated access from the source operator rather than bypassing a CAPTCHA or repeatedly rerunning collection.

## Experimental CAPTCHA solver

`src/solver/` contains an isolated, manual proof of concept. It is not part of the refresh workflow, never publishes data, and requires an explicit `--confirm`. It exists to measure whether a browser-solved session can be reused by the collector. See `src/solver/README.md`. Use it only with authorization from the source operator.

Live runs solved and reached the listing in Chromium, but replaying the saved cookies through plain `requests` and through `curl_cffi` with Chrome's TLS fingerprint was redirected back to the verification page. The browser state, not just the cookies, is required, so the production collector is unchanged.
