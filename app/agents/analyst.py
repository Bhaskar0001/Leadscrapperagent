"""Agent 5: AI Analyst — Free-tier cloud LLM (Gemini / Groq) with smart zero-key fallback.

Optimized for low-RAM PCs (zero local model RAM overhead!).
Uses Gemini 2.0 Flash (Google AI Studio free tier) or Groq (Llama 3.3 70B free tier) if a key
is saved in Settings — otherwise produces a clean deterministic analysis so it always works.
"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

from app.database import get_conn, get_settings, log_agent, utc_now


def _extract_json_block(text: str) -> dict[str, Any]:
    text = (text or "").strip()
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("LLM did not return JSON.")
    return json.loads(m.group(0))


def _call_gemini(api_key: str, prompt: str) -> dict[str, Any]:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={api_key}"
    resp = httpx.post(
        url,
        json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.3,
                "maxOutputTokens": 550,
                "responseMimeType": "application/json",
            },
        },
        timeout=20.0,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Gemini HTTP {resp.status_code}: {resp.text[:180]}")
    text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
    return _extract_json_block(text)


def _call_groq(api_key: str, prompt: str) -> dict[str, Any]:
    resp = httpx.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={
            "model": "llama-3.3-70b-versatile",
            "temperature": 0.3,
            "max_tokens": 550,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": "You are a sharp Indian B2B sales analyst. Respond ONLY with valid JSON."},
                {"role": "user", "content": prompt},
            ],
        },
        timeout=20.0,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Groq HTTP {resp.status_code}: {resp.text[:180]}")
    text = resp.json()["choices"][0]["message"]["content"]
    return _extract_json_block(text)


def _rule_based_summary(d: dict[str, Any]) -> tuple[str, str]:
    track = d.get("track") or "business"
    city = d.get("city") or ""
    board = (d.get("board_type") or "").upper()
    dm = d.get("decision_maker_name") or ""
    ws = d.get("website_status") or "none"

    if track == "school":
        if any(k in board for k in ("CBSE", "ICSE", "IB")):
            tier = "Premium / Mid-Tier Private"
        elif "GOVT" in board:
            tier = "Govt / Aided"
        elif "PRE" in board:
            tier = "Pre-School"
        else:
            tier = "Private School"

        gaps = []
        if not d.get("has_robotics_lab"):
            gaps.append("no Robotics/STEM lab")
        if not d.get("has_erp_software"):
            gaps.append("no School ERP/portal")
        if ws in ("none", "dead"):
            gaps.append("no live site")
        elif ws == "http_only":
            gaps.append("no SSL")

        summary = (
            f"{tier} in {city}. "
            + (f"Decision maker: {dm}. " if dm else "")
            + (f"Key gaps: {', '.join(gaps)}." if gaps else "Strong digital baseline — pitch annual STEM/AI upgrade.")
        )
        return tier, summary

    cat = d.get("category") or "business"
    if cat == "coaching":
        tier = "Offline Coaching" if not d.get("has_lms_online") else "Hybrid / Online Coaching"
        summary = (
            f"{tier} in {city}. "
            + ("High-fit for QR attendance + WhatsApp fee reminders." if not d.get("has_lms_online") else "Already shows online tools — pitch lower-cost offline batch manager.")
        )
        return tier, summary

    tier = "Local SMB"
    summary = (
        f"{cat.replace('_', ' ').title()} in {city}. "
        + ("No management/attendance software visible — strong pitch fit." if not d.get("has_erp_software") else "Some software present — pitch attendance/WhatsApp automation upgrade.")
    )
    return tier, summary


def _call_ollama(model: str, prompt: str) -> dict[str, Any]:
    """Call local offline Ollama server (MIT). Returns dict or raises cleanly when unavailable."""
    import ollama
    resp = ollama.chat(
        model=model,
        format="json",
        messages=[
            {"role": "system", "content": "You are a sharp Indian B2B sales analyst. Respond ONLY with valid JSON."},
            {"role": "user", "content": prompt},
        ],
        options={"temperature": 0.2},
    )
    content = resp["message"]["content"] if isinstance(resp, dict) else resp.message.content
    return _extract_json_block(content)


def _ollama_available(model: str) -> bool:
    try:
        r = httpx.get("http://127.0.0.1:11434/api/tags", timeout=1.5)
        if r.status_code != 200:
            return False
        models = [m.get("name", "") for m in r.json().get("models", [])]
        return any(model in mn or mn.startswith(model.split(":")[0]) for mn in models)
    except Exception:
        return False


def run_analyst(run_id: int | None = None, lead_ids: list[int] | None = None, limit: int = 40) -> dict[str, Any]:
    """Run Agent 5: Ollama (default offline local LLM) -> Gemini/Groq fallback -> deterministic fallback."""
    settings = get_settings()
    ollama_on = settings.get("ollama_enabled", "true").lower() == "true"
    ollama_model = (settings.get("ollama_model") or "qwen2.5:1.5b").strip()
    gemini_key = (settings.get("gemini_api_key") or "").strip()
    groq_key = (settings.get("groq_api_key") or "").strip()

    if ollama_on and _ollama_available(ollama_model):
        provider = "ollama"
    elif gemini_key:
        provider = "gemini"
    elif groq_key:
        provider = "groq"
    else:
        provider = "rule_engine"

    conn = get_conn()
    stats = {"analyzed": 0, "llm_calls": 0, "provider": provider, "errors": 0}
    try:
        if lead_ids:
            placeholders = ",".join("?" for _ in lead_ids)
            rows = conn.execute(
                f"SELECT * FROM leads WHERE id IN ({placeholders}) AND validation_status != 'TRASH'",
                lead_ids,
            ).fetchall()
        elif provider == "rule_engine":
            rows = conn.execute(
                "SELECT * FROM leads WHERE validation_status != 'TRASH' ORDER BY lead_score DESC LIMIT ?",
                (max(limit, 200),),
            ).fetchall()
        else:
            # Spend free LLM calls only on top HOT/WARM leads missing AI summary!
            rows = conn.execute(
                """
                SELECT * FROM leads
                WHERE validation_status != 'TRASH' AND (ai_provider IS NULL OR ai_provider IN ('', 'rule_engine'))
                ORDER BY lead_score DESC, (CASE WHEN mobile_valid=1 THEN 0 ELSE 1 END) ASC
                LIMIT ?
                """,
                (min(limit, 30),),
            ).fetchall()

        if not rows:
            log_agent(run_id, "analyst", "Agent 5: no leads queued for AI analysis.")
            return stats

        log_agent(run_id, "analyst", f"Starting Agent 5 (AI Analyst) using '{provider}' on {len(rows)} lead(s)...")

        for row in rows:
            d = dict(row)
            now = utc_now()
            if provider == "rule_engine":
                ai_tier, ai_summary = _rule_based_summary(d)
                conn.execute(
                    "UPDATE leads SET ai_tier=?, ai_summary=?, ai_provider='rule_engine', updated_at=? WHERE id=?",
                    (ai_tier, ai_summary, now, d["id"]),
                )
                stats["analyzed"] += 1
                continue

            prompt = f"""Analyze this Indian sales lead and return JSON with exact keys:
