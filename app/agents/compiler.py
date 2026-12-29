"""Agent 4: Compiler — Scores conversion likelihood, tiers HOT/WARM/COLD/TRASH & builds separate CSV sheets."""

from __future__ import annotations

import csv
import io
from typing import Any

from app.config import CATEGORIES, TARGET_STATES
from app.database import get_conn, log_agent, utc_now


def compute_score(row: dict[str, Any]) -> tuple[int, str]:
    if row.get("validation_status") == "TRASH" or row.get("is_duplicate"):
        return 0, "TRASH"

    score = 0
    # 1. Reachability (can you actually call/WhatsApp/email them?)
    if row.get("mobile_valid"):
        score += 26
    elif row.get("mobile_reason") == "landline_only":
        score += 10

    if row.get("email_valid"):
        score += 12

    if row.get("has_whatsapp_link"):
        score += 6

    web_status = row.get("website_status") or "none"
    if web_status == "live":
        score += 6
    elif web_status == "http_only":
        score += 4

    # 2. High-value buying gap signals
    track = row.get("track") or "business"
    cat = row.get("category") or ""

    if track == "school":
        if not row.get("has_erp_software"):
            score += 18
        if not row.get("has_robotics_lab"):
            score += 16
        if not row.get("has_curriculum_coding"):
            score += 8
        if not row.get("has_computer_lab") or not row.get("has_science_lab"):
            score += 7
        board = (row.get("board_type") or "").upper()
        if any(b in board for b in ("CBSE", "ICSE", "IB", "PRIVATE")):
            score += 7
        if web_status in ("live", "http_only") and not row.get("has_erp_software"):
            score += 5  # active school website with no ERP = clear budget + clear gap
    elif cat == "coaching":
        if not row.get("has_lms_online"):
            score += 24
        if web_status in ("none", "dead", "http_only"):
            score += 12
        if row.get("mobile_valid"):
            score += 6
    else:
        if not row.get("has_erp_software"):
            score += 20
        if not row.get("has_attendance_system"):
            score += 8
        if web_status in ("none", "dead", "http_only"):
            score += 12
        if row.get("address") and len(row["address"]) >= 12:
            score += 4

    # Penalty when neither valid mobile nor valid email exists
    if not row.get("mobile_valid") and not row.get("email_valid"):
        score = min(score, 44)

    score = max(0, min(100, score))

    if score >= 70:
        tier = "HOT"
    elif score >= 45:
        tier = "WARM"
    else:
        tier = "COLD"

    return score, tier


def run_compiler(run_id: int | None = None, lead_ids: list[int] | None = None) -> dict[str, Any]:
    """Run Agent 4: compute scores & priority tiers across leads."""
    conn = get_conn()
    stats = {"compiled": 0, "hot": 0, "warm": 0, "cold": 0, "trash": 0, "schools": 0, "business": 0}
    try:
        if lead_ids:
            placeholders = ",".join("?" for _ in lead_ids)
            rows = conn.execute(f"SELECT * FROM leads WHERE id IN ({placeholders})", lead_ids).fetchall()
        else:
            rows = conn.execute("SELECT * FROM leads ORDER BY id ASC").fetchall()

        now = utc_now()
        for row in rows:
            d = dict(row)
            score, tier = compute_score(d)
            conn.execute(
                "UPDATE leads SET lead_score=?, priority_tier=?, agent4_done=1, updated_at=? WHERE id=?",
                (score, tier, now, d["id"]),
            )
            stats["compiled"] += 1
            stats[tier.lower()] += 1
            if tier != "TRASH":
                if d["track"] == "school":
                    stats["schools"] += 1
                else:
                    stats["business"] += 1
        conn.commit()
    finally:
        conn.close()

    log_agent(
        run_id,
        "compiler",
        f"Agent 4 complete: {stats['compiled']} scored -> {stats['hot']} HOT, {stats['warm']} WARM, "
        f"{stats['cold']} COLD, {stats['trash']} TRASH | Ready to export ({stats['schools']} Schools, {stats['business']} Coaching/Biz).",
    )
    return stats


def _yn_status(flag: int | None, web_status: str) -> str:
    if web_status in ("none", "dead"):
        return "Unverified (No Site)"
    return "Mentioned" if flag else "Not Found"


