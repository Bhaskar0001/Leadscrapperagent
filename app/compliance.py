"""Compliance gate: NCPR/DND status, consent basis, opt-out & persistent suppression list.

Note on NCPR/DND: India's TRAI NCPR registry has no free public bulk API (CAPTCHA-gated
single lookup / registered telemarketer access only). We never bypass CAPTCHAs.
Statuses default honestly to `UNKNOWN` unless verified via user-imported official DND list.
"""

from __future__ import annotations

import csv
import io
import re
from typing import Any

from app.database import get_conn, utc_now

VALID_NCPR = {"UNKNOWN", "CLEAR", "DND_REGISTERED"}
VALID_CONSENT = {"NONE", "PUBLIC_BUSINESS_INQUIRY", "INBOUND", "EXPLICIT"}


def _norm_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) >= 10:
        return "+91" + digits[-10:]
    return ""


def _norm_domain(url_or_domain: str) -> str:
    d = (url_or_domain or "").lower().strip()
    d = re.sub(r"^https?://", "", d).split("/")[0].split(":")[0]
    return re.sub(r"^www\.", "", d)


def add_suppression(
    *,
    phone: str = "",
    email: str = "",
    domain: str = "",
    reason: str = "opt_out",
    source: str = "manual",
) -> dict[str, Any]:
    ph = _norm_phone(phone)
    em = (email or "").strip().lower()
    dom = _norm_domain(domain)
    if not (ph or em or dom):
        raise ValueError("Provide at least a phone, email, or domain to suppress.")

    conn = get_conn()
    try:
        conn.execute(
            """
            INSERT INTO suppression_list (phone_e164, email, domain, reason, source, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (ph, em, dom, reason[:120], source[:60], utc_now()),
        )
        # Immediately reflect opt_out & outreach_ready=0 on matching leads
        if ph:
            last10 = ph[-10:]
            conn.execute(
                "UPDATE leads SET opt_out=1, outreach_ready=0, updated_at=? WHERE replace(replace(replace(mobile,' ',''),'-',''),'+','') LIKE ?",
                (utc_now(), f"%{last10}"),
            )
        if em:
            conn.execute(
                "UPDATE leads SET opt_out=1, outreach_ready=0, updated_at=? WHERE lower(email)=?",
                (utc_now(), em),
            )
        if dom:
            conn.execute(
                "UPDATE leads SET opt_out=1, outreach_ready=0, updated_at=? WHERE lower(website) LIKE ?",
                (utc_now(), f"%{dom}%"),
            )
        conn.commit()
        return {"phone_e164": ph, "email": em, "domain": dom, "reason": reason, "source": source}
    finally:
        conn.close()


def list_suppression() -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM suppression_list ORDER BY id DESC LIMIT 500").fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def delete_suppression(supp_id: int) -> bool:
    conn = get_conn()
    try:
        cur = conn.execute("DELETE FROM suppression_list WHERE id=?", (supp_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def get_suppression_sets(conn) -> tuple[set[str], set[str], set[str]]:
    rows = conn.execute("SELECT phone_e164, email, domain FROM suppression_list").fetchall()
    phones = {r["phone_e164"][-10:] for r in rows if r["phone_e164"]}
    emails = {r["email"].lower() for r in rows if r["email"]}
    domains = {r["domain"].lower() for r in rows if r["domain"]}
    return phones, emails, domains


def is_lead_suppressed(lead: dict[str, Any], supp_sets: tuple[set[str], set[str], set[str]]) -> bool:
    if lead.get("opt_out"):
        return True
    phones, emails, domains = supp_sets
    mob_digits = re.sub(r"\D", "", lead.get("mobile") or "")
    if len(mob_digits) >= 10 and mob_digits[-10:] in phones:
        return True
    em = (lead.get("email") or "").strip().lower()
    if em and em in emails:
        return True
    dom = _norm_domain(lead.get("website") or "")
    if dom and dom in domains:
        return True
    return False


def evaluate_outreach_ready(lead: dict[str, Any], supp_sets: tuple[set[str], set[str], set[str]]) -> tuple[int, str]:
    """Return (outreach_ready 0/1, reason).

    Strict compliance gate:
      - Must NOT be TRASH, opted out, or on suppression_list
      - Must NOT be DND_REGISTERED
      - Must have a passing valid phone (`mobile_valid=1`) for WhatsApp/SMS outreach
      - Must have a recorded non-NONE consent basis
    """
    if lead.get("validation_status") == "TRASH" or lead.get("is_duplicate"):
        return 0, "trash_or_duplicate"
    if is_lead_suppressed(lead, supp_sets):
        return 0, "suppressed_or_opt_out"
    if (lead.get("ncpr_status") or "UNKNOWN") == "DND_REGISTERED":
        return 0, "dnd_registered"
    if not lead.get("mobile_valid"):
        return 0, "phone_not_valid"
    if (lead.get("consent_basis") or "NONE") == "NONE":
        return 0, "missing_consent_basis"
    return 1, "outreach_ready"


def refresh_all_compliance() -> dict[str, Any]:
    conn = get_conn()
    stats = {"checked": 0, "outreach_ready": 0, "blocked": 0}
    try:
        supp = get_suppression_sets(conn)
        rows = conn.execute("SELECT * FROM leads").fetchall()
        now = utc_now()
        for r in rows:
            d = dict(r)
            ready, _reason = evaluate_outreach_ready(d, supp)
            conn.execute("UPDATE leads SET outreach_ready=?, updated_at=? WHERE id=?", (ready, now, d["id"]))
            stats["checked"] += 1
            if ready:
                stats["outreach_ready"] += 1
            else:
                stats["blocked"] += 1
        conn.commit()
        return stats
    finally:
        conn.close()


def import_dnd_csv(csv_bytes: bytes) -> dict[str, Any]:
    """Import an official/user-provided NCPR/DND registry CSV (columns: phone/mobile, optional status)."""
    text = csv_bytes.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    conn = get_conn()
    stats = {"processed": 0, "marked_dnd": 0, "marked_clear": 0}
    try:
        for row in reader:
            low = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
            raw_phone = low.get("phone") or low.get("mobile") or low.get("number") or next(iter(low.values()), "")
            ph = _norm_phone(raw_phone)
            if not ph:
                continue
            status_raw = (low.get("status") or low.get("dnd") or low.get("ncpr") or "DND_REGISTERED").upper()
            is_dnd = any(k in status_raw for k in ("DND", "YES", "1", "REGISTERED", "BLOCK", "OPT"))
            last10 = ph[-10:]
            stats["processed"] += 1
            if is_dnd:
                conn.execute(
                    "UPDATE leads SET ncpr_status='DND_REGISTERED', outreach_ready=0, updated_at=? WHERE replace(replace(replace(mobile,' ',''),'-',''),'+','') LIKE ?",
                    (utc_now(), f"%{last10}"),
                )
                conn.execute(
                    "INSERT INTO suppression_list (phone_e164, reason, source, created_at) VALUES (?, 'ncpr_dnd', 'dnd_csv', ?)",
                    (ph, utc_now()),
                )
                stats["marked_dnd"] += 1
            else:
                conn.execute(
                    "UPDATE leads SET ncpr_status='CLEAR', updated_at=? WHERE replace(replace(replace(mobile,' ',''),'-',''),'+','') LIKE ?",
                    (utc_now(), f"%{last10}"),
                )
                stats["marked_clear"] += 1
        conn.commit()
    finally:
        conn.close()
    refresh_all_compliance()
    return stats
