# Lead Engine V4 — Honest, Free, Local Lead Intelligence Agent

100% free, local, open-source 5-agent lead intelligence system for **UP, UK, HP, Haryana, and Punjab** — keeping **K-12 Schools (Labs, Robotics & ERP)** strictly separated from **Offline Coaching & Small Businesses**.

No fabricated conversion rates. No required paid APIs. Full provenance, tri-state evidence signals, outcome tracking, compliance gating, and safe additive backups.

---

## Quick Start (Windows)
```powershell
git clone https://github.com/Bhaskar0001/Leadscrapperagent.git
cd Leadscrapperagent
```
1. Double-click **`setup_other_laptop.bat`** (creates `.venv`, installs pinned packages + Playwright Chromium).
2. Double-click **`start.bat`** → opens **http://127.0.0.1:8765**.
3. Optional read-only SQLite browser: double-click **`start_datasette.bat`** → opens **http://127.0.0.1:8766**.
4. Optional free HTTPS phone access: set a **UI Password** in Settings, then double-click **`share_phone.bat`**.

---

## Real Accuracy & Honesty Guarantees
- **Tri-state gap signals (`YES` / `NO` / `UNKNOWN`):** Only confirmed `NO` signals with a recorded crawl URL & timestamp in `signal_evidence` are scored. Missing websites stay `UNKNOWN`.
- **Contact quality split:** `phone_score` (0–1) and `email_score` (0–1) are tracked separately. A lead is `VALID` **only** if the phone passes `phonenumbers` type checks; email alone yields `PARTIAL`.
- **SMTP `RCPT TO` probing (no mail sent):** Includes random-address catch-all detection (`UNCERTAIN_CATCHALL`). Note: many Indian residential ISPs block outbound TCP port `25`; when blocked, status is recorded honestly as `UNCHECKED_PORT25`.
- **Strict SSL verification:** Restored (`verify=True`). Certificate errors are recorded as an audit flag (`ssl_cert_error`).
- **Fitted scoring vs. prior:** Scoring stays explicitly labeled **`heuristic, not calibrated`** until at least **30 logged outcomes** exist per track (`school` vs `business`). At 30+, `scikit-learn` fits calibrated `LogisticRegression` (isotonic) on a 25% holdout split and reports real ROC-AUC & Brier score.
- **Compliance gate:** TRAI's NCPR/DND registry has no free public bulk API (CAPTCHA-gated / registered telemarketer access only). `ncpr_status` defaults to `UNKNOWN` unless updated via imported official/user DND CSVs. Exports exclude suppressed/opted-out rows and tag `OUTREACH_READY` only when non-suppressed, phone valid, not DND, and a `consent_basis` is recorded.
- **Per-field provenance:** Source (`osm`, `crawl`, `pdf_or_crawl`, `whois`, `csv_upload`, etc.) and confidence (`0–1`) saved in `field_provenance` and exported to CSV.

---

## Dependencies & Verified Licenses (Pinned in `requirements.txt`)

| Package | Version | License | Purpose |
| --- | --- | --- | --- |
| `fastapi` | `0.170.1` | MIT | Local REST API server |
| `uvicorn` | `0.58.0` | BSD-3-Clause | ASGI server |
| `httpx` | `0.29.0` | BSD-3-Clause | HTTP client (strict SSL `verify=True`) |
| `beautifulsoup4` | `4.15.0` | MIT | HTML parsing |
| `python-multipart` | `0.0.37` | Apache-2.0 | CSV/JSON file uploads |
| `ddgs` | `9.16.3` | MIT | Free official website discovery |
| `geopy` | `2.5.0` | MIT | Rate-limited (`1 req/s`) Nominatim geocoding |
| `phonenumbers` | `9.0.46` | Apache-2.0 | Google `libphonenumber` type/carrier validation |
| `email-validator` | `2.4.0` | Unlicense | RFC + IDN email normalization & validation |
| `dnspython` | `2.9.2` | ISC | DNS MX / A record verification |
| `disposable-email-domains` | `0.0.308` | MIT | Community disposable domain blocklist |
| `rapidfuzz` | `4.0.1` | MIT | Fuzzy dedup & outcome matching |
| `jellyfish` | `1.3.0` | MIT | Metaphone phonetic blocking & Jaro-Winkler |
| `scrapy` | `2.20.0` | BSD-3-Clause | Polite spider (`ROBOTSTXT_OBEY=True`, AutoThrottle, per-domain=1) |
| `scrapy-playwright` | `0.0.48` | BSD-3-Clause | JS rendering integration for Scrapy |
| `playwright` | `1.66.1` | Apache-2.0 | Headless Chromium for SPA/React websites |
| `trafilatura` | `2.4.0` | Apache-2.0 | Clean main-text extraction |
| `extruct` | `0.18.0` | BSD-3-Clause | JSON-LD / microdata / OpenGraph extraction |
| `pdfplumber` | `0.11.11` | MIT | Table extraction for CBSE Mandatory Disclosure PDFs |
| `pypdf` | `7.4.2` | BSD-3-Clause | Lightweight PDF fallback |
| `python-whois` | `0.9.6` | MIT | Domain registration age signal |
| `scikit-learn` | `1.10.0` | BSD-3-Clause | Calibrated logistic regression (`isotonic`) |
| `ollama` | `0.6.5` | MIT | Optional local offline LLM AI Analyst backend |
| `reportlab` | `5.2.0` | BSD-3-Clause | Branded PDF gap audit reports |
| `datasette` | `0.65.7` | Apache-2.0 | Read-only SQLite browser |
| `apscheduler` | `3.11.4` | MIT | Additive daily auto-scheduler |

### Packages Explicitly Skipped
- **`python-Wappalyzer` (0.3.1)** — skipped (**GPL-3.0**, unmaintained since 2020).
- **`enthec/webappanalyzer` JSON** — skipped (**GPL-3.0**). Uses our clean MIT-compatible in-repo fingerprint ruleset instead.
- **`whoisit` (4.1.0)** — skipped (**unspecified license** on PyPI); replaced by `python-whois==0.9.6` (MIT).
- **`camelot-py` (2.3.0, MIT)** — omitted to avoid ~100 MB OpenCV/pandas footprint on 8 GB laptops; `pdfplumber` handles PDF table extraction cleanly.

---

## Explicitly NOT Added (And Why)
- **Justdial, IndiaMART, and Google Maps HTML scraping:** Prohibited by their Terms of Service and gated by anti-bot measures. Use only official APIs (e.g., optional Google Places API free monthly credit), public open data (OpenStreetMap, UDISE+, CBSE lists), and user-provided CSVs.
- **Personal email-harvesting OSINT tools (`theHarvester`, `holehe`, etc.):** Collect personal contact details without consent; excluded for ethics and compliance.
- **Required paid APIs:** Everything runs free and locally; optional keys (Google Places, Serper, Gemini, Groq) are strictly opt-in.

---

## Running Acceptance Tests
```powershell
.\.venv\Scripts\python.exe tests\test_acceptance.py
```
Reports precision & recall on a labeled 50-lead fixture (phone, email, website-live, decision maker), verifies the confirmed-`NO` URL invariant, verifies zero row loss on `data/leads.db`, and tests offline execution with Ollama disabled.
