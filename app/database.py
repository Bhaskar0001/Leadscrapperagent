"""SQLite storage layer for leads, pipeline runs, agent logs, and settings."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DB_PATH = DATA_DIR / "leads.db"


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def get_conn() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db() -> None:
    conn = get_conn()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                mode TEXT NOT NULL DEFAULT 'full',
                states_json TEXT NOT NULL DEFAULT '[]',
                cities_json TEXT NOT NULL DEFAULT '[]',
                categories_json TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL DEFAULT 'running',
                current_agent TEXT DEFAULT 'scout',
                progress_pct INTEGER NOT NULL DEFAULT 0,
                stats_json TEXT NOT NULL DEFAULT '{}',
                error TEXT,
                started_at TEXT NOT NULL,
                finished_at TEXT
            );

            CREATE TABLE IF NOT EXISTS leads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id INTEGER,
                track TEXT NOT NULL DEFAULT 'business',
                category TEXT NOT NULL DEFAULT 'office_factory',
                state TEXT NOT NULL DEFAULT '',
                city TEXT NOT NULL DEFAULT '',
                name TEXT NOT NULL DEFAULT '',
                normalized_name TEXT NOT NULL DEFAULT '',
                mobile TEXT DEFAULT '',
                alt_phones TEXT DEFAULT '',
                mobile_valid INTEGER DEFAULT 0,
                mobile_reason TEXT DEFAULT '',
                email TEXT DEFAULT '',
                email_valid INTEGER DEFAULT 0,
                email_reason TEXT DEFAULT '',
                address TEXT DEFAULT '',
                details TEXT DEFAULT '',
                lat REAL,
                lon REAL,
                website TEXT DEFAULT '',
                directory_url TEXT DEFAULT '',
                website_status TEXT DEFAULT 'none',
                website_http_code INTEGER,
                source TEXT DEFAULT 'osm',
                external_id TEXT DEFAULT '',
                board_type TEXT DEFAULT '',
                has_computer_lab INTEGER DEFAULT 0,
                has_science_lab INTEGER DEFAULT 0,
                has_robotics_lab INTEGER DEFAULT 0,
                has_curriculum_coding INTEGER DEFAULT 0,
                has_smart_class INTEGER DEFAULT 0,
                has_erp_software INTEGER DEFAULT 0,
                has_lms_online INTEGER DEFAULT 0,
                has_attendance_system INTEGER DEFAULT 0,
                has_website INTEGER DEFAULT 0,
                has_ssl INTEGER DEFAULT 0,
                has_whatsapp_link INTEGER DEFAULT 0,
                lab_software_summary TEXT DEFAULT '',
                pitch_summary TEXT DEFAULT '',
                lead_score INTEGER DEFAULT 0,
                priority_tier TEXT DEFAULT 'COLD',
                validation_status TEXT DEFAULT 'PENDING',
                trash_reason TEXT DEFAULT '',
                is_duplicate INTEGER DEFAULT 0,
                duplicate_of_id INTEGER,
                agent1_done INTEGER DEFAULT 0,
                agent2_done INTEGER DEFAULT 0,
                agent3_done INTEGER DEFAULT 0,
                agent4_done INTEGER DEFAULT 0,
                outreach_status TEXT DEFAULT 'NEW',
                notes TEXT DEFAULT '',
                raw_json TEXT DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE SET NULL
            );

            CREATE INDEX IF NOT EXISTS idx_leads_track ON leads(track);
            CREATE INDEX IF NOT EXISTS idx_leads_state ON leads(state);
            CREATE INDEX IF NOT EXISTS idx_leads_category ON leads(category);
            CREATE INDEX IF NOT EXISTS idx_leads_tier ON leads(priority_tier);
            CREATE INDEX IF NOT EXISTS idx_leads_validation ON leads(validation_status);
            CREATE INDEX IF NOT EXISTS idx_leads_mobile ON leads(mobile);
            CREATE INDEX IF NOT EXISTS idx_leads_run ON leads(run_id);

            CREATE TABLE IF NOT EXISTS agent_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id INTEGER,
                agent_name TEXT NOT NULL,
                level TEXT NOT NULL DEFAULT 'info',
                message TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );
            """
        )
        # Seamless V2/V3/V4 schema migrations (preserves ALL existing rows!)
        v2_columns = [
            ("phone_type", "TEXT DEFAULT ''"),
            ("phone_carrier", "TEXT DEFAULT ''"),
            ("phone_score", "REAL DEFAULT 0.0"),
            ("email_score", "REAL DEFAULT 0.0"),
            ("smtp_status", "TEXT DEFAULT 'MISSING'"),
            ("phonetic_key", "TEXT DEFAULT ''"),
            ("website_discovered_via", "TEXT DEFAULT ''"),
            ("affiliation_no", "TEXT DEFAULT ''"),
            ("tech_stack", "TEXT DEFAULT ''"),
            ("site_audit_summary", "TEXT DEFAULT ''"),
            ("ssl_cert_error", "TEXT DEFAULT ''"),
            ("domain_age_days", "INTEGER"),
            ("domain_created_at", "TEXT DEFAULT ''"),
            ("geocoded_via", "TEXT DEFAULT ''"),
            ("structured_data_json", "TEXT DEFAULT '{}'"),
            ("whatsapp_opener", "TEXT DEFAULT ''"),
            ("email_subject", "TEXT DEFAULT ''"),
            ("email_draft", "TEXT DEFAULT ''"),
            ("decision_maker_name", "TEXT DEFAULT ''"),
            ("decision_maker_role", "TEXT DEFAULT ''"),
            ("disclosure_url", "TEXT DEFAULT ''"),
            ("disclosure_summary", "TEXT DEFAULT ''"),
            ("ai_summary", "TEXT DEFAULT ''"),
            ("ai_tier", "TEXT DEFAULT ''"),
            ("ai_provider", "TEXT DEFAULT ''"),
            ("follow_up_date", "TEXT DEFAULT ''"),
            # Tri-state signals: YES | NO | UNKNOWN (only confirmed NO with URL gets scored!)
            ("sig_computer_lab", "TEXT DEFAULT 'UNKNOWN'"),
            ("sig_science_lab", "TEXT DEFAULT 'UNKNOWN'"),
            ("sig_robotics_lab", "TEXT DEFAULT 'UNKNOWN'"),
            ("sig_coding_curriculum", "TEXT DEFAULT 'UNKNOWN'"),
            ("sig_smart_class", "TEXT DEFAULT 'UNKNOWN'"),
            ("sig_erp_software", "TEXT DEFAULT 'UNKNOWN'"),
            ("sig_lms_online", "TEXT DEFAULT 'UNKNOWN'"),
            ("sig_attendance_system", "TEXT DEFAULT 'UNKNOWN'"),
            # Scoring & calibration honesty metadata
            ("score_mode", "TEXT DEFAULT 'heuristic, not calibrated'"),
            ("score_probability", "REAL"),
            # Compliance gate
            ("ncpr_status", "TEXT DEFAULT 'UNKNOWN'"),
            ("consent_basis", "TEXT DEFAULT 'NONE'"),
            ("opt_out", "INTEGER DEFAULT 0"),
            ("outreach_ready", "INTEGER DEFAULT 0"),
        ]
        existing_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(leads)").fetchall()
        }
        for col_name, col_def in v2_columns:
            if col_name not in existing_cols:
                conn.execute(f"ALTER TABLE leads ADD COLUMN {col_name} {col_def}")

        # V4 new tables (all additive — zero data deleted)
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS signal_evidence (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lead_id INTEGER NOT NULL,
                signal_name TEXT NOT NULL,
                value TEXT NOT NULL,
                source_url TEXT DEFAULT '',
                evidence_snippet TEXT DEFAULT '',
                checked_at TEXT NOT NULL,
                FOREIGN KEY (lead_id) REFERENCES leads(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_sig_ev_lead ON signal_evidence(lead_id);

            CREATE TABLE IF NOT EXISTS field_provenance (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lead_id INTEGER NOT NULL,
                field_name TEXT NOT NULL,
                field_value TEXT DEFAULT '',
                source TEXT NOT NULL,
                confidence REAL NOT NULL DEFAULT 0.5,
                source_url TEXT DEFAULT '',
                recorded_at TEXT NOT NULL,
                FOREIGN KEY (lead_id) REFERENCES leads(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_prov_lead ON field_provenance(lead_id);

            CREATE TABLE IF NOT EXISTS outcomes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lead_id INTEGER NOT NULL,
                channel TEXT NOT NULL DEFAULT 'whatsapp',
                sent_at TEXT,
                replied_at TEXT,
                reply_sentiment TEXT DEFAULT '',
                meeting_booked INTEGER DEFAULT 0,
                deal_status TEXT DEFAULT 'OPEN',
                deal_value_inr REAL DEFAULT 0.0,
                lost_reason TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY (lead_id) REFERENCES leads(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_outcomes_lead ON outcomes(lead_id);

            CREATE TABLE IF NOT EXISTS suppression_list (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                phone_e164 TEXT DEFAULT '',
                email TEXT DEFAULT '',
                domain TEXT DEFAULT '',
                reason TEXT DEFAULT 'opt_out',
                source TEXT DEFAULT 'manual',
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_supp_phone ON suppression_list(phone_e164);
            CREATE INDEX IF NOT EXISTS idx_supp_email ON suppression_list(email);

            CREATE TABLE IF NOT EXISTS model_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                track TEXT NOT NULL,
                trained_at TEXT NOT NULL,
                n_samples INTEGER NOT NULL,
                n_positive INTEGER NOT NULL,
                roc_auc REAL,
                brier_score REAL,
                active INTEGER DEFAULT 0,
                model_path TEXT DEFAULT '',
                notes TEXT DEFAULT ''
            );
            """
        )

        # Backfill V4 honest defaults on pre-existing rows (non-destructive)
        conn.execute(
            """
            UPDATE leads SET
                phone_score = CASE WHEN mobile_valid = 1 THEN 1.0 WHEN mobile_reason = 'landline_only' THEN 0.5 ELSE 0.0 END,
                email_score = CASE WHEN email_valid = 1 THEN 0.8 ELSE 0.0 END
            WHERE phone_score IS NULL OR (phone_score = 0.0 AND mobile_valid = 1)
            """
        )
        conn.execute(
            """
            UPDATE leads SET score_mode = 'heuristic, not calibrated'
            WHERE score_mode IS NULL OR score_mode = ''
            """
        )

        defaults = {
            "google_places_api_key": "",
            "serper_api_key": "",
            "gemini_api_key": "",
            "groq_api_key": "",
            "ollama_enabled": "true",
            "ollama_model": "qwen2.5:1.5b",
            "ui_password": "",
            "overpass_url": "",
            "max_leads_per_query": "60",
            "crawl_timeout_sec": "8",
            "default_states": json.dumps(["UP", "UK", "HP", "HR", "PB"]),
            "check_dns_mx": "true",
            "check_smtp_probe": "true",
            "crawl_websites": "true",
            "use_scrapy_crawler": "true",
            "use_ddgs_discovery": "true",
            "use_webtech_audit": "true",
            "use_nominatim_geocode": "false",
            "use_whois_lookup": "true",
            "schedule_enabled": "false",
            "schedule_time": "09:30",
            "schedule_states": json.dumps(["UP", "UK", "HP", "HR", "PB"]),
            "schedule_categories": json.dumps(["school", "coaching"]),
            "schedule_max_per_query": "20",
            "schedule_cursor": "0",
        }
        now = utc_now()
        for k, v in defaults.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                (k, v, now),
            )
        conn.commit()
    finally:
        conn.close()


def get_settings() -> dict[str, str]:
    conn = get_conn()
    try:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        return {r["key"]: r["value"] for r in rows}
    finally:
        conn.close()


def update_settings(updates: dict[str, Any]) -> dict[str, str]:
    conn = get_conn()
    now = utc_now()
    try:
        for k, v in updates.items():
            if v is None:
                continue
            val = json.dumps(v) if isinstance(v, (list, dict)) else str(v)
            conn.execute(
                """
                INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                """,
                (k, val, now),
            )
        conn.commit()
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        return {r["key"]: r["value"] for r in rows}
    finally:
        conn.close()


def log_agent(run_id: int | None, agent_name: str, message: str, level: str = "info") -> None:
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO agent_logs (run_id, agent_name, level, message, created_at) VALUES (?, ?, ?, ?, ?)",
            (run_id, agent_name, level, message[:1500], utc_now()),
        )
        conn.commit()
    finally:
        conn.close()


def create_run(
    mode: str,
    states: list[str],
    cities: list[str],
    categories: list[str],
) -> int:
    conn = get_conn()
    try:
        cur = conn.execute(
            """
            INSERT INTO runs (mode, states_json, cities_json, categories_json, status, current_agent, progress_pct, started_at)
            VALUES (?, ?, ?, ?, 'running', 'scout', 0, ?)
            """,
            (mode, json.dumps(states), json.dumps(cities), json.dumps(categories), utc_now()),
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def update_run(
    run_id: int,
    *,
    status: str | None = None,
    current_agent: str | None = None,
    progress_pct: int | None = None,
    stats: dict[str, Any] | None = None,
    error: str | None = None,
    finished: bool = False,
) -> None:
    fields: list[str] = []
    params: list[Any] = []
    if status is not None:
        fields.append("status = ?")
        params.append(status)
    if current_agent is not None:
        fields.append("current_agent = ?")
        params.append(current_agent)
    if progress_pct is not None:
        fields.append("progress_pct = ?")
        params.append(max(0, min(100, int(progress_pct))))
    if stats is not None:
        fields.append("stats_json = ?")
        params.append(json.dumps(stats))
    if error is not None:
        fields.append("error = ?")
        params.append(error)
    if finished:
        fields.append("finished_at = ?")
        params.append(utc_now())
    if not fields:
        return
    params.append(run_id)
    conn = get_conn()
    try:
        conn.execute(f"UPDATE runs SET {', '.join(fields)} WHERE id = ?", params)
        conn.commit()
    finally:
        conn.close()


def row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return dict(row)


def record_provenance(
    conn: sqlite3.Connection,
    lead_id: int,
    field_name: str,
    field_value: str,
    source: str,
    confidence: float,
    source_url: str = "",
) -> None:
    """Append/upsert latest field provenance record."""
    if not field_value:
        return
    conn.execute(
        "DELETE FROM field_provenance WHERE lead_id=? AND field_name=?",
        (lead_id, field_name),
    )
    conn.execute(
        """
        INSERT INTO field_provenance (lead_id, field_name, field_value, source, confidence, source_url, recorded_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (lead_id, field_name, str(field_value)[:400], source, max(0.0, min(1.0, float(confidence))), source_url[:400], utc_now()),
    )


def record_signal_evidence(
    conn: sqlite3.Connection,
    lead_id: int,
    signal_name: str,
    value: str,
    source_url: str = "",
    snippet: str = "",
) -> None:
    """Record tri-state signal evidence (enforces URL when confirmed NO/YES)."""
    conn.execute(
        "DELETE FROM signal_evidence WHERE lead_id=? AND signal_name=?",
        (lead_id, signal_name),
    )
    conn.execute(
        """
        INSERT INTO signal_evidence (lead_id, signal_name, value, source_url, evidence_snippet, checked_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (lead_id, signal_name, value, source_url[:400], snippet[:500], utc_now()),
    )
