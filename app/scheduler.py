"""Daily Auto-Scheduler (APScheduler) — additive daily hunts, zero data deletion."""

from __future__ import annotations

import json
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from app.config import TARGET_STATES
from app.database import get_settings, log_agent, update_settings
from app.pipeline import start_full_pipeline_async

_scheduler: BackgroundScheduler | None = None
_JOB_ID = "daily_north_india_hunt"


def _pick_next_city_batch(states: list[str], cursor: int) -> tuple[list[str], int]:
    all_pairs: list[tuple[str, str]] = []
    for st in states:
        if st in TARGET_STATES:
            for city in TARGET_STATES[st]["cities"]:
                all_pairs.append((st, city))
    if not all_pairs:
        return [], 0
    idx = cursor % len(all_pairs)
    chosen_st, chosen_city = all_pairs[idx]
    return [chosen_city], (idx + 1) % len(all_pairs)


def _scheduled_job() -> None:
    s = get_settings()
    if s.get("schedule_enabled", "false").lower() != "true":
        return
    try:
        states = json.loads(s.get("schedule_states") or '["UP","UK","HP","HR","PB"]')
        categories = json.loads(s.get("schedule_categories") or '["school","coaching"]')
        max_q = int(s.get("schedule_max_per_query") or 20)
        cursor = int(s.get("schedule_cursor") or 0)
    except Exception:
        states, categories, max_q, cursor = ["UP", "UK", "HP", "HR", "PB"], ["school", "coaching"], 20, 0

    cities, next_cursor = _pick_next_city_batch(states, cursor)
    if not cities:
        return
    # Determine state of chosen city
    chosen_state = [st for st in states if st in TARGET_STATES and cities[0] in TARGET_STATES[st]["cities"]][:1]
    update_settings({"schedule_cursor": str(next_cursor)})
    log_agent(None, "scheduler", f"Daily auto-hunt triggered for {cities[0]} ({chosen_state[0] if chosen_state else ''}) — additive (keeps all old data).")
    start_full_pipeline_async(
        states=chosen_state or states[:1],
        cities=cities,
        categories=categories,
        max_per_query=max_q,
    )


def start_scheduler() -> None:
    global _scheduler
    if _scheduler is None:
        _scheduler = BackgroundScheduler()
        _scheduler.start()
    apply_schedule_from_settings()


def apply_schedule_from_settings() -> dict[str, Any]:
    global _scheduler
    if _scheduler is None:
        return {"enabled": False}

    if _scheduler.get_job(_JOB_ID):
        _scheduler.remove_job(_JOB_ID)

    s = get_settings()
    enabled = s.get("schedule_enabled", "false").lower() == "true"
    hhmm = (s.get("schedule_time") or "09:30").strip()
    try:
        hour, minute = [int(x) for x in hhmm.split(":", 1)]
        hour = max(0, min(23, hour))
        minute = max(0, min(59, minute))
    except Exception:
        hour, minute = 9, 30

    if enabled:
        _scheduler.add_job(
            _scheduled_job,
            CronTrigger(hour=hour, minute=minute),
            id=_JOB_ID,
            replace_existing=True,
        )
    job = _scheduler.get_job(_JOB_ID)
    return {
        "enabled": enabled,
        "time": f"{hour:02d}:{minute:02d}",
        "next_run": job.next_run_time.isoformat() if job and job.next_run_time else None,
        "states": json.loads(s.get("schedule_states") or '["UP","UK","HP","HR","PB"]'),
        "categories": json.loads(s.get("schedule_categories") or '["school","coaching"]'),
        "max_per_query": int(s.get("schedule_max_per_query") or 20),
        "cursor": int(s.get("schedule_cursor") or 0),
    }


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler:
        _scheduler.shutdown(wait=False)
        _scheduler = None
