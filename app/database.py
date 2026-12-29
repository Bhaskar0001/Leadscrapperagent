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
        # Seamless V2/V3 schema migrations (preserves ALL existing leads!)
        v2_columns = [
            ("phone_type", "TEXT DEFAULT ''"),
            ("website_discovered_via", "TEXT DEFAULT ''"),
            ("affiliation_no", "TEXT DEFAULT ''"),
            ("tech_stack", "TEXT DEFAULT ''"),
            ("site_audit_summary", "TEXT DEFAULT ''"),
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
        ]
        existing_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(leads)").fetchall()
        }
        for col_name, col_def in v2_columns:
            if col_name not in existing_cols:
                conn.execute(f"ALTER TABLE leads ADD COLUMN {col_name} {col_def}")

        defaults = {
            "google_places_api_key": "",
            "serper_api_key": "",
            "gemini_api_key": "",
            "groq_api_key": "",
            "ui_password": "",
            "overpass_url": "",
            "max_leads_per_query": "60",
            "crawl_timeout_sec": "8",
            "default_states": json.dumps(["UP", "UK", "HP", "HR", "PB"]),
            "check_dns_mx": "true",
            "crawl_websites": "true",
            "use_ddgs_discovery": "true",
            "use_webtech_audit": "true",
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
