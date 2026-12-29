# Lead Engine V3 — 5-Agent Open-Source Lead Intelligence Dashboard

100% free, local, open-source 5-agent lead generation, validation, CBSE Mandatory Disclosure PDF parsing, tech-stack audit, AI pitch writer, backup manager, and CSV export dashboard tailored for **UP, UK, HP, Haryana, and Punjab**.

## Setup on a New Laptop (3 Steps)
```powershell
git clone https://github.com/Bhaskar0001/Leadscrapperagent.git
cd Leadscrapperagent
```
1. Double-click **`setup_other_laptop.bat`** (creates `.venv`, installs all packages + Playwright Chromium).
2. Double-click **`start.bat`** — opens **http://127.0.0.1:8765**.
3. Open this folder in Antigravity to automatically load the 4 included custom skills under `.agents/skills/`.

All previously collected leads (`data/leads.db`), snapshots (`data/backups/`), and exported CSVs (`exports/`) are already included.

## The 5 Agents
1. **Agent 1 — Scout (`app/agents/scout.py`)**: Extracts leads strictly in `UP`, `UK`, `HP`, `HR`, `PB` from **OpenStreetMap Overpass API**, auto-discovers missing official websites via **`ddgs`** (free, no API key), supports **CSV Upload** (incl. CBSE/UDISE+ headers), and optional Google Places / Serper API keys. Keeps K-12 Schools strictly separated from Coaching & Small Businesses.
2. **Agent 2 — Validator (`app/agents/validator.py`)**: Uses Google **`phonenumbers` (`libphonenumber`)**, **`email-validator`** + live **DNS MX**, HTTP/SSL reachability, and **`RapidFuzz`** fuzzy deduplication to kill dummy/trash leads and tag `VALID`, `PARTIAL`, or `TRASH`.
3. **Agent 3 — Verifier (`app/agents/verifier.py`)**: 4-worker concurrent crawler with **Playwright Chromium** fallback for JS sites, **Tech Stack Fingerprinter**, **Site Audit** (SSL, mobile viewport, load time, forms, WhatsApp), **CBSE Mandatory Public Disclosure HTML/PDF parser (`pypdf`)**, and **Decision-Maker (Principal/Director/Founder) extractor**.
4. **Agent 4 — Compiler (`app/agents/compiler.py`)**: Scores conversion (`0–100`), assigns `HOT` / `WARM` / `COLD` / `TRASH`, and exports separate Excel-ready UTF-8 BOM CSV sheets (`Schools` vs `Coaching & Business` vs `All Clean`).
5. **Agent 5 — AI Analyst (`app/agents/analyst.py`)**: Optional free-tier **Gemini** or **Groq** API analyst (zero RAM overhead!) with smart deterministic fallback when no keys are set.

## Included Extras
- **Additive Scraping + Auto-Backups (`app/backups.py`)**: New scrapes never delete old data; auto-backup snapshots (`.db` + data-only `.json`) run before every scrape & trash purge.
- **1-Page Printable Gap Audit Report (PDF)**: Click `Audit Report (PDF)` inside any Lead Drawer.
- **Daily Auto-Scheduler (`app/scheduler.py`)**: Toggle daily additive city rotation right from **Run 5 Agents**.
- **Optional Free Phone Access (`share_phone.bat`)**: Set a UI Password in **Settings**, then run `share_phone.bat` (Cloudflare Tunnel).
- **4 Custom Antigravity Skills (`.agents/skills/`)**: `north-india-lead-hunt`, `school-robotics-erp-audit`, `lead-csv-cleaner`, `cold-pitch-writer`.

## Security Note
Never commit real API keys! API keys saved in Settings live inside your local SQLite DB — keep them out of public repos if you ever add real keys.
