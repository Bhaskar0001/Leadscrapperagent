"""Safe backups & data-only exports/restores. Never deletes existing lead history."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.database import DATA_DIR, DB_PATH, get_conn, utc_now

BACKUPS_DIR = DATA_DIR / "backups"


def _ts_slug() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")


def ensure_backups_dir() -> Path:
    BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
    return BACKUPS_DIR


def export_data_only_json() -> dict[str, Any]:
    """Return a clean pure-data JSON dictionary of all leads (no logs/runs noise)."""
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM leads ORDER BY id ASC").fetchall()
        leads = [dict(r) for r in rows]
        return {
            "exported_at": utc_now(),
            "format": "lead_engine_data_only_v3",
            "lead_count": len(leads),
            "leads": leads,
        }
    finally:
        conn.close()


def create_backup(label: str = "manual") -> dict[str, Any]:
    """Create both a safe SQLite snapshot (.db) and a portable data-only JSON backup (.json)."""
    ensure_backups_dir()
    safe_label = "".join(c for c in label.lower() if c.isalnum() or c in ("-", "_"))[:24] or "manual"
    stamp = _ts_slug()

    db_file = BACKUPS_DIR / f"leads_{stamp}_{safe_label}.db"
    json_file = BACKUPS_DIR / f"leads_data_{stamp}_{safe_label}.json"

    # Safe online SQLite backup (works even while WAL server is running!)
    src = get_conn()
    try:
        dst = sqlite3.connect(str(db_file))
        try:
            src.backup(dst)
        finally:
            dst.close()
        total = src.execute("SELECT COUNT(*) c FROM leads").fetchone()["c"]
        clean = src.execute("SELECT COUNT(*) c FROM leads WHERE validation_status != 'TRASH'").fetchone()["c"]
        payload = {
            "exported_at": utc_now(),
            "label": safe_label,
            "format": "lead_engine_data_only_v3",
            "lead_count": total,
            "clean_count": clean,
            "leads": [dict(r) for r in src.execute("SELECT * FROM leads ORDER BY id ASC").fetchall()],
        }
    finally:
        src.close()

    json_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    # Keep last 30 auto backups so disk never fills up (never touch manual backups!)
    auto_files = sorted(BACKUPS_DIR.glob("*_auto_*.json"))
    if len(auto_files) > 30:
        for old in auto_files[:-30]:
            try:
                old.unlink()
            except OSError:
                pass
    auto_dbs = sorted(BACKUPS_DIR.glob("*_auto_*.db"))
    if len(auto_dbs) > 30:
        for old in auto_dbs[:-30]:
            try:
                old.unlink()
            except OSError:
                pass

    return {
        "db_file": db_file.name,
        "json_file": json_file.name,
        "lead_count": total,
        "clean_count": clean,
        "created_at": utc_now(),
    }


def list_backups() -> list[dict[str, Any]]:
    ensure_backups_dir()
    items: list[dict[str, Any]] = []
    for p in sorted(BACKUPS_DIR.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
        if p.suffix.lower() not in (".json", ".db"):
            continue
        st = p.stat()
        kind = "data_json" if p.suffix.lower() == ".json" else "sqlite_db"
        items.append(
            {
                "filename": p.name,
                "kind": kind,
                "size_kb": round(st.st_size / 1024, 1),
                "modified_at": datetime.fromtimestamp(st.st_mtime, timezone.utc).replace(microsecond=0).isoformat(),
            }
        )
    return items


def resolve_backup_path(filename: str) -> Path:
    safe_name = Path(filename).name
    p = (BACKUPS_DIR / safe_name).resolve()
    if BACKUPS_DIR.resolve() not in p.parents or not p.exists():
        raise FileNotFoundError("Backup file not found.")
    return p


def restore_json_additive(payload: dict[str, Any]) -> dict[str, Any]:
    """Merge leads from a data-only JSON backup WITHOUT deleting existing leads."""
    leads = payload.get("leads") if isinstance(payload, dict) else None
    if not isinstance(leads, list):
        raise ValueError("Invalid JSON backup format — expected {'leads': [...]}.")

    # Always snapshot current DB before restoring!
    create_backup("pre_restore")

    conn = get_conn()
    stats = {"inserted": 0, "skipped_existing": 0}
    try:
        cols_info = conn.execute("PRAGMA table_info(leads)").fetchall()
        valid_cols = {r["name"] for r in cols_info if r["name"] != "id"}

        for row in leads:
            if not isinstance(row, dict):
                continue
            name = (row.get("name") or "").strip()
            state = (row.get("state") or "").strip()
            city = (row.get("city") or "").strip()
            if not name:
                continue

            # Check existing by (source, external_id) or (normalized_name, city, state)
            ext_id = (row.get("external_id") or "").strip()
            src = (row.get("source") or "backup_restore").strip()
            exists = None
            if ext_id:
                exists = conn.execute(
                    "SELECT id FROM leads WHERE source=? AND external_id=? LIMIT 1",
                    (src, ext_id),
                ).fetchone()
            if not exists:
                norm = (row.get("normalized_name") or "").strip()
                if norm:
                    exists = conn.execute(
                        "SELECT id FROM leads WHERE normalized_name=? AND lower(city)=lower(?) AND state=? LIMIT 1",
                        (norm, city, state),
                    ).fetchone()
            if exists:
                stats["skipped_existing"] += 1
                continue

            insert_data = {k: v for k, v in row.items() if k in valid_cols}
            insert_data.setdefault("created_at", utc_now())
            insert_data["updated_at"] = utc_now()
            # Drop FK run_id if referenced run doesn't exist in this DB
            if insert_data.get("run_id"):
                has_run = conn.execute("SELECT 1 FROM runs WHERE id=?", (insert_data["run_id"],)).fetchone()
                if not has_run:
                    insert_data["run_id"] = None
            if insert_data.get("duplicate_of_id"):
                insert_data["duplicate_of_id"] = None

            col_names = list(insert_data.keys())
            placeholders = ",".join("?" for _ in col_names)
            conn.execute(
                f"INSERT INTO leads ({', '.join(col_names)}) VALUES ({placeholders})",
                [insert_data[c] for c in col_names],
            )
            stats["inserted"] += 1
        conn.commit()
    finally:
        conn.close()
    return stats
