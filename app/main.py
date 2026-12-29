"""FastAPI backend serving the 4-Agent Lead Engine API and web dashboard."""

from __future__ import annotations

import base64
import html as html_lib
import json
import secrets
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.agents.compiler import compute_score, generate_csv, generate_outcomes_csv
from app.agents.modeling import fit_track_model, get_model_status, match_lead_for_outcome
from app.agents.scout import import_csv_leads, normalize_name, normalize_state
from app.backups import (
    create_backup,
    export_data_only_json,
    list_backups,
    resolve_backup_path,
    restore_json_additive,
)
from app.compliance import (
    VALID_CONSENT,
    VALID_NCPR,
    add_suppression,
    delete_suppression,
    evaluate_outreach_ready,
    get_suppression_sets,
    import_dnd_csv,
    list_suppression,
    refresh_all_compliance,
)
from app.config import CATEGORIES, TARGET_STATES
from app.database import (
    create_run,
    get_conn,
    get_settings,
    init_db,
    row_to_dict,
    update_run,
    update_settings,
    utc_now,
)
from app.pipeline import start_discover_websites_async, start_full_pipeline_async, start_single_agent_async
from app.reports import build_branded_audit_pdf
from app.scheduler import apply_schedule_from_settings, start_scheduler, stop_scheduler

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

app = FastAPI(title="Lead Engine V3 — 5-Agent Lead Intelligence Dashboard", version="3.0.0")

# Allow direct local access and file:// double-click fallback cleanly
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def optional_ui_password(request: Request, call_next):
    """If user sets `ui_password` in Settings (recommended for Cloudflare Tunnel), enforce HTTP Basic Auth."""
    if request.method == "OPTIONS":
        return await call_next(request)
    pw = (get_settings().get("ui_password") or "").strip()
    if pw:
        auth = request.headers.get("Authorization") or ""
        ok = False
        if auth.startswith("Basic "):
            try:
                decoded = base64.b64decode(auth[6:]).decode("utf-8", errors="ignore")
                _u, _, p = decoded.partition(":")
                ok = secrets.compare_digest(p, pw)
            except Exception:
                ok = False
        if not ok:
            return Response(
                content="Authentication required (set UI Password in local Settings).",
                status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="Lead Engine"'},
            )
    return await call_next(request)


@app.on_event("startup")
def _startup() -> None:
    init_db()
    start_scheduler()


@app.on_event("shutdown")
def _shutdown() -> None:
    stop_scheduler()


if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ── Models ────────────────────────────────────────────────────────────────────

class RunRequest(BaseModel):
    states: list[str] = Field(default_factory=lambda: ["UP"])
    cities: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=lambda: ["school"])
    max_per_query: int = 35
    use_google_places: bool = True
    use_serper: bool = True


class AgentRunRequest(BaseModel):
    force: bool = False


class LeadPatch(BaseModel):
    outreach_status: str | None = None
    notes: str | None = None
    follow_up_date: str | None = None
    mobile: str | None = None
    email: str | None = None
    website: str | None = None
    validation_status: str | None = None
    ncpr_status: str | None = None
    consent_basis: str | None = None
    opt_out: bool | None = None


class OutcomeCreate(BaseModel):
    lead_id: int
    channel: str = "whatsapp"
    sent_at: str | None = None
    replied_at: str | None = None
    reply_sentiment: str = ""
    meeting_booked: bool = False
    deal_status: str = "OPEN"
    deal_value_inr: float = 0.0
    lost_reason: str = ""
    notes: str = ""


class SuppressionCreate(BaseModel):
    phone: str = ""
    email: str = ""
    domain: str = ""
    reason: str = "opt_out"
    source: str = "manual"


class ManualLead(BaseModel):
    name: str
    state: str
    city: str
    category: str = "school"
    mobile: str = ""
    email: str = ""
    website: str = ""
    address: str = ""
    details: str = ""


class DiscoverRequest(BaseModel):
    limit: int = 25
    track: str = "all"


class SettingsUpdate(BaseModel):
    google_places_api_key: str | None = None
    serper_api_key: str | None = None
    gemini_api_key: str | None = None
    groq_api_key: str | None = None
    ui_password: str | None = None
    overpass_url: str | None = None
    max_leads_per_query: int | None = None
    crawl_timeout_sec: int | None = None
    check_dns_mx: str | None = None
    crawl_websites: str | None = None
    use_ddgs_discovery: str | None = None


class ScheduleUpdate(BaseModel):
    enabled: bool = False
    time: str = "09:30"
    states: list[str] = Field(default_factory=lambda: ["UP", "UK", "HP", "HR", "PB"])
    categories: list[str] = Field(default_factory=lambda: ["school", "coaching"])
    max_per_query: int = 20


# ── Frontend Entry ────────────────────────────────────────────────────────────

@app.get("/")
def serve_dashboard() -> FileResponse:
    index_file = STATIC_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=404, detail="Dashboard UI not found.")
    return FileResponse(str(index_file), headers={"Cache-Control": "no-store"})


@app.get("/styles.css")
def serve_css_root() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "styles.css"), media_type="text/css", headers={"Cache-Control": "no-store"})


@app.get("/app.js")
def serve_js_root() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "app.js"), media_type="text/javascript", headers={"Cache-Control": "no-store"})


