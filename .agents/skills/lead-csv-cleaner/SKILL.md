---
name: lead-csv-cleaner
description: Cleans, deduplicates, validates, enriches, and scores any raw user-provided CSV (including CBSE SARAS or UDISE+ exports) through Lead Engine Agents 2, 3, and 4, strictly keeping UP, UK, HP, Haryana, and Punjab leads and exporting separate Excel-ready CSVs.
---

# Lead CSV Cleaner & Enricher

Use this skill when the user shares or points to a messy CSV file (e.g., CBSE SARAS, UDISE+, public directory export, or personal call sheet).

## Workflow
1. Run `import_csv_leads(csv_bytes, default_state=..., default_category=...)` from `d:\Bhaskar Work Data\old website backup\rde\lead-engine` using `.venv\Scripts\python.exe`.
   - Confirm headers like `Name`/`schname`, `aff_no`/`udise_code`, `Phone`/`Mobile`, `Email`, `Address`/`pincode`, `Website`, `State`, `Category` map cleanly.
   - Explicitly reject rows whose `state` is outside `UP`, `UK`, `HP`, `HR`, `PB`.
2. Optionally run `discover_missing_websites(run_id, limit=...)` via `ddgs` if rows lack official website URLs.
3. Run `run_validator()` (Google `libphonenumber`, `email-validator` + DNS MX, HTTP/SSL probe, fuzzy deduplication).
4. Run `run_verifier()` (website crawl, contact backfill, `webtech` audit, gap analysis, WhatsApp/email drafts).
5. Run `run_compiler()` and export separate Excel-ready UTF-8 BOM CSVs:
   - `track="school"` for K-12 schools
   - `track="business"` for coaching & small businesses

## Quality Report
Report before/after counts: raw rows → imported → out-of-region dropped → duplicates killed → dummy/trash killed → `VALID` / `PARTIAL` → phones/emails rescued → `HOT` / `WARM` / `COLD` → clickable exported CSV paths.
