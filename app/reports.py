"""Branded ReportLab PDF Gap Audit Report Generator (BSD-3-Clause)."""

from __future__ import annotations

import io
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)


def build_branded_audit_pdf(lead: dict[str, Any], evidence: list[dict[str, Any]], provenance: list[dict[str, Any]]) -> bytes:
    """Return a clean, light-themed branded PDF audit report as bytes."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=16 * mm,
        rightMargin=16 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
        title=f"Lead Audit - {lead.get('name', '')}",
    )

    styles = getSampleStyleSheet()
    indigo = colors.HexColor("#4f46e5")
    slate = colors.HexColor("#0f172a")
    muted = colors.HexColor("#64748b")
    bg_soft = colors.HexColor("#f8fafc")
    border = colors.HexColor("#e2e8f0")
    green = colors.HexColor("#059669")
    red = colors.HexColor("#dc2626")

    h_title = ParagraphStyle("HTitle", parent=styles["Heading1"], fontSize=18, textColor=slate, spaceAfter=2)
    h_sec = ParagraphStyle("HSec", parent=styles["Heading2"], fontSize=10, textColor=indigo, spaceBefore=10, spaceAfter=4, leading=12)
    body = ParagraphStyle("Body", parent=styles["Normal"], fontSize=9.2, textColor=slate, leading=13)
    small = ParagraphStyle("Small", parent=styles["Normal"], fontSize=8, textColor=muted, leading=10)

    story: list[Any] = []

    # Header band
    header_data = [[
        Paragraph(
            f"<font color='#64748b' size='7'>DIGITAL, LAB & SOFTWARE GAP AUDIT REPORT</font><br/>"
            f"<b><font size='15' color='#0f172a'>{lead.get('name', '')}</font></b><br/>"
            f"<font size='8.5' color='#64748b'>{lead.get('city', '')}, {lead.get('state', '')}  ·  {lead.get('board_type') or lead.get('category', '')}</font>",
            body,
        ),
        Paragraph(
            f"<b><font size='16' color='#4f46e5'>{lead.get('lead_score', 0)}/100</font></b><br/>"
            f"<font size='7.5' color='#4f46e5'><b>{lead.get('priority_tier', '')}</b></font><br/>"
            f"<font size='6.5' color='#64748b'>{lead.get('score_mode', 'heuristic, not calibrated')}</font>",
            ParagraphStyle("ScoreCell", parent=body, alignment=2),
        ),
    ]]
    hdr_tbl = Table(header_data, colWidths=[132 * mm, 46 * mm])
    hdr_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), bg_soft),
        ("BOX", (0, 0), (-1, -1), 0.75, border),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("PADDING", (0, 0), (-1, -1), 10),
    ]))
    story.append(hdr_tbl)
    story.append(Spacer(1, 4 * mm))

    # Contact & Verification Summary
    story.append(Paragraph("CONTACT, DECISION MAKER & COMPLIANCE", h_sec))
    contact_rows = [
        ["Decision Maker", f"{lead.get('decision_maker_name') or 'Not extracted'}  ({lead.get('decision_maker_role') or '—'})"],
        ["Phone (Score)", f"{lead.get('mobile') or 'Missing'}  |  {lead.get('phone_type') or '—'}  |  {lead.get('phone_carrier') or ''}  |  score={lead.get('phone_score', 0):.2f}"],
        ["Email (SMTP/MX)", f"{lead.get('email') or 'Missing'}  |  {lead.get('smtp_status') or '—'}  |  score={lead.get('email_score', 0):.2f}"],
        ["Website & SSL", f"{lead.get('website') or 'None'}  |  {lead.get('website_status') or 'none'}  |  SSL error: {lead.get('ssl_cert_error') or 'None'}"],
        ["Tech Stack / Age", f"{lead.get('tech_stack') or '—'}  |  Domain age: {lead.get('domain_age_days') if lead.get('domain_age_days') is not None else 'Unknown'} days"],
        ["Compliance Gate", f"NCPR/DND: {lead.get('ncpr_status') or 'UNKNOWN'}  |  Consent: {lead.get('consent_basis') or 'NONE'}  |  Outreach Ready: {'YES' if lead.get('outreach_ready') else 'NO'}"],
    ]
    if lead.get("disclosure_summary"):
        contact_rows.append(["CBSE Disclosure", lead["disclosure_summary"]])
    c_tbl = Table(contact_rows, colWidths=[38 * mm, 140 * mm])
    c_tbl.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("TEXTCOLOR", (0, 0), (0, -1), muted),
        ("TEXTCOLOR", (1, 0), (1, -1), slate),
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, border),
        ("PADDING", (0, 0), (-1, -1), 5),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    story.append(c_tbl)

    # Tri-State Gap Evidence Table
    story.append(Paragraph("TRI-STATE GAP SIGNALS (ONLY CONFIRMED 'NO' IS SCORED)", h_sec))
    ev_rows = [["Signal", "State", "Confirmed Source URL", "Checked"]]
    ev_map = {e["signal_name"]: e for e in evidence}
    sig_list = (
        [("computer_lab", "Computer Lab"), ("science_lab", "Science Lab"), ("robotics_lab", "Robotics / STEM Lab"),
         ("coding_curriculum", "Coding Curriculum"), ("smart_class", "Smart Class"), ("erp_software", "School ERP / Portal")]
        if lead.get("track") == "school"
        else ([("lms_online", "Online LMS / App")] if lead.get("category") == "coaching" else [("erp_software", "Mgmt Software"), ("attendance_system", "Attendance System")])
    )
    for key, label in sig_list:
        val = lead.get(f"sig_{key}") or "UNKNOWN"
        ev = ev_map.get(key) or {}
        color_hex = "#059669" if val == "YES" else ("#dc2626" if val == "NO" else "#64748b")
        ev_rows.append([
            label,
            Paragraph(f"<font color='{color_hex}'><b>{val}</b></font>", small),
            Paragraph(str(ev.get("source_url") or "—")[:58], small),
            str(ev.get("checked_at") or "—")[:10],
        ])
    ev_tbl = Table(ev_rows, colWidths=[40 * mm, 22 * mm, 92 * mm, 24 * mm])
    ev_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), bg_soft),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("TEXTCOLOR", (0, 0), (-1, 0), muted),
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, border),
        ("PADDING", (0, 0), (-1, -1), 4.5),
    ]))
    story.append(ev_tbl)

    # Pitch & WhatsApp
    story.append(Paragraph("RECOMMENDED SOLUTION", h_sec))
    story.append(Paragraph(str(lead.get("pitch_summary") or "—"), body))

    if lead.get("ai_summary"):
        story.append(Paragraph(f"ANALYST VERDICT ({lead.get('ai_provider') or 'rule_engine'})", h_sec))
        story.append(Paragraph(str(lead["ai_summary"]), body))

    story.append(Paragraph("WHATSAPP OPENER", h_sec))
    wa_tbl = Table([[Paragraph(str(lead.get("whatsapp_opener") or "—"), body)]], colWidths=[178 * mm])
    wa_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#ecfdf5")),
        ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#a7f3d0")),
        ("PADDING", (0, 0), (-1, -1), 8),
    ]))
    story.append(wa_tbl)

    if provenance:
        story.append(Paragraph("FIELD PROVENANCE (SOURCE & CONFIDENCE)", h_sec))
        p_rows = [["Field", "Source", "Confidence"]] + [
            [p["field_name"], p["source"], f"{float(p['confidence']):.2f}"] for p in provenance[:10]
        ]
        p_tbl = Table(p_rows, colWidths=[50 * mm, 90 * mm, 38 * mm])
        p_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), bg_soft),
            ("FONTSIZE", (0, 0), (-1, -1), 7.8),
            ("LINEBELOW", (0, 0), (-1, -1), 0.35, border),
            ("PADDING", (0, 0), (-1, -1), 3.5),
        ]))
        story.append(p_tbl)

    story.append(Spacer(1, 6 * mm))
    story.append(Paragraph("Generated locally by Lead Engine V4 · Free & Open-Source · UP / UK / HP / HR / PB", small))

    doc.build(story)
    return buf.getvalue()