# ── Metadata & Overview ───────────────────────────────────────────────────────

@app.get("/api/config")
def get_config() -> dict[str, Any]:
    settings = get_settings()
    def _has_pkg(mod: str) -> bool:
        try:
            __import__(mod)
            return True
        except Exception:
            return False
    return {
        "states": TARGET_STATES,
        "categories": CATEGORIES,
        "has_google_places_key": bool((settings.get("google_places_api_key") or "").strip()),
        "has_serper_key": bool((settings.get("serper_api_key") or "").strip()),
        "has_gemini_key": bool((settings.get("gemini_api_key") or "").strip()),
        "has_groq_key": bool((settings.get("groq_api_key") or "").strip()),
        "has_ui_password": bool((settings.get("ui_password") or "").strip()),
        "engines": {
            "ddgs": _has_pkg("ddgs"),
            "phonenumbers": _has_pkg("phonenumbers"),
            "email_validator": _has_pkg("email_validator"),
            "disposable_domains": _has_pkg("disposable_email_domains"),
            "rapidfuzz": _has_pkg("rapidfuzz"),
            "jellyfish": _has_pkg("jellyfish"),
            "scrapy": _has_pkg("scrapy"),
            "trafilatura": _has_pkg("trafilatura"),
            "extruct": _has_pkg("extruct"),
            "pdfplumber": _has_pkg("pdfplumber"),
            "python_whois": _has_pkg("whois"),
            "geopy": _has_pkg("geopy"),
            "scikit_learn": _has_pkg("sklearn"),
            "ollama": _has_pkg("ollama"),
            "reportlab": _has_pkg("reportlab"),
            "datasette": _has_pkg("datasette"),
            "playwright": _has_pkg("playwright"),
            "pypdf": _has_pkg("pypdf"),
            "apscheduler": _has_pkg("apscheduler"),
        },
        "datasette_url": "http://127.0.0.1:8766",
    }


@app.get("/api/overview")
def get_overview() -> dict[str, Any]:
    conn = get_conn()
    try:
        total = conn.execute("SELECT COUNT(*) c FROM leads").fetchone()["c"]
        non_trash = conn.execute("SELECT COUNT(*) c FROM leads WHERE validation_status != 'TRASH'").fetchone()["c"]
        trash = conn.execute("SELECT COUNT(*) c FROM leads WHERE validation_status = 'TRASH'").fetchone()["c"]
        valid = conn.execute("SELECT COUNT(*) c FROM leads WHERE validation_status = 'VALID'").fetchone()["c"]
        partial = conn.execute("SELECT COUNT(*) c FROM leads WHERE validation_status = 'PARTIAL'").fetchone()["c"]
        hot = conn.execute("SELECT COUNT(*) c FROM leads WHERE priority_tier = 'HOT' AND validation_status != 'TRASH'").fetchone()["c"]
        warm = conn.execute("SELECT COUNT(*) c FROM leads WHERE priority_tier = 'WARM' AND validation_status != 'TRASH'").fetchone()["c"]
        cold = conn.execute("SELECT COUNT(*) c FROM leads WHERE priority_tier = 'COLD' AND validation_status != 'TRASH'").fetchone()["c"]
        mobiles = conn.execute("SELECT COUNT(*) c FROM leads WHERE mobile_valid = 1 AND validation_status != 'TRASH'").fetchone()["c"]
        emails = conn.execute("SELECT COUNT(*) c FROM leads WHERE email_valid = 1 AND validation_status != 'TRASH'").fetchone()["c"]

        # Track split (Schools ALWAYS separated!)
        schools_clean = conn.execute("SELECT COUNT(*) c FROM leads WHERE track='school' AND validation_status != 'TRASH'").fetchone()["c"]
        schools_hot = conn.execute("SELECT COUNT(*) c FROM leads WHERE track='school' AND priority_tier='HOT' AND validation_status != 'TRASH'").fetchone()["c"]
        schools_no_robotics = conn.execute("SELECT COUNT(*) c FROM leads WHERE track='school' AND has_robotics_lab=0 AND validation_status != 'TRASH'").fetchone()["c"]
        schools_no_erp = conn.execute("SELECT COUNT(*) c FROM leads WHERE track='school' AND has_erp_software=0 AND validation_status != 'TRASH'").fetchone()["c"]

        biz_clean = conn.execute("SELECT COUNT(*) c FROM leads WHERE track='business' AND validation_status != 'TRASH'").fetchone()["c"]
        biz_hot = conn.execute("SELECT COUNT(*) c FROM leads WHERE track='business' AND priority_tier='HOT' AND validation_status != 'TRASH'").fetchone()["c"]
        offline_coaching = conn.execute("SELECT COUNT(*) c FROM leads WHERE category='coaching' AND has_lms_online=0 AND validation_status != 'TRASH'").fetchone()["c"]

        by_state_rows = conn.execute(
            """
            SELECT state, track, COUNT(*) c
            FROM leads
            WHERE validation_status != 'TRASH'
            GROUP BY state, track
            """
        ).fetchall()
        by_state = {st: {"school": 0, "business": 0, "total": 0} for st in TARGET_STATES}
        for r in by_state_rows:
            st = r["state"]
            if st in by_state:
                by_state[st][r["track"]] = r["c"]
                by_state[st]["total"] += r["c"]

        by_cat_rows = conn.execute(
            """
            SELECT category, COUNT(*) c
            FROM leads
            WHERE validation_status != 'TRASH'
            GROUP BY category
            ORDER BY c DESC
            """
        ).fetchall()
        by_category = [
            {"category": r["category"], "label": CATEGORIES.get(r["category"], {}).get("label", r["category"]), "count": r["c"]}
            for r in by_cat_rows
        ]

        active_run = conn.execute(
            "SELECT * FROM runs WHERE status='running' ORDER BY id DESC LIMIT 1"
        ).fetchone()

        decision_makers = conn.execute(
            "SELECT COUNT(*) c FROM leads WHERE decision_maker_name != '' AND validation_status != 'TRASH'"
        ).fetchone()["c"]
        disclosures = conn.execute(
            "SELECT COUNT(*) c FROM leads WHERE disclosure_url != '' AND validation_status != 'TRASH'"
        ).fetchone()["c"]
        funnel_rows = conn.execute(
            "SELECT outreach_status, COUNT(*) c FROM leads WHERE validation_status != 'TRASH' GROUP BY outreach_status"
        ).fetchall()
        funnel = {r["outreach_status"]: r["c"] for r in funnel_rows}
        outreach_ready_cnt = conn.execute("SELECT COUNT(*) c FROM leads WHERE outreach_ready = 1 AND validation_status != 'TRASH'").fetchone()["c"]
        supp_cnt = conn.execute("SELECT COUNT(*) c FROM suppression_list").fetchone()["c"]
        outcomes_cnt = conn.execute("SELECT COUNT(*) c FROM outcomes").fetchone()["c"]
        model_status = get_model_status()

        return {
            "total": total,
            "clean": non_trash,
            "trash": trash,
            "valid": valid,
            "partial": partial,
            "hot": hot,
            "warm": warm,
            "cold": cold,
            "valid_mobiles": mobiles,
            "valid_emails": emails,
            "decision_makers": decision_makers,
            "disclosures": disclosures,
            "outreach_ready": outreach_ready_cnt,
            "suppressed_count": supp_cnt,
            "outcomes_count": outcomes_cnt,
            "model_status": model_status,
            "funnel": funnel,
            "schools": {
                "clean": schools_clean,
                "hot": schools_hot,
                "no_robotics": schools_no_robotics,
                "no_erp": schools_no_erp,
            },
            "business": {
                "clean": biz_clean,
                "hot": biz_hot,
                "offline_coaching": offline_coaching,
            },
            "by_state": by_state,
            "by_category": by_category,
            "active_run": row_to_dict(active_run) if active_run else None,
        }
    finally:
        conn.close()


