"""Calibrated logistic regression scoring (scikit-learn) + outcome matching (RapidFuzz + jellyfish).

Strict honesty rule:
  - Requires >= 30 logged outcomes per track (`school` or `business`) to fit a model.
  - Below 30 outcomes, scoring stays explicitly labeled `"heuristic, not calibrated"`.
  - Never fabricates AUC or conversion numbers.
"""

from __future__ import annotations

import pickle
from pathlib import Path
from typing import Any

import jellyfish
import numpy as np
from rapidfuzz import fuzz

from app.database import DATA_DIR, get_conn, utc_now

MODELS_DIR = DATA_DIR / "models"
MIN_OUTCOMES_TO_FIT = 30

FEATURE_COLS = [
    "phone_score",
    "email_score",
    "has_website",
    "has_ssl",
    "has_whatsapp_link",
    "sig_no_erp",
    "sig_no_robotics",
    "sig_no_lms",
    "has_decision_maker",
    "domain_age_norm",
]


def _extract_features(row: dict[str, Any]) -> list[float]:
    age = row.get("domain_age_days")
    age_norm = min(1.0, max(0.0, float(age) / 3650.0)) if age is not None else 0.0
    return [
        float(row.get("phone_score") or 0.0),
        float(row.get("email_score") or 0.0),
        1.0 if row.get("has_website") else 0.0,
        1.0 if row.get("has_ssl") else 0.0,
        1.0 if row.get("has_whatsapp_link") else 0.0,
        1.0 if row.get("sig_erp_software") == "NO" else 0.0,
        1.0 if row.get("sig_robotics_lab") == "NO" else 0.0,
        1.0 if row.get("sig_lms_online") == "NO" else 0.0,
        1.0 if (row.get("decision_maker_name") or "").strip() else 0.0,
        age_norm,
    ]


def get_model_status() -> dict[str, Any]:
    conn = get_conn()
    try:
        out: dict[str, Any] = {}
        for track in ("school", "business"):
            n_out = conn.execute(
                """
                SELECT COUNT(*) c FROM outcomes o
                JOIN leads l ON l.id = o.lead_id
                WHERE l.track = ?
                """,
                (track,),
            ).fetchone()["c"]
            n_pos = conn.execute(
                """
                SELECT COUNT(*) c FROM outcomes o
                JOIN leads l ON l.id = o.lead_id
                WHERE l.track = ? AND (o.replied_at IS NOT NULL AND o.replied_at != '' OR o.meeting_booked = 1 OR o.deal_status = 'WON')
                """,
                (track,),
            ).fetchone()["c"]
            active = conn.execute(
                "SELECT * FROM model_runs WHERE track=? AND active=1 ORDER BY id DESC LIMIT 1",
                (track,),
            ).fetchone()
            out[track] = {
                "outcomes_count": n_out,
                "positive_count": n_pos,
                "min_required": MIN_OUTCOMES_TO_FIT,
                "ready_to_fit": n_out >= MIN_OUTCOMES_TO_FIT and n_pos >= 5 and (n_out - n_pos) >= 5,
                "mode": "fitted_logreg_isotonic" if active else "heuristic, not calibrated",
                "active_model": dict(active) if active else None,
            }
        return out
    finally:
        conn.close()


