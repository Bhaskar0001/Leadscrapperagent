"""Agent 4: Compiler V4 — Tri-state scoring (only confirmed NO scored!), calibrated model hook, compliance gate & provenance CSV."""

from __future__ import annotations

import csv
import io
from typing import Any

from app.agents.modeling import predict_probability
from app.compliance import evaluate_outreach_ready, get_suppression_sets, is_lead_suppressed
from app.config import CATEGORIES, TARGET_STATES
from app.database import get_conn, log_agent, utc_now


def compute_score(row: dict[str, Any]) -> tuple[int, str, str, float | None]:
    """Return (score 0-100, priority_tier, score_mode, probability_or_none).

    Strict V4 rules:
      - Only confirmed `NO` tri-state signals (with recorded crawl URL) earn gap points!
        `UNKNOWN` (unverified / no live site) is NEVER scored as a confirmed gap.
      - Uses calibrated logistic regression probability ONLY when >= 30 outcomes/track are fitted.
        Otherwise explicitly labeled `"heuristic, not calibrated"`.
    """
    if row.get("validation_status") == "TRASH" or row.get("is_duplicate"):
        return 0, "TRASH", "heuristic, not calibrated", None

    # Check if a real fitted model exists for this track
    prob, mode = predict_probability(row)

    score = 0
    # 1. Contact quality split (phone_score + email_score)
    ps = float(row.get("phone_score") or (1.0 if row.get("mobile_valid") else (0.5 if row.get("mobile_reason") == "landline_only" else 0.0)))
    es = float(row.get("email_score") or (0.8 if row.get("email_valid") else 0.0))
    score += int(round(ps * 30))
    score += int(round(es * 14))

    if row.get("has_whatsapp_link"):
        score += 5

    web_status = row.get("website_status") or "none"
    if web_status == "live":
        score += 6
    elif web_status == "http_only":
        score += 5
    if row.get("ssl_cert_error"):
        score += 4  # real actionable technical gap

    if (row.get("decision_maker_name") or "").strip():
        score += 6

    # 2. Confirmed tri-state gap signals (ONLY `NO` is scored; `UNKNOWN` = 0 gap pts!)
    track = row.get("track") or "business"
    cat = row.get("category") or ""

    if track == "school":
        if row.get("sig_erp_software") == "NO":
            score += 18
        if row.get("sig_robotics_lab") == "NO":
            score += 16
        if row.get("sig_coding_curriculum") == "NO":
            score += 8
        if row.get("sig_computer_lab") == "NO" or row.get("sig_science_lab") == "NO":
            score += 6
        board = (row.get("board_type") or "").upper()
        if any(b in board for b in ("CBSE", "ICSE", "IB", "PRIVATE")):
            score += 5
    elif cat == "coaching":
        if row.get("sig_lms_online") == "NO":
            score += 22
        if web_status == "http_only":
            score += 5
    else:
        if row.get("sig_erp_software") == "NO":
            score += 20
        if row.get("sig_attendance_system") == "NO":
            score += 8
        if web_status == "http_only":
            score += 5

    # Honest penalty: without a valid passing phone, cap heuristic score
    if not row.get("mobile_valid"):
        score = min(score, 44)

    # Blend with fitted calibrated probability only when model exists
    if mode == "fitted_logreg_isotonic" and prob is not None:
        score = int(round(prob * 100))

    score = max(0, min(100, score))

    if score >= 70:
        tier = "HOT"
    elif score >= 45:
        tier = "WARM"
    else:
        tier = "COLD"

    return score, tier, mode, prob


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
        supp = get_suppression_sets(conn)
        for row in rows:
            d = dict(row)
            score, tier, mode, prob = compute_score(d)
            ready, _creason = evaluate_outreach_ready(d, supp)
            conn.execute(
                """
                UPDATE leads SET lead_score=?, priority_tier=?, score_mode=?, score_probability=?,
                    outreach_ready=?, agent4_done=1, updated_at=?
                WHERE id=?
                """,
                (score, tier, mode, prob, ready, now, d["id"]),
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


def _yn_status(tri_val: str | None) -> str:
    v = (tri_val or "UNKNOWN").upper()
    return v if v in ("YES", "NO", "UNKNOWN") else "UNKNOWN"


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
        supp = get_suppression_sets(conn)
        prov_rows = conn.execute("SELECT lead_id, field_name, source, confidence FROM field_provenance").fetchall()
    finally:
        conn.close()

    prov_map: dict[int, list[str]] = {}
    for pr in prov_rows:
        prov_map.setdefault(pr["lead_id"], []).append(f"{pr['field_name']}:{pr['source']}({pr['confidence']:.2f})")

    # Always exclude suppressed/opted-out rows from non-trash outreach exports
    filtered_rows = []
    for r in rows:
        d = dict(r)
        if not include_trash and is_lead_suppressed(d, supp):
            continue
        filtered_rows.append(d)
    rows = filtered_rows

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
            "SSL Cert Error",
            "Domain Age (Days)",
            "WhatsApp Opener",
            "Email Subject",
            "Email Draft",
            "Phone Type",
            "Phone Carrier",
            "Phone Score",
            "Email Score",
            "SMTP Status",
            "Score Mode",
            "NCPR / DND",
            "Consent Basis",
            "Opt-Out",
            "Outreach Ready",
            "Provenance",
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
            "SSL Cert Error",
            "Domain Age (Days)",
            "WhatsApp Opener",
            "Email Subject",
            "Email Draft",
            "Phone Type",
            "Phone Carrier",
            "Phone Score",
            "Email Score",
            "SMTP Status",
            "Score Mode",
            "NCPR / DND",
            "Consent Basis",
            "Opt-Out",
            "Outreach Ready",
            "Provenance",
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
            ready, _ = evaluate_outreach_ready(d, supp)
            writer.writerow(
                base
                + [
                    d.get("priority_tier", ""),
                    d.get("board_type") or "Unknown",
                    _yn_status(d.get("sig_robotics_lab")),
                    _yn_status(d.get("sig_coding_curriculum")),
                    _yn_status(d.get("sig_computer_lab")),
                    _yn_status(d.get("sig_science_lab")),
                    _yn_status(d.get("sig_erp_software")),
                    _yn_status(d.get("sig_smart_class")),
                    d.get("decision_maker_name") or "",
                    d.get("decision_maker_role") or "",
                    d.get("ai_tier") or "",
                    d.get("ai_summary") or "",
                    d.get("disclosure_url") or "",
                    d.get("disclosure_summary") or "",
                    d.get("tech_stack") or "",
                    d.get("site_audit_summary") or "",
                    d.get("ssl_cert_error") or "",
                    d.get("domain_age_days") if d.get("domain_age_days") is not None else "",
                    d.get("whatsapp_opener") or "",
                    d.get("email_subject") or "",
                    d.get("email_draft") or "",
                    d.get("phone_type") or "",
                    d.get("phone_carrier") or "",
                    d.get("phone_score") or 0.0,
                    d.get("email_score") or 0.0,
                    d.get("smtp_status") or "",
                    d.get("score_mode") or "heuristic, not calibrated",
                    d.get("ncpr_status") or "UNKNOWN",
                    d.get("consent_basis") or "NONE",
                    "Yes" if d.get("opt_out") else "No",
                    "OUTREACH_READY" if ready else "REVIEW_REQUIRED",
                    "; ".join(prov_map.get(d["id"], [])),
                    d.get("affiliation_no") or "",
                    "Yes" if d.get("has_whatsapp_link") else "No",
                    d.get("follow_up_date") or "",
                    d.get("source", ""),
                    d.get("outreach_status", "NEW"),
                ]
            )
        else:
            ready, _ = evaluate_outreach_ready(d, supp)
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
                    d.get("ssl_cert_error") or "",
                    d.get("domain_age_days") if d.get("domain_age_days") is not None else "",
                    d.get("whatsapp_opener") or "",
                    d.get("email_subject") or "",
                    d.get("email_draft") or "",
                    d.get("phone_type") or "",
                    d.get("phone_carrier") or "",
                    d.get("phone_score") or 0.0,
                    d.get("email_score") or 0.0,
                    d.get("smtp_status") or "",
                    d.get("score_mode") or "heuristic, not calibrated",
                    d.get("ncpr_status") or "UNKNOWN",
                    d.get("consent_basis") or "NONE",
                    "Yes" if d.get("opt_out") else "No",
                    "OUTREACH_READY" if ready else "REVIEW_REQUIRED",
                    "; ".join(prov_map.get(d["id"], [])),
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
    return filename, "\ufeff" + buf.getvalue(), len(rows)


def generate_outcomes_csv() -> tuple[str, str, int]:
    """Export outcomes joined with lead signals & provenance for honest conversion analysis."""
    conn = get_conn()
    try:
        rows = conn.execute(
            """
            SELECT o.*, l.name, l.track, l.category, l.state, l.city, l.mobile, l.email,
                   l.lead_score, l.score_mode, l.sig_robotics_lab, l.sig_erp_software, l.sig_lms_online,
                   l.phone_score, l.email_score, l.smtp_status, l.domain_age_days, l.ncpr_status, l.consent_basis
            FROM outcomes o
            JOIN leads l ON l.id = o.lead_id
            ORDER BY o.id DESC
            """
        ).fetchall()
    finally:
        conn.close()

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([
        "Outcome ID", "Lead ID", "Name", "Track", "Category", "State", "City",
        "Channel", "Sent At", "Replied At", "Reply Sentiment", "Meeting Booked",
        "Deal Status", "Deal Value (INR)", "Lost Reason", "Lead Score", "Score Mode",
        "Phone Score", "Email Score", "SMTP Status", "Robotics Signal", "ERP Signal", "LMS Signal",
        "Domain Age Days", "NCPR Status", "Consent Basis", "Notes",
    ])
    for r in rows:
        w.writerow([
            r["id"], r["lead_id"], r["name"], r["track"], r["category"], r["state"], r["city"],
            r["channel"], r["sent_at"] or "", r["replied_at"] or "", r["reply_sentiment"] or "",
            "Yes" if r["meeting_booked"] else "No", r["deal_status"], r["deal_value_inr"],
            r["lost_reason"] or "", r["lead_score"], r["score_mode"],
            r["phone_score"], r["email_score"], r["smtp_status"],
            r["sig_robotics_lab"], r["sig_erp_software"], r["sig_lms_online"],
            r["domain_age_days"] if r["domain_age_days"] is not None else "",
            r["ncpr_status"], r["consent_basis"], r["notes"] or "",
        ])
    return "outcomes_joined_signals.csv", "\ufeff" + buf.getvalue(), len(rows)