# ── Leads CRUD ────────────────────────────────────────────────────────────────

@app.get("/api/leads")
def list_leads(
    track: str = Query("all"),
    state: str = Query(""),
    category: str = Query(""),
    tier: str = Query(""),
    validation: str = Query(""),
    search: str = Query(""),
    include_trash: bool = Query(False),
    limit: int = Query(50, ge=1, le=250),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    where: list[str] = []
    params: list[Any] = []

    if track in ("school", "business"):
        where.append("track = ?")
        params.append(track)
    if state:
        sts = [s.strip().upper() for s in state.split(",") if s.strip().upper() in TARGET_STATES]
        if sts:
            where.append(f"state IN ({','.join('?' for _ in sts)})")
            params.extend(sts)
    if category:
        cats = [c.strip() for c in category.split(",") if c.strip() in CATEGORIES]
        if cats:
            where.append(f"category IN ({','.join('?' for _ in cats)})")
            params.extend(cats)
    if tier:
        ts = [t.strip().upper() for t in tier.split(",") if t.strip().upper() in ("HOT", "WARM", "COLD", "TRASH")]
        if ts:
            where.append(f"priority_tier IN ({','.join('?' for _ in ts)})")
            params.extend(ts)
    if validation:
        where.append("validation_status = ?")
        params.append(validation.upper())
    elif not include_trash and tier.upper() != "TRASH":
        where.append("validation_status != 'TRASH'")

    if search.strip():
        q = f"%{search.strip()}%"
        where.append(
            "(name LIKE ? OR city LIKE ? OR address LIKE ? OR mobile LIKE ? OR email LIKE ? OR pitch_summary LIKE ? OR lab_software_summary LIKE ?)"
        )
        params.extend([q] * 7)

    where_sql = (" WHERE " + " AND ".join(where)) if where else ""

    conn = get_conn()
    try:
        total = conn.execute(f"SELECT COUNT(*) c FROM leads{where_sql}", params).fetchone()["c"]
        rows = conn.execute(
            f"""
            SELECT * FROM leads{where_sql}
            ORDER BY lead_score DESC, validation_status ASC, updated_at DESC
            LIMIT ? OFFSET ?
            """,
            (*params, limit, offset),
        ).fetchall()
        items = [row_to_dict(r) for r in rows]
        return {"total": total, "limit": limit, "offset": offset, "items": items}
    finally:
        conn.close()


@app.patch("/api/leads/{lead_id}")
def patch_lead(lead_id: int, body: LeadPatch) -> dict[str, Any]:
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Lead not found")

        updates: dict[str, Any] = {}
        if body.outreach_status is not None:
            allowed = {"NEW", "CONTACTED", "INTERESTED", "FOLLOW_UP", "WON", "NOT_INTERESTED"}
            if body.outreach_status.upper() not in allowed:
                raise HTTPException(status_code=400, detail="Invalid outreach status")
            updates["outreach_status"] = body.outreach_status.upper()
        if body.notes is not None:
            updates["notes"] = body.notes
        if body.follow_up_date is not None:
            updates["follow_up_date"] = body.follow_up_date.strip()
        if body.mobile is not None:
            updates["mobile"] = body.mobile.strip()
            updates["agent2_done"] = 0
        if body.email is not None:
            updates["email"] = body.email.strip()
            updates["agent2_done"] = 0
        if body.website is not None:
            updates["website"] = body.website.strip()
            updates["agent2_done"] = 0
            updates["agent3_done"] = 0
        if body.validation_status is not None:
            vs = body.validation_status.upper()
            if vs in ("VALID", "PARTIAL", "TRASH", "PENDING"):
                updates["validation_status"] = vs
                if vs == "TRASH":
                    updates["priority_tier"] = "TRASH"
                    updates["lead_score"] = 0
                    updates["trash_reason"] = "marked_by_user"
                else:
                    merged = dict(row)
                    merged.update(updates)
                    score, tier, mode, prob = compute_score(merged)
                    updates["lead_score"] = score
                    updates["priority_tier"] = tier
                    updates["score_mode"] = mode
                    updates["score_probability"] = prob
                    updates["trash_reason"] = ""
        if body.ncpr_status is not None and body.ncpr_status.upper() in VALID_NCPR:
            updates["ncpr_status"] = body.ncpr_status.upper()
        if body.consent_basis is not None and body.consent_basis.upper() in VALID_CONSENT:
            updates["consent_basis"] = body.consent_basis.upper()
        if body.opt_out is not None:
            updates["opt_out"] = 1 if body.opt_out else 0

        if any(k in updates for k in ("ncpr_status", "consent_basis", "opt_out", "validation_status")):
            merged = dict(row)
            merged.update(updates)
            supp = get_suppression_sets(conn)
            ready, _ = evaluate_outreach_ready(merged, supp)
            updates["outreach_ready"] = ready

        if updates:
            updates["updated_at"] = utc_now()
            clause = ", ".join(f"{k}=?" for k in updates)
            conn.execute(f"UPDATE leads SET {clause} WHERE id=?", (*updates.values(), lead_id))
            conn.commit()
        updated = conn.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()
        return row_to_dict(updated)
    finally:
        conn.close()


@app.delete("/api/leads/{lead_id}")
def delete_lead(lead_id: int) -> dict[str, Any]:
    conn = get_conn()
    try:
        cur = conn.execute("DELETE FROM leads WHERE id=?", (lead_id,))
        conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Lead not found")
        return {"deleted": lead_id}
    finally:
        conn.close()


@app.post("/api/leads/manual")
def add_manual_lead(body: ManualLead) -> dict[str, Any]:
    st = normalize_state(body.state)
    if st not in TARGET_STATES:
        raise HTTPException(status_code=400, detail="State must be one of UP, UK, HP, HR, PB.")
    if body.category not in CATEGORIES:
        raise HTTPException(status_code=400, detail="Invalid category.")
    now = utc_now()
    conn = get_conn()
    try:
        cur = conn.execute(
            """
            INSERT INTO leads (
                track, category, state, city, name, normalized_name,
                mobile, email, website, address, details, source,
                validation_status, agent1_done, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'manual', 'PENDING', 1, ?, ?)
            """,
            (
                CATEGORIES[body.category]["track"],
                body.category,
                st,
                body.city.strip(),
                body.name.strip(),
                normalize_name(body.name),
                body.mobile.strip(),
                body.email.strip(),
                body.website.strip(),
                body.address.strip(),
                body.details.strip() or f"{CATEGORIES[body.category]['label']} | Added manually",
                now,
                now,
            ),
        )
        conn.commit()
        lid = int(cur.lastrowid)
        # Immediately run Agents 2-4 in background so it's verified & pitched!
        start_single_agent_async("enrich_all", force=False)
        return {"id": lid, "status": "created"}
    finally:
        conn.close()


@app.post("/api/leads/purge-trash")
def purge_trash() -> dict[str, Any]:
    # Safety guarantee: always auto-backup before permanently purging trash!
    bkp = create_backup("auto_pre_purge")
    conn = get_conn()
    try:
        cur = conn.execute("DELETE FROM leads WHERE validation_status = 'TRASH'")
        conn.commit()
        return {"purged": cur.rowcount, "backup": bkp["json_file"]}
    finally:
        conn.close()


# ── Backups & Data-Only Export/Restore ────────────────────────────────────────

@app.get("/api/backups")
def get_backups() -> list[dict[str, Any]]:
    return list_backups()


@app.post("/api/backups/create")
def make_backup() -> dict[str, Any]:
    return create_backup("manual")


@app.get("/api/backups/download/{filename}")
def download_backup(filename: str) -> FileResponse:
    try:
        path = resolve_backup_path(filename)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Backup file not found.")
    return FileResponse(str(path), filename=path.name, media_type="application/octet-stream")


@app.get("/api/export/data-only-json")
def export_json_data() -> Response:
    payload = export_data_only_json()
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    return Response(
        content=text.encode("utf-8"),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="lead_engine_data_only.json"'},
    )


@app.post("/api/backups/restore-json")
async def restore_backup_json(file: UploadFile = File(...)) -> dict[str, Any]:
    raw = await file.read()
    try:
        payload = json.loads(raw.decode("utf-8"))
        stats = restore_json_additive(payload)
        return stats
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ── Daily Auto-Scheduler (Additive) ───────────────────────────────────────────

@app.get("/api/schedule")
def get_schedule() -> dict[str, Any]:
    return apply_schedule_from_settings()


@app.put("/api/schedule")
def save_schedule(body: ScheduleUpdate) -> dict[str, Any]:
    valid_st = [s.upper() for s in body.states if s.upper() in TARGET_STATES] or ["UP", "UK", "HP", "HR", "PB"]
    valid_cat = [c for c in body.categories if c in CATEGORIES] or ["school", "coaching"]
    update_settings(
        {
            "schedule_enabled": "true" if body.enabled else "false",
            "schedule_time": body.time.strip()[:5],
            "schedule_states": json.dumps(valid_st),
            "schedule_categories": json.dumps(valid_cat),
            "schedule_max_per_query": str(max(5, min(100, int(body.max_per_query)))),
        }
    )
    return apply_schedule_from_settings()


# ── 1-Page Printable Gap Audit Report (Save as PDF) ───────────────────────────

@app.get("/api/leads/{lead_id}/audit-report", response_class=HTMLResponse)
def lead_audit_report(lead_id: int) -> HTMLResponse:
    conn = get_conn()
    try:
        r = conn.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()
    finally:
        conn.close()
    if not r:
        raise HTTPException(status_code=404, detail="Lead not found")
    d = dict(r)
    e = html_lib.escape

    is_school = d["track"] == "school"
    checklist_rows = ""
    if is_school:
        ws = d.get("website_status") or "none"
        def _status(flag: Any) -> str:
            if ws in ("none", "dead"):
                return '<span class="pill unk">Unverified (No Live Site)</span>'
            return '<span class="pill ok">Mentioned</span>' if flag else '<span class="pill gap">Not Found (Opportunity)</span>'
        checklist_rows = f"""
        <tr><td>Computer / IT Lab</td><td>{_status(d.get('has_computer_lab'))}</td></tr>
        <tr><td>Science / Composite Lab</td><td>{_status(d.get('has_science_lab'))}</td></tr>
        <tr><td>Robotics / STEM / AI Lab</td><td>{_status(d.get('has_robotics_lab'))}</td></tr>
        <tr><td>Coding / Robotics Curriculum</td><td>{_status(d.get('has_curriculum_coding'))}</td></tr>
        <tr><td>School ERP / Parent Portal</td><td>{_status(d.get('has_erp_software'))}</td></tr>
        <tr><td>Smart Classrooms</td><td>{_status(d.get('has_smart_class'))}</td></tr>
        """
    else:
        lbl = "Online LMS / Student App" if d.get("category") == "coaching" else "Attendance / Management Software"
        flag = d.get("has_lms_online") if d.get("category") == "coaching" else d.get("has_erp_software")
        st_html = '<span class="pill ok">Detected</span>' if flag else '<span class="pill gap">Not Found (High-Fit Gap)</span>'
        checklist_rows = f"<tr><td>{e(lbl)}</td><td>{st_html}</td></tr>"

    page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<title>Gap Audit — {e(d.get('name',''))}</title>
<style>
  body {{ font-family: 'Segoe UI', Inter, Arial, sans-serif; background:#f8fafc; color:#0f172a; margin:0; padding:28px; }}
  .sheet {{ max-width:820px; margin:0 auto; background:#fff; border:1px solid #e2e8f0; border-radius:14px; padding:32px; box-shadow:0 4px 18px rgba(15,23,42,.06); }}
  .head {{ display:flex; justify-content:space-between; align-items:flex-start; border-bottom:2px solid #eef2ff; padding-bottom:18px; margin-bottom:20px; }}
  h1 {{ margin:0 0 6px; font-size:24px; }}
  .sub {{ color:#64748b; font-size:13px; }}
  .score {{ background:#eef2ff; color:#4f46e5; border:1px solid #c7d2fe; border-radius:10px; padding:10px 16px; text-align:center; font-weight:800; font-size:20px; }}
  .score small {{ display:block; font-size:10px; letter-spacing:.06em; }}
  h2 {{ font-size:13px; text-transform:uppercase; letter-spacing:.06em; color:#64748b; margin:20px 0 10px; }}
  table {{ width:100%; border-collapse:collapse; font-size:13.5px; }}
  td {{ padding:9px 12px; border-bottom:1px solid #e2e8f0; }}
  .pill {{ padding:3px 9px; border-radius:999px; font-size:11.5px; font-weight:700; }}
  .ok {{ background:#ecfdf5; color:#059669; }}
  .gap {{ background:#fef2f2; color:#dc2626; }}
  .unk {{ background:#f1f5f9; color:#475569; }}
  .box {{ background:#f8fafc; border:1px solid #e2e8f0; border-radius:10px; padding:14px; font-size:13.5px; line-height:1.55; white-space:pre-wrap; }}
  .print-btn {{ background:#4f46e5; color:#fff; border:none; border-radius:8px; padding:9px 16px; font-weight:600; cursor:pointer; margin-bottom:18px; }}
  @media print {{ body {{ background:#fff; padding:0; }} .sheet {{ border:none; box-shadow:none; }} .print-btn {{ display:none; }} }}
</style>
</head>
<body>
  <div style="max-width:820px;margin:0 auto;text-align:right">
    <button class="print-btn" onclick="window.print()">Print / Save as PDF</button>
  </div>
  <div class="sheet">
    <div class="head">
      <div>
        <div class="sub">DIGITAL, LAB & SOFTWARE GAP AUDIT REPORT</div>
        <h1>{e(d.get('name',''))}</h1>
        <div class="sub">{e(d.get('city',''))}, {e(d.get('state',''))} · {e(d.get('board_type') or d.get('category',''))}</div>
      </div>
      <div class="score">{d.get('lead_score',0)}/100<small>{e(d.get('priority_tier',''))} FIT</small></div>
    </div>

    <h2>Contact & Decision Maker</h2>
    <table>
      <tr><td><strong>Decision Maker</strong></td><td>{e(d.get('decision_maker_name') or 'Not found yet')} {e(f"({d.get('decision_maker_role')})" if d.get('decision_maker_role') else '')}</td></tr>
      <tr><td><strong>Phone / Email</strong></td><td>{e(d.get('mobile') or '—')} &nbsp;·&nbsp; {e(d.get('email') or '—')}</td></tr>
      <tr><td><strong>Website & Tech</strong></td><td>{e(d.get('website') or 'None')} &nbsp;({e(d.get('website_status') or 'none')}) — {e(d.get('tech_stack') or 'N/A')}</td></tr>
      <tr><td><strong>Website Audit</strong></td><td>{e(d.get('site_audit_summary') or '—')}</td></tr>
      {f"<tr><td><strong>CBSE Disclosure</strong></td><td>{e(d.get('disclosure_summary') or '')}</td></tr>" if d.get('disclosure_summary') else ''}
    </table>

    <h2>Gap Checklist</h2>
    <table>{checklist_rows}</table>

    <h2>Recommended Solution</h2>
    <div class="box">{e(d.get('pitch_summary') or '')}</div>

    {f"<h2>Analyst Summary</h2><div class='box'>{e(d.get('ai_summary') or '')}</div>" if d.get('ai_summary') else ''}

    <h2>Ready-to-Send WhatsApp Message</h2>
    <div class="box" style="background:#ecfdf5;border-color:#a7f3d0;color:#065f46">{e(d.get('whatsapp_opener') or '')}</div>

    <div class="sub" style="margin-top:24px;text-align:center">Generated by Lead Engine V3 · UP / UK / HP / HR / PB</div>
  </div>
</body>
</html>"""
    return HTMLResponse(content=page)


@app.get("/api/leads/{lead_id}/audit-pdf")
def lead_audit_pdf(lead_id: int) -> Response:
    conn = get_conn()
    try:
        r = conn.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()
        if not r:
            raise HTTPException(status_code=404, detail="Lead not found")
        ev = [dict(x) for x in conn.execute("SELECT * FROM signal_evidence WHERE lead_id=?", (lead_id,)).fetchall()]
        pr = [dict(x) for x in conn.execute("SELECT * FROM field_provenance WHERE lead_id=?", (lead_id,)).fetchall()]
    finally:
        conn.close()
    pdf_bytes = build_branded_audit_pdf(dict(r), ev, pr)
    safe_name = "".join(c for c in (r["name"] or "lead") if c.isalnum() or c in ("-", "_"))[:40]
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="audit_{safe_name}.pdf"'},
    )


@app.get("/api/leads/{lead_id}/evidence")
def lead_evidence(lead_id: int) -> dict[str, Any]:
    conn = get_conn()
    try:
        ev = [dict(x) for x in conn.execute("SELECT * FROM signal_evidence WHERE lead_id=? ORDER BY signal_name", (lead_id,)).fetchall()]
        pr = [dict(x) for x in conn.execute("SELECT * FROM field_provenance WHERE lead_id=? ORDER BY field_name", (lead_id,)).fetchall()]
        outs = [dict(x) for x in conn.execute("SELECT * FROM outcomes WHERE lead_id=? ORDER BY id DESC", (lead_id,)).fetchall()]
        return {"signal_evidence": ev, "field_provenance": pr, "outcomes": outs}
    finally:
        conn.close()


# ── Outcomes Loop (Real Conversion Measurement) ───────────────────────────────

@app.get("/api/outcomes")
def list_outcomes(limit: int = Query(100, ge=1, le=500)) -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute(
            """
            SELECT o.*, l.name AS lead_name, l.city, l.state, l.track
            FROM outcomes o
            JOIN leads l ON l.id = o.lead_id
            ORDER BY o.id DESC LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@app.post("/api/outcomes")
def create_outcome(body: OutcomeCreate) -> dict[str, Any]:
    conn = get_conn()
    try:
        lead = conn.execute("SELECT id, outreach_status FROM leads WHERE id=?", (body.lead_id,)).fetchone()
        if not lead:
            raise HTTPException(status_code=404, detail="Lead not found")
        now = utc_now()
        cur = conn.execute(
            """
            INSERT INTO outcomes (
                lead_id, channel, sent_at, replied_at, reply_sentiment,
                meeting_booked, deal_status, deal_value_inr, lost_reason, notes, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                body.lead_id,
                body.channel,
                body.sent_at or now,
                body.replied_at or "",
                body.reply_sentiment,
                1 if body.meeting_booked else 0,
                body.deal_status.upper(),
                float(body.deal_value_inr or 0.0),
                body.lost_reason,
                body.notes,
                now,
            ),
        )
        # Sync outreach_status cleanly
        new_st = "WON" if body.deal_status.upper() == "WON" else (
            "INTERESTED" if body.meeting_booked else (
                "CONTACTED" if not body.replied_at else "FOLLOW_UP"
            )
        )
        conn.execute("UPDATE leads SET outreach_status=?, updated_at=? WHERE id=?", (new_st, now, body.lead_id))
        conn.commit()
        return {"id": int(cur.lastrowid), "outreach_status": new_st}
    finally:
        conn.close()


@app.get("/api/outcomes/match")
def outcome_match(name: str = Query(""), city: str = Query(""), phone: str = Query("")) -> dict[str, Any]:
    hit = match_lead_for_outcome(name=name, city=city, phone=phone)
    return {"match": hit}


@app.get("/api/export/outcomes-csv")
def export_outcomes_csv() -> Response:
    filename, text, count = generate_outcomes_csv()
    return Response(
        content=text.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "X-Row-Count": str(count)},
    )


# ── Fitted Logistic Regression Model Status & Retrain ─────────────────────────

@app.get("/api/model/status")
def model_status_api() -> dict[str, Any]:
    return get_model_status()


@app.post("/api/model/fit/{track}")
def model_fit_api(track: str) -> dict[str, Any]:
    try:
        return fit_track_model(track)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ── Compliance Gate: Suppression List & NCPR/DND Import ───────────────────────

@app.get("/api/compliance/suppression")
def api_list_suppression() -> list[dict[str, Any]]:
    return list_suppression()


@app.post("/api/compliance/suppression")
def api_add_suppression(body: SuppressionCreate) -> dict[str, Any]:
    try:
        item = add_suppression(phone=body.phone, email=body.email, domain=body.domain, reason=body.reason, source=body.source)
        return item
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.delete("/api/compliance/suppression/{supp_id}")
def api_del_suppression(supp_id: int) -> dict[str, Any]:
    ok = delete_suppression(supp_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Entry not found")
    refresh_all_compliance()
    return {"deleted": supp_id}


@app.post("/api/compliance/import-dnd-csv")
async def api_import_dnd_csv(file: UploadFile = File(...)) -> dict[str, Any]:
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Empty CSV")
    return import_dnd_csv(raw)


# ── Pipeline Runs & Agent Logs ────────────────────────────────────────────────

@app.post("/api/runs/start")
def start_run(body: RunRequest) -> dict[str, Any]:
    run_id = start_full_pipeline_async(
        states=[s.upper() for s in body.states],
        cities=body.cities,
        categories=body.categories,
        max_per_query=body.max_per_query,
        use_google_places=body.use_google_places,
        use_serper=body.use_serper,
    )
    return {"run_id": run_id, "status": "running"}


@app.post("/api/runs/agent/{agent_name}")
def run_single_agent(agent_name: str, body: AgentRunRequest | None = None) -> dict[str, Any]:
    try:
        run_id = start_single_agent_async(agent_name, force=bool(body and body.force))
        return {"run_id": run_id, "agent": agent_name, "status": "running"}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/runs/discover-websites")
def run_discover_websites(body: DiscoverRequest | None = None) -> dict[str, Any]:
    req = body or DiscoverRequest()
    run_id = start_discover_websites_async(limit=req.limit, track=req.track)
    return {"run_id": run_id, "agent": "ddgs_rescue", "status": "running"}


@app.get("/api/runs")
def list_runs(limit: int = Query(15, ge=1, le=50)) -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            d = row_to_dict(r)
            d["states"] = json.loads(d.pop("states_json", "[]") or "[]")
            d["cities"] = json.loads(d.pop("cities_json", "[]") or "[]")
            d["categories"] = json.loads(d.pop("categories_json", "[]") or "[]")
            d["stats"] = json.loads(d.pop("stats_json", "{}") or "{}")
            out.append(d)
        return out
    finally:
        conn.close()


@app.get("/api/runs/{run_id}")
def get_run(run_id: int) -> dict[str, Any]:
    conn = get_conn()
    try:
        r = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if not r:
            raise HTTPException(status_code=404, detail="Run not found")
        d = row_to_dict(r)
        d["states"] = json.loads(d.pop("states_json", "[]") or "[]")
        d["cities"] = json.loads(d.pop("cities_json", "[]") or "[]")
        d["categories"] = json.loads(d.pop("categories_json", "[]") or "[]")
        d["stats"] = json.loads(d.pop("stats_json", "{}") or "{}")
        logs = conn.execute(
            "SELECT * FROM agent_logs WHERE run_id=? ORDER BY id DESC LIMIT 120", (run_id,)
        ).fetchall()
        d["logs"] = [row_to_dict(l) for l in reversed(logs)]
        return d
    finally:
        conn.close()


@app.get("/api/logs")
def get_recent_logs(limit: int = Query(80, ge=10, le=300)) -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM agent_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [row_to_dict(r) for r in reversed(rows)]
    finally:
        conn.close()


# ── CSV Import & Export ───────────────────────────────────────────────────────

@app.post("/api/import/csv")
async def import_csv(
    file: UploadFile = File(...),
    default_state: str = Form("UP"),
    default_category: str = Form("school"),
    auto_enrich: bool = Form(True),
) -> dict[str, Any]:
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Empty CSV file.")
    run_id = create_run("csv_import", [default_state], [], [default_category])
    try:
        imp_stats = import_csv_leads(
            content,
            default_state=default_state,
            default_category=default_category,
            run_id=run_id,
        )
        update_run(run_id, status="completed", current_agent="done", progress_pct=100, stats=imp_stats, finished=True)
        enrich_run_id = None
        if auto_enrich and imp_stats["imported"] > 0:
            enrich_run_id = start_single_agent_async("enrich_all", force=False)
        return {"import_stats": imp_stats, "import_run_id": run_id, "enrich_run_id": enrich_run_id}
    except Exception as exc:
        update_run(run_id, status="failed", error=str(exc), finished=True)
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/export/csv")
def export_csv(
    track: str = Query("all"),
    state: str = Query(""),
    category: str = Query(""),
    tier: str = Query(""),
    validation: str = Query(""),
    search: str = Query(""),
    include_trash: bool = Query(False),
    minimal: bool = Query(False),
) -> Response:
    states = [s.strip().upper() for s in state.split(",") if s.strip()] or None
    categories = [c.strip() for c in category.split(",") if c.strip()] or None
    tiers = [t.strip().upper() for t in tier.split(",") if t.strip()] or None
    filename, csv_text, count = generate_csv(
        track=track,
        states=states,
        categories=categories,
        tiers=tiers,
        validation=validation or None,
        search=search or None,
        include_trash=include_trash,
        minimal=minimal,
    )
    return Response(
        content=csv_text.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Lead-Count": str(count),
        },
    )


# ── Settings (Optional Free-Tier API Keys & Crawler Config) ───────────────────

def _mask_secret(val: str) -> str:
    v = (val or "").strip()
    if not v:
        return ""
    if len(v) <= 8:
        return "*" * len(v)
    return v[:4] + "..." + v[-4:]


@app.get("/api/settings")
def read_settings() -> dict[str, Any]:
    s = get_settings()
    return {
        "google_places_api_key_masked": _mask_secret(s.get("google_places_api_key", "")),
        "serper_api_key_masked": _mask_secret(s.get("serper_api_key", "")),
        "gemini_api_key_masked": _mask_secret(s.get("gemini_api_key", "")),
        "groq_api_key_masked": _mask_secret(s.get("groq_api_key", "")),
        "has_google_places_key": bool((s.get("google_places_api_key") or "").strip()),
        "has_serper_key": bool((s.get("serper_api_key") or "").strip()),
        "has_gemini_key": bool((s.get("gemini_api_key") or "").strip()),
        "has_groq_key": bool((s.get("groq_api_key") or "").strip()),
        "has_ui_password": bool((s.get("ui_password") or "").strip()),
        "overpass_url": s.get("overpass_url", ""),
        "max_leads_per_query": int(s.get("max_leads_per_query") or 60),
        "crawl_timeout_sec": int(s.get("crawl_timeout_sec") or 8),
        "check_dns_mx": s.get("check_dns_mx", "true") == "true",
        "crawl_websites": s.get("crawl_websites", "true") == "true",
        "use_ddgs_discovery": s.get("use_ddgs_discovery", "true") == "true",
    }


@app.put("/api/settings")
def save_settings(body: SettingsUpdate) -> dict[str, Any]:
    updates: dict[str, Any] = {}
    if body.google_places_api_key is not None:
        updates["google_places_api_key"] = body.google_places_api_key.strip()
    if body.serper_api_key is not None:
        updates["serper_api_key"] = body.serper_api_key.strip()
    if body.gemini_api_key is not None:
        updates["gemini_api_key"] = body.gemini_api_key.strip()
    if body.groq_api_key is not None:
        updates["groq_api_key"] = body.groq_api_key.strip()
    if body.ui_password is not None:
        updates["ui_password"] = body.ui_password.strip()
    if body.overpass_url is not None:
        updates["overpass_url"] = body.overpass_url.strip()
    if body.max_leads_per_query is not None:
        updates["max_leads_per_query"] = max(5, min(200, int(body.max_leads_per_query)))
    if body.crawl_timeout_sec is not None:
        updates["crawl_timeout_sec"] = max(3, min(20, int(body.crawl_timeout_sec)))
    if body.check_dns_mx is not None:
        updates["check_dns_mx"] = "true" if str(body.check_dns_mx).lower() in ("true", "1", "yes") else "false"
    if body.crawl_websites is not None:
        updates["crawl_websites"] = "true" if str(body.crawl_websites).lower() in ("true", "1", "yes") else "false"
    if body.use_ddgs_discovery is not None:
        updates["use_ddgs_discovery"] = "true" if str(body.use_ddgs_discovery).lower() in ("true", "1", "yes") else "false"
    update_settings(updates)
    return read_settings()
