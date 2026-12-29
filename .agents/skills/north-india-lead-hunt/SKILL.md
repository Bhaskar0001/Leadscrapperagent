---
name: north-india-lead-hunt
description: Runs the 4-agent Lead Engine workflow strictly for UP, UK, HP, Haryana, and Punjab — keeping Schools (Labs, Robotics, Coding Curriculum & ERP) completely separate from Offline Coaching and Small Businesses. Use when the user asks to find, scrape, discover, or extract leads in North India.
---

# North India Lead Hunt (4-Agent Workflow)

Strictly target **only** these 5 states: `UP` (Uttar Pradesh), `UK` (Uttarakhand), `HP` (Himachal Pradesh), `HR` (Haryana), `PB` (Punjab). Never pull pan-India or Delhi-NCT border leaks.

## Project Location
`d:\Bhaskar Work Data\old website backup\rde\lead-engine`
Use its virtual environment Python: `.venv\Scripts\python.exe`

## Execution Sequence
1. **Agent 1 — Scout (`lead-scout` / `app.agents.scout`):**
   - Run `run_scout(run_id, states=..., cities=..., categories=..., max_per_query=...)`
   - Uses free **OpenStreetMap Overpass API** (plus optional Google Places / Serper keys if configured in Settings).
   - Follow up with `discover_missing_websites(run_id, limit=...)` powered by `ddgs` to find official websites for leads missing URLs/phones.
   - Always keep `school` track strictly K-12 (never mix IELTS, defence, IT training, or online coaching into Schools).
2. **Agent 2 — Validator (`lead-validator` / `app.agents.validator`):**
   - Run `run_validator(run_id=run_id)` using Google `phonenumbers`, `email-validator` + DNS MX checks, HTTP/SSL probe, and fuzzy deduplication (`RapidFuzz` or `difflib`).
   - Kill dummy names/phones, disposable emails, and duplicates.
3. **Agent 3 — Verifier (`lead-verifier` / `app.agents.verifier`):**
   - Run `run_verifier(run_id=run_id)` to concurrently crawl official websites, backfill rescued mobiles/emails, fingerprint tech stacks (`webtech`), audit SSL/mobile viewport/forms, detect school labs/robotics/coding/ERP or pure offline coaching, and write tailored **WhatsApp Openers & Email Drafts**.
4. **Agent 4 — Compiler (`lead-compiler` / `app.agents.compiler`):**
   - Run `run_compiler(run_id=run_id)` and export **two separate UTF-8 BOM CSVs**:
     - `generate_csv(track="school")` — Schools (Labs, Robotics & ERP)
     - `generate_csv(track="business")` — Offline Coaching & Small Businesses

## Compliance Rules
- Never bypass CAPTCHAs, anti-bot gates, or login walls.
- Use only public open data, respectful rate limits, and optional official API keys.

## Output Summary
Always report:
- New leads pulled, `VALID` / `PARTIAL` / `TRASH` counts, duplicates killed
- Websites discovered via `ddgs` + phones/emails rescued from sites
- `HOT` / `WARM` / `COLD` counts split by Schools vs Coaching/Business
- Clickable paths to the exported CSV sheets
