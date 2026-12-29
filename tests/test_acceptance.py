"""Lead Engine V4 Acceptance Tests.

Tests:
  1. 50-lead labeled fixture: reports real Precision & Recall for valid phone,
     valid email, website-live (official vs aggregator/missing), and decision-maker extraction.
  2. Tri-state invariant: NO gap signal in leads.db is confirmed `NO` without a recorded source_url.
  3. Migration row preservation: verifies zero rows lost vs STEP 0 backup (76 leads).
  4. Offline fallback: verifies Agent 5 runs cleanly with Ollama disabled (`rule_engine`).
  5. Compliance gate & suppression list: verifies outreach_ready & export exclusion rules.
  6. Branded ReportLab PDF generation.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.agents.analyst import _rule_based_summary
from app.agents.compiler import generate_csv
from app.agents.validator import normalize_website, validate_email, validate_indian_phone
from app.agents.verifier import _extract_decision_maker
from app.compliance import evaluate_outreach_ready
from app.database import init_db, get_conn
from app.reports import build_branded_audit_pdf

FIXTURE_PATH = Path(__file__).resolve().parent / "fixture_50_leads.json"


def build_50_lead_fixture() -> list[dict]:
    """Deterministic labeled fixture of 50 North India leads covering hard edge cases."""
    cases = []
    # 20 clean valid mobile + email + official site + decision maker
    valid_samples = [
        ("Shivalik Public School", "+91 9811223341", "principal@shivalik.edu.in", "https://shivalik.edu.in", "Principal: Dr. Rajesh Sharma welcomes all parents."),
        ("Doon Valley Academy", "9876501122", "info@doonvalley.in", "https://www.doonvalley.in", "Mrs. Kavita Rawat, Principal leads the campus."),
        ("Greenfield Senior Secondary", "09837011223", "office@greenfield.org", "https://greenfield.org", "Director: Mr. Anil Verma oversees academics."),
        ("Himalayan Public School", "+91-9412011223", "contact@himalayanps.in", "http://himalayanps.in", "Name of the Principal: Ms. Sunita Negi"),
        ("Apex Coaching Noida", "9990011223", "admissions@apexnoida.in", "https://apexnoida.in", "Founder: Mr. Vikram Mehta teaches Physics."),
        ("Sutlej Convent School", "9814011224", "hello@sutlejconvent.in", "https://sutlejconvent.in", "Principal: Fr. Thomas Mathew"),
        ("Haryana Vidya Mandir", "9812011225", "admin@hvmkarnal.in", "https://hvmkarnal.in", "Dr. Neeru Gupta, Principal"),
        ("Shimla Heritage School", "9418011226", "mail@shimlaheritage.in", "https://shimlaheritage.in", "Principal: Smt. Asha Thakur"),
        ("Ganga International Roorkee", "9760011227", "desk@gangaintl.in", "https://gangaintl.in", "Principal: Prof. Harish Joshi"),
        ("Model Town Fitness Ludhiana", "9872011228", "team@mtfitness.in", "https://mtfitness.in", "Owner: Mr. Gurpreet Singh"),
        ("CareWell Clinic Gurugram", "9810011229", "care@carewellggn.in", "https://carewellggn.in", "Director: Dr. Meera Kapoor"),
        ("Varanasi Public Academy", "9415011230", "vpa@varanasipa.in", "https://varanasipa.in", "Principal: Mr. Ashok Tiwari"),
        ("Kangra Scholars School", "9816011231", "info@kangrascholars.in", "https://kangrascholars.in", "Principal: Mrs. Rekha Katoch"),
        ("Amritsar Science Classes", "9876111232", "join@asrscience.in", "https://asrscience.in", "Director: Mr. Manpreet Gill"),
        ("Lucknow Modern Convent", "9415211233", "lmc@lucknowmodern.in", "https://lucknowmodern.in", "Dr. S.K. Mishra, Principal"),
        ("Panipat Industrial Works", "9813011234", "hr@panipatworks.in", "https://panipatworks.in", "Director: Mr. Ramesh Hooda"),
        ("Solan Pinewood School", "9817011235", "pinewood@solanps.in", "https://solanps.in", "Principal: Ms. Priya Sood"),
        ("Haridwar Rishi School", "9411011236", "rishi@haridwarps.in", "https://haridwarps.in", "Principal: Shri Devendra Bhatt"),
        ("Jalandhar Bright Coaching", "9814111237", "bright@jalcoach.in", "https://jalcoach.in", "Founder: Mr. Rohit Arora"),
        ("Meerut Global School", "9761011238", "global@meerutgs.in", "https://meerutgs.in", "Mrs. Anju Tyagi, Principal"),
    ]
    for name, ph, em, url, text in valid_samples:
        cases.append({
            "name": name, "raw_phone": ph, "raw_email": em, "raw_url": url, "text": text,
            "labels": {"valid_phone": True, "valid_email": True, "official_site": True, "has_dm": True},
        })

    # 10 dummy/invalid phone + disposable/malformed email + social/aggregator URL + no DM
    bad_samples = [
        ("Fake School 1", "9999999999", "foo@mailinator.com", "https://www.justdial.com/xyz", "Welcome to our school page."),
        ("Fake School 2", "1234567890", "test@yopmail.com", "https://www.facebook.com/fakeschool", "Best school in city contact office."),
        ("Fake School 3", "0000000000", "bad-email@", "https://www.shiksha.com/school", "Admission open for session."),
        ("Fake School 4", "98765", "logo@site.png", "https://www.instagram.com/abc", "Quality education for kids."),
        ("Fake School 5", "1111111111", "noreply@school.in", "https://www.indiamart.com/item", "Call school office desk."),
        ("Fake School 6", "9876543210", "demo@tempmail.com", "https://collegedunia.com/abc", "Facilities include playground."),
        ("Fake School 7", "5551234567", "admin@10minutemail.com", "https://maps.google.com/?q=1", "Top ranked institute."),
        ("Fake School 8", "6666666666", "hello@guerrillamail.com", "https://wa.me/919999999999", "About our history and vision."),
        ("Fake School 9", "8888888888", "fake@example.com", "", "No website listed yet."),
        ("Fake School 10", "", "info@trashmail.com", "https://www.edustoke.com/x", "School timings 8am to 2pm."),
    ]
    for name, ph, em, url, text in bad_samples:
        cases.append({
            "name": name, "raw_phone": ph, "raw_email": em, "raw_url": url, "text": text,
            "labels": {"valid_phone": False, "valid_email": False, "official_site": False, "has_dm": False},
        })

    # 10 landline-only (valid_phone must be False!) + good email + official site + no DM
    landline_samples = [
        ("Old Doon School A", "0135-2745678", "contact@olddoon-a.in", "https://olddoon-a.in", "Established 1954 in Dehradun."),
        ("Old Doon School B", "01352654321", "mail@olddoon-b.org", "https://olddoon-b.org", "Campus spread over 5 acres."),
        ("Noida Heritage C", "0120-2415050", "info@noidahc.in", "https://noidahc.in", "CBSE affiliated school."),
        ("Lucknow Inter D", "0522-2234567", "desk@lkointerd.in", "https://lkointerd.in", "Morning assembly at 7:45 AM."),
        ("Shimla Convent E", "0177-2658901", "office@shimlaconvente.in", "https://shimlaconvente.in", "Library has 12000 books."),
        ("Ambala Public F", "0171-2643210", "apf@ambalaps.in", "https://ambalaps.in", "Sports day every November."),
        ("Patiala Model G", "0175-2219876", "pmg@patialamodel.in", "https://patialamodel.in", "Smart classrooms enabled."),
        ("Karnal Academy H", "0184-2256789", "info@karnalacad.in", "https://karnalacad.in", "Computer lab available."),
        ("Roorkee School I", "01332-271234", "desk@roorkeei.in", "https://roorkeei.in", "Transport routes cover city."),
        ("Mohali School J", "0172-2223456", "admin@mohalij.in", "https://mohalij.in", "Science fair winner."),
    ]
    for name, ph, em, url, text in landline_samples:
        cases.append({
            "name": name, "raw_phone": ph, "raw_email": em, "raw_url": url, "text": text,
            "labels": {"valid_phone": False, "valid_email": True, "official_site": True, "has_dm": False},
        })

    # 10 mixed edge cases (valid mobile, bad/missing email, mixed URL, mixed DM)
    mixed_samples = [
        ("Edge 1", "+919871234560", "", "https://edge1school.in", "Principal: Dr. Alok Kumar", True, False, True, True),
        ("Edge 2", "09811198765", "x@yopmail.com", "", "Office desk message", True, False, False, False),
        ("Edge 3", "919999123456", "real@edge3.edu.in", "https://facebook.com/edge3", "Admissions team", True, True, False, False),
        ("Edge 4", "", "real@edge4.org", "https://edge4.org", "Director: Mrs. Ritu Jain", False, True, True, True),
        ("Edge 5", "7011223344", "", "http://edge5gym.in", "Call owner anytime", True, False, True, False),
        ("Edge 6", "6395114363", "test@example.com", "https://edge6.com", "Principal: Mr. K.P. Rao", True, False, True, True),
        ("Edge 7", "0001112223", "good@edge7.in", "https://edge7.in", "No name here", False, True, True, False),
        ("Edge 8", "8123456789", "good@edge8.co.in", "https://www.justdial.com/edge8", "Founded 2010", True, True, False, False),
        ("Edge 9", "9000000000", "", "https://edge9.in", "Principal: Smt. Geeta Pant", False, False, True, True),
        ("Edge 10", "7895001122", "valid@edge10.in", "https://edge10.in", "Dr. Mohit Sinha, Principal", True, True, True, True),
    ]
    for name, ph, em, url, text, vp, ve, osite, hdm in mixed_samples:
        cases.append({
            "name": name, "raw_phone": ph, "raw_email": em, "raw_url": url, "text": text,
            "labels": {"valid_phone": vp, "valid_email": ve, "official_site": osite, "has_dm": hdm},
        })

    assert len(cases) == 50
    FIXTURE_PATH.write_text(json.dumps(cases, indent=2), encoding="utf-8")
    return cases


def _prf(tp: int, fp: int, fn: int) -> tuple[float, float]:
    prec = tp / (tp + fp) if (tp + fp) else 0.0
    rec = tp / (tp + fn) if (tp + fn) else 0.0
    return round(prec, 3), round(rec, 3)


def run_all_tests() -> None:
    print("=== LEAD ENGINE V4 ACCEPTANCE TESTS ===\n")

    # 1. 50-lead labeled fixture precision/recall
    cases = json.loads(FIXTURE_PATH.read_text(encoding="utf-8")) if FIXTURE_PATH.exists() else build_50_lead_fixture()
    stats = {k: {"tp": 0, "fp": 0, "fn": 0, "tn": 0} for k in ("valid_phone", "valid_email", "official_site", "has_dm")}
    for c in cases:
        _, _, p_ok, _ = validate_indian_phone(c["raw_phone"])
        _, e_ok, _ = validate_email(c["raw_email"], check_dns=False)
        site_url, _ = normalize_website(c["raw_url"])
        dm_name, _ = _extract_decision_maker(c["text"])
        preds = {
            "valid_phone": bool(p_ok),
            "valid_email": bool(e_ok),
            "official_site": bool(site_url),
            "has_dm": bool(dm_name),
        }
        for k in stats:
            gold = bool(c["labels"][k])
            pred = preds[k]
            if pred and gold:
                stats[k]["tp"] += 1
            elif pred and not gold:
                stats[k]["fp"] += 1
            elif not pred and gold:
                stats[k]["fn"] += 1
            else:
                stats[k]["tn"] += 1

    print(f"1. 50-Lead Labeled Fixture ({len(cases)} leads):")
    for k, s in stats.items():
        p, r = _prf(s["tp"], s["fp"], s["fn"])
        print(f"   - {k:15s}  precision={p:.3f}  recall={r:.3f}  (TP={s['tp']} FP={s['fp']} FN={s['fn']} TN={s['tn']})")
        assert p >= 0.90 and r >= 0.90, f"{k} below 0.90 threshold!"

    # 2. DB migration row preservation check vs pre_v4_step0 backup
    init_db()
    bkp_db = sorted((ROOT / "data" / "backups").glob("*_pre_v4_step0.db"))
    assert bkp_db, "pre_v4_step0 backup missing!"
    b_conn = sqlite3.connect(str(bkp_db[-1]))
    before_leads = b_conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
    b_conn.close()
    conn = get_conn()
    after_leads = conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
    print(f"\n2. Migration Row Preservation: before={before_leads} -> after={after_leads}")
    assert after_leads >= before_leads, "Row loss detected!"

    # 3. Tri-state invariant: no confirmed NO without recorded source_url in signal_evidence
    sig_cols = [
        "computer_lab", "science_lab", "robotics_lab", "coding_curriculum",
        "smart_class", "erp_software", "lms_online", "attendance_system",
    ]
    violations = 0
    for sc in sig_cols:
        bad = conn.execute(
            f"""
            SELECT COUNT(*) FROM leads l
            WHERE l.sig_{sc} = 'NO'
              AND NOT EXISTS (
                SELECT 1 FROM signal_evidence se
                WHERE se.lead_id = l.id AND se.signal_name = ? AND se.value = 'NO' AND se.source_url != ''
              )
            """,
            (sc,),
        ).fetchone()[0]
        violations += bad
    print(f"3. Confirmed-NO Evidence URL Invariant: violations={violations}")
    assert violations == 0, f"Found {violations} confirmed-NO signal(s) without evidence URL!"

    # 4. Offline deterministic fallback test (Ollama disabled)
    tier, summary = _rule_based_summary({
        "track": "school", "city": "Dehradun", "board_type": "CBSE",
        "website_status": "live", "has_robotics_lab": 0, "has_erp_software": 0,
    })
    assert tier and summary
    print(f"4. Offline Fallback (Ollama disabled): OK -> [{tier}] {summary}")

    # 5. Compliance gate test
    supp = ({"9811223344"}, {"optout@school.in"}, {"blocked.com"})
    r1, _ = evaluate_outreach_ready({"validation_status": "VALID", "mobile_valid": 1, "mobile": "+91 9811223344", "consent_basis": "EXPLICIT", "ncpr_status": "CLEAR"}, supp)
    r2, _ = evaluate_outreach_ready({"validation_status": "VALID", "mobile_valid": 1, "mobile": "+91 9800001122", "consent_basis": "NONE", "ncpr_status": "UNKNOWN"}, supp)
    r3, _ = evaluate_outreach_ready({"validation_status": "PARTIAL", "mobile_valid": 0, "email_valid": 1, "email": "a@b.in", "consent_basis": "EXPLICIT", "ncpr_status": "CLEAR"}, supp)
    r4, _ = evaluate_outreach_ready({"validation_status": "VALID", "mobile_valid": 1, "mobile": "+91 9800001122", "consent_basis": "EXPLICIT", "ncpr_status": "CLEAR"}, supp)
    assert (r1, r2, r3, r4) == (0, 0, 0, 1)
    print("5. Compliance Gate (suppression + consent + valid phone): PASS (0, 0, 0, 1)")

    # 6. Branded ReportLab PDF generation
    sample_row = dict(conn.execute("SELECT * FROM leads WHERE validation_status != 'TRASH' LIMIT 1").fetchone())
    conn.close()
    pdf_bytes = build_branded_audit_pdf(sample_row, [], [])
    assert pdf_bytes.startswith(b"%PDF-") and len(pdf_bytes) > 1500
    print(f"6. Branded ReportLab PDF: PASS ({len(pdf_bytes)} bytes)")

    # 7. CSV export smoke test
    fn, txt, cnt = generate_csv(track="school")
    assert "OUTREACH_READY" in txt or "REVIEW_REQUIRED" in txt
    assert "heuristic, not calibrated" in txt
    print(f"7. V4 School CSV Export: PASS ({fn}, {cnt} rows)")

    print("\nALL V4 ACCEPTANCE TESTS PASSED!")


if __name__ == "__main__":
    run_all_tests()
