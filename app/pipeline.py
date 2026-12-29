"""5-Agent Pipeline Orchestrator V3 — Additive (never deletes old data) + auto-backup!"""

from __future__ import annotations

import threading
from typing import Any

from app.agents.analyst import run_analyst
from app.agents.compiler import run_compiler
from app.agents.scout import discover_missing_websites, run_scout
from app.agents.validator import run_validator
from app.agents.verifier import run_verifier
from app.backups import create_backup
from app.database import create_run, get_settings, log_agent, update_run

_pipeline_lock = threading.Lock()


def start_full_pipeline_async(
    states: list[str],
    cities: list[str] | None,
    categories: list[str],
    max_per_query: int = 40,
    use_google_places: bool = True,
    use_serper: bool = True,
) -> int:
    run_id = create_run("full", states, cities or [], categories)

    def _worker() -> None:
        all_stats: dict[str, Any] = {}
        with _pipeline_lock:
            try:
                # Guarantee zero data loss: auto-backup before every new additive scrape!
                all_stats["backup"] = create_backup("auto_pre_run")
                log_agent(run_id, "backup", f"Auto-backup saved before scrape: {all_stats['backup']['json_file']} ({all_stats['backup']['lead_count']} existing leads kept safely).")

                update_run(run_id, current_agent="scout", progress_pct=10, stats=all_stats)
                all_stats["scout"] = run_scout(
                    run_id,
                    states=states,
                    cities=cities,
                    categories=categories,
                    max_per_query=max_per_query,
                    use_google_places=use_google_places,
                    use_serper=use_serper,
                )

                if get_settings().get("use_ddgs_discovery", "true").lower() == "true":
                    update_run(run_id, current_agent="scout", progress_pct=25, stats=all_stats)
                    all_stats["ddgs"] = discover_missing_websites(run_id=run_id, limit=min(25, max(10, max_per_query)))

                update_run(run_id, current_agent="validator", progress_pct=45, stats=all_stats)
                all_stats["validator"] = run_validator(run_id=run_id)

                update_run(run_id, current_agent="verifier", progress_pct=65, stats=all_stats)
                all_stats["verifier"] = run_verifier(run_id=run_id)

                update_run(run_id, current_agent="compiler", progress_pct=82, stats=all_stats)
                all_stats["compiler"] = run_compiler(run_id=run_id)

                update_run(run_id, current_agent="analyst", progress_pct=92, stats=all_stats)
                all_stats["analyst"] = run_analyst(run_id=run_id, limit=30)

                update_run(
                    run_id,
                    status="completed",
                    current_agent="done",
                    progress_pct=100,
                    stats=all_stats,
                    finished=True,
                )
            except Exception as exc:
                log_agent(run_id, "pipeline", f"Pipeline error: {exc}", level="error")
                update_run(
                    run_id,
                    status="failed",
                    error=str(exc),
                    stats=all_stats,
                    finished=True,
                )

    t = threading.Thread(target=_worker, daemon=True)
    t.start()
    return run_id


def start_single_agent_async(agent_name: str, force: bool = False) -> int:
    if agent_name not in ("validator", "verifier", "compiler", "analyst", "enrich_all"):
        raise ValueError(f"Unsupported single agent: {agent_name}")

    run_id = create_run(agent_name, [], [], [])

    def _worker() -> None:
        all_stats: dict[str, Any] = {}
        with _pipeline_lock:
            try:
                if agent_name in ("validator", "enrich_all"):
                    update_run(run_id, current_agent="validator", progress_pct=20)
                    all_stats["validator"] = run_validator(run_id=run_id, force=force)
                if agent_name in ("verifier", "enrich_all"):
                    update_run(run_id, current_agent="verifier", progress_pct=50, stats=all_stats)
                    all_stats["verifier"] = run_verifier(run_id=run_id, force=force)
                if agent_name in ("compiler", "enrich_all"):
                    update_run(run_id, current_agent="compiler", progress_pct=75, stats=all_stats)
                    all_stats["compiler"] = run_compiler(run_id=run_id)
                if agent_name in ("analyst", "enrich_all"):
                    update_run(run_id, current_agent="analyst", progress_pct=90, stats=all_stats)
                    all_stats["analyst"] = run_analyst(run_id=run_id, limit=30)

                update_run(
                    run_id,
                    status="completed",
                    current_agent="done",
                    progress_pct=100,
                    stats=all_stats,
                    finished=True,
                )
            except Exception as exc:
                log_agent(run_id, agent_name, f"Agent error: {exc}", level="error")
                update_run(
                    run_id,
                    status="failed",
                    error=str(exc),
                    stats=all_stats,
                    finished=True,
                )

    t = threading.Thread(target=_worker, daemon=True)
    t.start()
    return run_id


def start_discover_websites_async(limit: int = 25, track: str = "all") -> int:
    """Discover missing official websites via free `ddgs`, then run Agents 2 -> 3 -> 4 -> 5."""
    run_id = create_run("ddgs_rescue", [], [], [track])

    def _worker() -> None:
        all_stats: dict[str, Any] = {}
        with _pipeline_lock:
            try:
                update_run(run_id, current_agent="scout", progress_pct=15)
                all_stats["ddgs"] = discover_missing_websites(run_id=run_id, limit=limit, track=track)

                update_run(run_id, current_agent="validator", progress_pct=42, stats=all_stats)
                all_stats["validator"] = run_validator(run_id=run_id, force=False)

                update_run(run_id, current_agent="verifier", progress_pct=65, stats=all_stats)
                all_stats["verifier"] = run_verifier(run_id=run_id, force=False)

                update_run(run_id, current_agent="compiler", progress_pct=82, stats=all_stats)
                all_stats["compiler"] = run_compiler(run_id=run_id)

                update_run(run_id, current_agent="analyst", progress_pct=93, stats=all_stats)
                all_stats["analyst"] = run_analyst(run_id=run_id, limit=30)

                update_run(
                    run_id,
                    status="completed",
                    current_agent="done",
                    progress_pct=100,
                    stats=all_stats,
                    finished=True,
                )
            except Exception as exc:
                log_agent(run_id, "ddgs_rescue", f"Discovery error: {exc}", level="error")
                update_run(
                    run_id,
                    status="failed",
                    error=str(exc),
                    stats=all_stats,
                    finished=True,
                )

    t = threading.Thread(target=_worker, daemon=True)
    t.start()
    return run_id