def generate_csv(
    *,
    track: str = "all",  # "school" | "business" | "all"
    states: list[str] | None = None,
    categories: list[str] | None = None,
    tiers: list[str] | None = None,
    validation: str | None = None,
    search: str | None = None,
    include_trash: bool = False,
    minimal: bool = False,
) -> tuple[str, str, int]:
    """Generate UTF-8 BOM CSV text (Excel-ready). Returns (filename, csv_text, row_count)."""
    where = []
    params: list[Any] = []

    if track in ("school", "business"):
        where.append("track = ?")
        params.append(track)

    if states:
        valid_st = [s for s in states if s in TARGET_STATES]
        if valid_st:
            where.append(f"state IN ({','.join('?' for _ in valid_st)})")
            params.extend(valid_st)

    if categories:
        valid_cat = [c for c in categories if c in CATEGORIES]
        if valid_cat:
            where.append(f"category IN ({','.join('?' for _ in valid_cat)})")
            params.extend(valid_cat)

    if tiers:
        valid_t = [t.upper() for t in tiers if t.upper() in ("HOT", "WARM", "COLD", "TRASH")]
        if valid_t:
            where.append(f"priority_tier IN ({','.join('?' for _ in valid_t)})")
            params.extend(valid_t)

    if validation:
        where.append("validation_status = ?")
        params.append(validation.upper())
    elif not include_trash:
        where.append("validation_status != 'TRASH'")

    if search and search.strip():
        q = f"%{search.strip()}%"
        where.append("(name LIKE ? OR city LIKE ? OR address LIKE ? OR mobile LIKE ? OR email LIKE ? OR pitch_summary LIKE ?)")
        params.extend([q, q, q, q, q, q])

    sql = "SELECT * FROM leads"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY lead_score DESC, validation_status ASC, state ASC, city ASC, name ASC"

    conn = get_conn()
    try:
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()

    buf = io.StringIO()
    writer = csv.writer(buf)

    if minimal:
        headers = [
            "Business / School Name",
            "Mobile",
            "Email",
            "Details & Address",
            "Website",
            "Has Lab / Software / Gap",
            "What to Pitch & Build",
            "State",
            "Category",
            "Validation Status",
            "Lead Score",
        ]
    elif track == "school":
        headers = [
            "Business / School Name",
            "Mobile",
            "Email",
            "Details & Address",
            "Website",
            "Has Lab / Software / Gap",
            "What to Pitch & Build",
            "State",
            "Category",
            "Validation Status",
            "Lead Score",
            "Priority Tier",
            "Board / Type",
            "Robotics / STEM Lab",
            "Coding Curriculum",
            "Computer Lab",
            "Science Lab",
            "School ERP / Portal",
            "Smart Class",
            "Decision Maker",
            "Role",
            "AI Tier",
            "AI Summary",
            "Disclosure URL",
            "Disclosure Summary",
            "Tech Stack",
            "Site Audit",
            "WhatsApp Opener",
            "Email Subject",
            "Email Draft",
            "Phone Type",
            "Affiliation / UDISE",
            "WhatsApp Link",
            "Follow-Up Date",
            "Source",
            "Outreach Status",
        ]
    else:
        headers = [
            "Business / School Name",
            "Mobile",
            "Email",
            "Details & Address",
            "Website",
            "Has Lab / Software / Gap",
            "What to Pitch & Build",
            "State",
            "Category",
            "Validation Status",
            "Lead Score",
            "Priority Tier",
            "Decision Maker",
            "AI Tier",
            "AI Summary",
            "Website Status",
            "Tech Stack",
            "Site Audit",
            "WhatsApp Opener",
            "Email Subject",
            "Email Draft",
            "Phone Type",
            "WhatsApp Link",
            "Follow-Up Date",
            "Source",
            "Outreach Status",
        ]

    writer.writerow(headers)

    for r in rows:
        d = dict(r)
        details_addr = " | ".join(
            p for p in [d.get("address") or "", d.get("details") or ""] if p
        )
        web = d.get("website") or "None"
        cat_label = CATEGORIES.get(d.get("category", ""), {}).get("label", d.get("category", ""))
        st_name = f"{d.get('state', '')} ({TARGET_STATES.get(d.get('state', ''), {}).get('name', '')})"

        base = [
            d.get("name", ""),
            d.get("mobile") or "",
            d.get("email") or "",
            details_addr,
            web,
            d.get("lab_software_summary") or "",
            d.get("pitch_summary") or "",
            st_name,
            cat_label,
            d.get("validation_status", ""),
            d.get("lead_score", 0),
        ]

        if minimal:
            writer.writerow(base)
        elif track == "school":
            ws = d.get("website_status") or "none"
            writer.writerow(
                base
                + [
                    d.get("priority_tier", ""),
                    d.get("board_type") or "Unknown",
                    _yn_status(d.get("has_robotics_lab"), ws),
                    _yn_status(d.get("has_curriculum_coding"), ws),
                    _yn_status(d.get("has_computer_lab"), ws),
                    _yn_status(d.get("has_science_lab"), ws),
                    _yn_status(d.get("has_erp_software"), ws),
                    _yn_status(d.get("has_smart_class"), ws),
                    d.get("decision_maker_name") or "",
                    d.get("decision_maker_role") or "",
                    d.get("ai_tier") or "",
                    d.get("ai_summary") or "",
                    d.get("disclosure_url") or "",
                    d.get("disclosure_summary") or "",
                    d.get("tech_stack") or "",
                    d.get("site_audit_summary") or "",
                    d.get("whatsapp_opener") or "",
                    d.get("email_subject") or "",
                    d.get("email_draft") or "",
                    d.get("phone_type") or "",
                    d.get("affiliation_no") or "",
                    "Yes" if d.get("has_whatsapp_link") else "No",
                    d.get("follow_up_date") or "",
                    d.get("source", ""),
                    d.get("outreach_status", "NEW"),
                ]
            )
        else:
            writer.writerow(
                base
                + [
                    d.get("priority_tier", ""),
                    d.get("decision_maker_name") or "",
                    d.get("ai_tier") or "",
                    d.get("ai_summary") or "",
                    d.get("website_status", "none"),
                    d.get("tech_stack") or "",
                    d.get("site_audit_summary") or "",
                    d.get("whatsapp_opener") or "",
                    d.get("email_subject") or "",
                    d.get("email_draft") or "",
                    d.get("phone_type") or "",
                    "Yes" if d.get("has_whatsapp_link") else "No",
                    d.get("follow_up_date") or "",
                    d.get("source", ""),
                    d.get("outreach_status", "NEW"),
                ]
            )

    prefix = "schools_labs_robotics_erp" if track == "school" else (
        "coaching_business_software" if track == "business" else "all_leads"
    )
    filename = f"{prefix}_{'_'.join(states) if states else 'UP_UK_HP_HR_PB'}.csv"
    # Prepend UTF-8 BOM for clean Windows Excel opening
    return filename, "\ufeff" + buf.getvalue(), len(rows)