"tier" (short label e.g. "Premium Private", "Mid-Tier Private", "Offline Coaching", "Local SMB", "Govt/Low-Fit"),
"summary" (1-2 crisp sentences on why they will or won't buy and their single strongest gap),
"whatsapp_opener" (2-3 polite lines under 320 chars mentioning their name, city, decision maker if known, and exact gap),
"email_subject" (6-9 words),
"email_draft" (4-5 crisp sentences, free 20-min demo CTA).

Lead JSON:
{json.dumps({
    "name": d.get("name"),
    "track": d.get("track"),
    "category": d.get("category"),
    "city": d.get("city"),
    "state": d.get("state"),
    "board": d.get("board_type"),
    "decision_maker": f"{d.get('decision_maker_name') or ''} {d.get('decision_maker_role') or ''}".strip(),
    "website": d.get("website"),
    "website_status": d.get("website_status"),
    "tech_stack": d.get("tech_stack"),
    "site_audit": d.get("site_audit_summary"),
    "disclosure_summary": d.get("disclosure_summary"),
    "lab_software_summary": d.get("lab_software_summary"),
}, ensure_ascii=False)}"""
            try:
                if provider == "ollama":
                    res = _call_ollama(ollama_model, prompt)
                elif provider == "gemini":
                    res = _call_gemini(gemini_key, prompt)
                else:
                    res = _call_groq(groq_key, prompt)
                stats["llm_calls"] += 1
                conn.execute(
                    """
                    UPDATE leads SET
                        ai_tier=?, ai_summary=?, ai_provider=?,
                        whatsapp_opener=COALESCE(NULLIF(?, ''), whatsapp_opener),
                        email_subject=COALESCE(NULLIF(?, ''), email_subject),
                        email_draft=COALESCE(NULLIF(?, ''), email_draft),
                        updated_at=?
                    WHERE id=?
                    """,
                    (
                        str(res.get("tier") or "")[:60],
                        str(res.get("summary") or "")[:500],
                        provider,
                        str(res.get("whatsapp_opener") or "")[:600],
                        str(res.get("email_subject") or "")[:140],
                        str(res.get("email_draft") or "")[:1500],
                        now,
                        d["id"],
                    ),
                )
                stats["analyzed"] += 1
            except Exception as exc:
                stats["errors"] += 1
                ai_tier, ai_summary = _rule_based_summary(d)
                conn.execute(
                    "UPDATE leads SET ai_tier=?, ai_summary=?, ai_provider='rule_engine', updated_at=? WHERE id=?",
                    (ai_tier, ai_summary, now, d["id"]),
                )
                conn.commit()
                log_agent(run_id, "analyst", f"[{provider}] {d.get('name')}: fallback used ({str(exc)[:90]})", level="warning")

        conn.commit()
    finally:
        conn.close()

    log_agent(
        run_id,
        "analyst",
        f"Agent 5 complete ({provider}): {stats['analyzed']} analyzed, {stats['llm_calls']} LLM calls, {stats['errors']} fallbacks.",
    )
    return stats