def fit_track_model(track: str) -> dict[str, Any]:
    """Fit LogisticRegression + isotonic calibration on a holdout split when >= 30 outcomes exist."""
    if track not in ("school", "business"):
        raise ValueError("track must be 'school' or 'business'")

    from sklearn.calibration import CalibratedClassifierCV
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import brier_score_loss, roc_auc_score
    from sklearn.model_selection import train_test_split

    conn = get_conn()
    try:
        rows = conn.execute(
            """
            SELECT l.*, o.replied_at, o.meeting_booked, o.deal_status
            FROM outcomes o
            JOIN leads l ON l.id = o.lead_id
            WHERE l.track = ?
            """,
            (track,),
        ).fetchall()

        n = len(rows)
        if n < MIN_OUTCOMES_TO_FIT:
            return {
                "fitted": False,
                "track": track,
                "mode": "heuristic, not calibrated",
                "n_samples": n,
                "reason": f"Need at least {MIN_OUTCOMES_TO_FIT} logged outcomes for '{track}' (currently {n}).",
            }

        X = np.array([_extract_features(dict(r)) for r in rows], dtype=float)
        y = np.array(
            [1 if ((r["replied_at"] or "").strip() or r["meeting_booked"] or r["deal_status"] == "WON") else 0 for r in rows],
            dtype=int,
        )
        n_pos = int(y.sum())
        if n_pos < 5 or (n - n_pos) < 5:
            return {
                "fitted": False,
                "track": track,
                "mode": "heuristic, not calibrated",
                "n_samples": n,
                "n_positive": n_pos,
                "reason": "Need at least 5 positive and 5 negative outcomes to evaluate a holdout split.",
            }

        X_tr, X_te, y_tr, y_te = train_test_split(X, y, test_size=0.25, stratify=y, random_state=42)
        base = LogisticRegression(max_iter=500, class_weight="balanced")
        # Use 3-fold CV for small datasets
        cv_folds = 3 if min(int(y_tr.sum()), int((1 - y_tr).sum())) >= 3 else 2
        model = CalibratedClassifierCV(base, method="isotonic", cv=cv_folds)
        model.fit(X_tr, y_tr)
        probs = model.predict_proba(X_te)[:, 1]
        auc = float(roc_auc_score(y_te, probs))
        brier = float(brier_score_loss(y_te, probs))

        MODELS_DIR.mkdir(parents=True, exist_ok=True)
        model_path = MODELS_DIR / f"logreg_iso_{track}.pkl"
        with open(model_path, "wb") as f:
            pickle.dump({"model": model, "features": FEATURE_COLS, "roc_auc": auc, "brier": brier}, f)

        conn.execute("UPDATE model_runs SET active=0 WHERE track=?", (track,))
        conn.execute(
            """
            INSERT INTO model_runs (track, trained_at, n_samples, n_positive, roc_auc, brier_score, active, model_path, notes)
            VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (track, utc_now(), n, n_pos, round(auc, 4), round(brier, 4), str(model_path), f"Holdout 25%, isotonic cv={cv_folds}"),
        )
        conn.commit()
        return {
            "fitted": True,
            "track": track,
            "mode": "fitted_logreg_isotonic",
            "n_samples": n,
            "n_positive": n_pos,
            "roc_auc": round(auc, 4),
            "brier_score": round(brier, 4),
        }
    finally:
        conn.close()


def predict_probability(row: dict[str, Any]) -> tuple[float | None, str]:
    """Return (probability, score_mode) — never fabricates probabilities when unfitted."""
    track = row.get("track") or "business"
    model_path = MODELS_DIR / f"logreg_iso_{track}.pkl"
    if not model_path.exists():
        return None, "heuristic, not calibrated"
    try:
        with open(model_path, "rb") as f:
            bundle = pickle.load(f)
        X = np.array([_extract_features(row)], dtype=float)
        prob = float(bundle["model"].predict_proba(X)[0, 1])
        return round(prob, 4), "fitted_logreg_isotonic"
    except Exception:
        return None, "heuristic, not calibrated"


def match_lead_for_outcome(name: str, city: str = "", phone: str = "") -> dict[str, Any] | None:
    """Match an outcome log entry to the best lead using phone exact, RapidFuzz & jellyfish Jaro-Winkler."""
    conn = get_conn()
    try:
        import re
        digits = re.sub(r"\D", "", phone or "")
        if len(digits) >= 10:
            row = conn.execute(
                "SELECT id, name, city, state, mobile FROM leads WHERE replace(replace(replace(mobile,' ',''),'-',''),'+','') LIKE ? LIMIT 1",
                (f"%{digits[-10:]}",),
            ).fetchone()
            if row:
                return {"lead": dict(row), "match_method": "phone_exact", "confidence": 1.0}

        rows = conn.execute("SELECT id, name, city, state, mobile FROM leads WHERE validation_status != 'TRASH'").fetchall()
        target_name = (name or "").lower().strip()
        target_city = (city or "").lower().strip()
        best = None
        best_score = 0.0
        for r in rows:
            if target_city and r["city"] and target_city not in r["city"].lower() and r["city"].lower() not in target_city:
                continue
            cand = (r["name"] or "").lower().strip()
            jw = jellyfish.jaro_winkler_similarity(target_name, cand) * 100.0
            ts = float(fuzz.token_sort_ratio(target_name, cand))
            score = 0.5 * jw + 0.5 * ts
            if score > best_score:
                best_score = score
                best = dict(r)
        if best and best_score >= 78.0:
            return {"lead": best, "match_method": "rapidfuzz_jaro_winkler", "confidence": round(best_score / 100.0, 3)}
        return None
    finally:
        conn.close()
