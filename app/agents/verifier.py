"""Agent 3: Verifier / Intelligence — Inspects websites & public details to detect labs, robotics, ERP, LMS & write tailored pitch."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import io
import re
import time
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from app.agents.validator import get_phone_carrier, smtp_probe_email, validate_email, validate_indian_phone
from app.config import USER_AGENT
from app.crawlers.spider import crawl_batch_with_scrapy, extract_clean_text, extract_pdf_tables_text, extract_structured_data
from app.database import get_conn, get_settings, log_agent, record_provenance, record_signal_evidence, utc_now

try:
    from playwright.sync_api import sync_playwright as _sync_playwright
except Exception:
    _sync_playwright = None

try:
    from pypdf import PdfReader as _PdfReader
except Exception:
    _PdfReader = None

SCHOOL_SIGNAL_PATTERNS = {
    "computer_lab": re.compile(
        r"\b(computer\s*lab|it\s*lab|ict\s*lab|informatics\s*lab|computer\s*education|computer\s*centre|computer\s*room)\b",
        re.I,
    ),
    "science_lab": re.compile(
        r"\b(science\s*lab|physics\s*lab|chemistry\s*lab|biology\s*lab|composite\s*lab|bio\s*lab|chem\s*lab)\b",
        re.I,
    ),
    "robotics_lab": re.compile(
        r"\b(robotics\s*lab|robotics|atal\s*tinkering|atl\s*lab|stem\s*lab|steam\s*lab|ai\s*lab|artificial\s*intelligence\s*lab|drone\s*lab|3d\s*print|arduino|tinkering\s*lab|innovation\s*lab)\b",
        re.I,
    ),
    "coding_curriculum": re.compile(
        r"\b(robotics\s*curriculum|stem\s*curriculum|steam\s*curriculum|coding\s*class|coding\s*curriculum|scratch\s*programming|python\s*programming|robotics\s*course|ai\s*curriculum)\b",
        re.I,
    ),
    "smart_class": re.compile(
        r"\b(smart\s*class|smart\s*board|digital\s*class|interactive\s*panel|smart\s*classroom|educomp|tata\s*classedge)\b",
        re.I,
    ),
    "erp_software": re.compile(
        r"\b(school\s*erp|parent\s*portal|student\s*portal|online\s*fee|pay\s*fee|fee\s*payment|erp\s*login|entab|campuscare|fedena|edunext|schoolpad|myclassboard|skolaro|teachmint|classplus|neverskip|mcgraw|school\s*app|android\s*app|download\s*app)\b",
        re.I,
    ),
    "attendance_system": re.compile(
        r"\b(biometric|rfid|face\s*attendance|digital\s*attendance|sms\s*alert|attendance\s*app|gps\s*bus)\b",
        re.I,
    ),
}

COACHING_ONLINE_PATTERNS = re.compile(
    r"\b(lms|live\s*class|online\s*class|recorded\s*lecture|recorded\s*video|classplus|graphiy|teachmint|app\s*store|play\.google\.com|student\s*portal|online\s*test\s*series|zoom\s*class|hybrid\s*batch|e-learning|elearning)\b",
    re.I,
)

BUSINESS_SOFTWARE_PATTERNS = {
    "gym": re.compile(
        r"\b(member\s*portal|membership\s*app|gym\s*software|gym\s*management|book\s*trial|online\s*booking|biometric|qr\s*check-?in|fitpass)\b",
        re.I,
    ),
    "clinic": re.compile(
        r"\b(online\s*appointment|book\s*appointment|patient\s*portal|hmis|hospital\s*management|clinic\s*software|practo|teleconsult|lab\s*report\s*online|download\s*report)\b",
        re.I,
    ),
    "office_factory": re.compile(
        r"\b(erp|hrms|biometric|attendance\s*system|payroll\s*software|sap|zoho|tally\s*prime|keka|greythr|employee\s*portal)\b",
        re.I,
    ),
    "salon_retail": re.compile(
        r"\b(book\s*now|online\s*booking|pos|billing\s*software|inventory|loyalty\s*app|e-?commerce|shop\s*online|add\s*to\s*cart)\b",
        re.I,
    ),
    "hotel_pg": re.compile(
        r"\b(book\s*now|online\s*booking|check-?in|room\s*booking|pms|channel\s*manager|tenant\s*app|rent\s*online|makemytrip|booking\.com|goibibo)\b",
        re.I,
    ),
}

BOARD_PATTERNS = [
    (re.compile(r"\bcbse\b|central\s*board\s*of\s*secondary", re.I), "CBSE"),
    (re.compile(r"\bicse\b|\bcisce\b|\bisc\b", re.I), "ICSE/ISC"),
    (re.compile(r"\bib\s*world\b|\bigcse\b|\bcambridge\b", re.I), "IB/Cambridge"),
    (re.compile(r"\bupmsp\b|\bup\s*board\b", re.I), "State Board (UPMSP)"),
    (re.compile(r"\bubse\b|\buk\s*board\b|\buttarakhand\s*board\b", re.I), "State Board (UK)"),
    (re.compile(r"\bhpbose\b|\bhimachal\s*board\b", re.I), "State Board (HPBOSE)"),
    (re.compile(r"\bhbse\b|\bharyana\s*board\b", re.I), "State Board (HBSE)"),
    (re.compile(r"\bpseb\b|\bpunjab\s*school\s*education\s*board\b", re.I), "State Board (PSEB)"),
]

PHONE_TEXT_RE = re.compile(r"(?:\+91[\s\-]?|0)?[6-9]\d{4}[\s\-]?\d{5}")
EMAIL_TEXT_RE = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")
RELEVANT_LINK_RE = re.compile(
    r"(contact|about|facilit|infra|lab|robot|stem|academic|admission|portal|erp|fee|curriculum|app|mandatory|disclosure|principal|management|director|leadership|founder|appendix)",
    re.I,
)
DISCLOSURE_LINK_RE = re.compile(r"(mandatory[\s_\-]*public[\s_\-]*disclosure|mandatory[\s_\-]*disclosure|appendix[\s_\-]*ix|cbse[\s_\-]*disclosure)", re.I)

DECISION_MAKER_PATTERNS = [
    (re.compile(r"(?:[Nn]ame\s+of\s+(?:the\s+)?)?[Pp]rincipal(?:\s*[:\-]\s*|\s+is\s+|\s+)((?:Dr|Mr|Mrs|Ms|Shri|Smt|Prof|Fr|Sr|Rev|DR|MR|MRS|MS)\.?\s+[A-Z][A-Za-z\.]+(?:\s+[A-Z][A-Za-z\.]+){0,3})"), "Principal"),
    (re.compile(r"((?:Dr|Mr|Mrs|Ms|Shri|Smt|Prof|Fr|Sr|Rev|DR|MR|MRS|MS)\.?\s+[A-Z][A-Za-z\.]+(?:\s+[A-Z][A-Za-z\.]+){0,3})\s*[,(\-]\s*[Pp]rincipal\b"), "Principal"),
    (re.compile(r"(?:[Dd]irector|[Ff]ounder|[Cc]hairman|[Cc]hairperson|[Hh]eadmaster|[Hh]eadmistress|[Oo]wner|[Mm]anaging\s+[Dd]irector)(?:\s*[:\-]\s*|\s+)((?:Dr|Mr|Mrs|Ms|Shri|Smt|Prof|Fr|Sr|Rev|DR|MR|MRS|MS)\.?\s+[A-Z][A-Za-z\.]+(?:\s+[A-Z][A-Za-z\.]+){0,3})"), "Director / Founder"),
]

_BAD_NAME_WORDS = {"school", "college", "cbse", "email", "phone", "address", "name", "qualification", "details", "contact", "office", "desk", "message", "sir", "madam", "india", "public", "private", "trust", "note", "founder", "learning", "principal", "director", "has", "is", "was", "are", "and", "worked", "gives"}


def _extract_decision_maker(text: str) -> tuple[str, str]:
    sample = (text or "")[:60000]
    for pat, role in DECISION_MAKER_PATTERNS:
        for m in pat.finditer(sample):
            cand = re.sub(r"\s+", " ", m.group(1)).strip(" .,-:;")
            words = [w.strip(".").lower() for w in cand.split()]
            if len(words) < 2 or len(words) > 5 or len(cand) > 48:
                continue
            if any(w in _BAD_NAME_WORDS for w in words):
                continue
            return cand, role
    return "", ""


def _parse_disclosure_summary(text: str) -> str:
    if not text:
        return ""
    bits: list[str] = []
    aff = re.search(r"affiliation\s*(?:no|number)?\.?\s*[:\-]?\s*(\d{6,8})", text, re.I)
    if aff:
        bits.append(f"Aff No: {aff.group(1)}")
    comp = re.search(r"(?:computer\s*labs?|no\.?\s*of\s*computer\s*labs?)\s*[:\-]?\s*(\d{1,2})\b", text, re.I)
    if comp:
        bits.append(f"Computer Labs: {comp.group(1)}")
    sci = re.search(r"(?:science\s*labs?|composite\s*science\s*lab)\s*[:\-]?\s*(\d{1,2})\b", text, re.I)
    if sci:
        bits.append(f"Science Labs: {sci.group(1)}")
    rooms = re.search(r"(?:class\s*rooms?|no\.?\s*of\s*class\s*rooms?)\s*[:\-]?\s*(\d{1,3})\b", text, re.I)
    if rooms:
        bits.append(f"Classrooms: {rooms.group(1)}")
    internet = re.search(r"internet\s*facility\s*[:\-]?\s*(yes|no)", text, re.I)
    if internet:
        bits.append(f"Internet: {internet.group(1).upper()}")
    return " | ".join(bits)


def _whois_domain_age(url: str) -> tuple[int | None, str]:
    """Return (age_days, iso_created_date) using python-whois (MIT)."""
    if not url:
        return None, ""
    try:
        import whois
        from datetime import datetime, timezone
        host = re.sub(r"^www\.", "", urlparse(url).netloc.lower().split(":")[0])
        if not host or "." not in host:
            return None, ""
        w = whois.whois(host)
        cd = w.creation_date
        if isinstance(cd, list):
            cd = cd[0]
        if not cd:
            return None, ""
        if cd.tzinfo is None:
            cd = cd.replace(tzinfo=timezone.utc)
        age = max(0, (datetime.now(timezone.utc) - cd).days)
        return int(age), cd.date().isoformat()
    except Exception:
        return None, ""


def _fetch_pdf_text(client: httpx.Client, pdf_url: str, timeout_sec: float = 10.0) -> str:
    """Use pdfplumber table extractor (with pypdf fallback) for CBSE Mandatory Disclosure PDFs."""
    try:
        resp = client.get(pdf_url, headers={"User-Agent": USER_AGENT}, timeout=timeout_sec, follow_redirects=True)
        if resp.status_code != 200 or len(resp.content) > 2_500_000:
            return ""
        return extract_pdf_tables_text(resp.content)
    except Exception:
        return ""


def _detect_tech_stack(html: str, headers: dict[str, str]) -> list[str]:
    low = (html or "").lower()
    hdr = {k.lower(): str(v).lower() for k, v in (headers or {}).items()}
    found: list[str] = []

    checks = [
        ("WordPress", "wp-content/" in low or "wp-includes/" in low or "wordpress" in hdr.get("x-powered-by", "")),
        ("Wix", "wixstatic.com" in low or "wix.com" in low),
        ("Shopify", "cdn.shopify.com" in low),
        ("Webflow", "webflow.com" in low or "data-wf-site" in low),
        ("Squarespace", "squarespace.com" in low),
        ("Next.js", "__next_data__" in low or "/_next/static/" in low),
        ("React SPA", 'id="root"' in low or "react-dom" in low or "__react" in low),
        ("Angular", "ng-version=" in low),
        ("Vue.js", "data-v-" in low or "__vue__" in low),
        ("Laravel", "laravel_session" in hdr.get("set-cookie", "") or "csrf-token" in low and "laravel" in low),
        ("PHP", "php" in hdr.get("x-powered-by", "") or ".php" in low[:8000]),
        ("ASP.NET", "asp.net" in hdr.get("x-powered-by", "") or "__viewstate" in low),
        ("Bootstrap", "bootstrap.min.css" in low or "bootstrap@" in low),
        ("Tailwind", "tailwindcss" in low),
        ("jQuery", "jquery" in low),
        ("Cloudflare", "cloudflare" in hdr.get("server", "") or "cf-ray" in hdr),
        ("Google Analytics/GTM", "googletagmanager.com" in low or "gtag(" in low),
        ("Moodle LMS", "moodle" in low),
    ]
    for label, hit in checks:
        if hit and label not in found:
            found.append(label)

    # Known Indian School ERP / Coaching LMS vendors
    for vendor, pat in [
        ("Entab ERP", "entab"),
        ("Edunext ERP", "edunext"),
        ("Fedena ERP", "fedena"),
        ("CampusCare", "campuscare"),
        ("SchoolPad", "schoolpad"),
        ("MyClassBoard", "myclassboard"),
        ("Teachmint", "teachmint"),
        ("Classplus", "classplus"),
    ]:
        if pat in low:
            found.append(vendor)
    return found


def _render_with_playwright(url: str, timeout_sec: float = 12.0) -> str:
    """Optional Playwright Chromium fallback for JS-rendered SPA school/coaching sites."""
    if _sync_playwright is None:
        return ""
    try:
        with _sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page(user_agent=USER_AGENT)
                page.goto(url, wait_until="networkidle", timeout=int(timeout_sec * 1000))
                html = page.content()
                return html[:300000]
            finally:
                browser.close()
    except Exception:
        return ""


def _generate_sales_copy(
    *,
    name: str,
    city: str,
    track: str,
    category: str,
    board: str,
    website_status: str,
    flags: dict[str, int],
    has_mobile_meta: bool,
) -> tuple[str, str, str]:
    """Generate crisp, non-spammy WhatsApp opener, Cold Email subject & body tied to exact gaps."""
    short_city = city or "your city"
    site_issue = ""
    if website_status in ("none", "dead"):
        site_issue = "we noticed you don't currently have an active official website"
    elif website_status == "http_only":
        site_issue = "your website is still running without SSL (Not Secure)"
    elif not has_mobile_meta:
        site_issue = "your website isn't optimized for mobile phones"

    if track == "school":
        missing = []
        if not flags["has_robotics_lab"]:
            missing.append("Robotics/STEM Lab")
        if not flags["has_curriculum_coding"]:
            missing.append("Coding Curriculum")
        if not flags["has_erp_software"]:
            missing.append("Basic School ERP & Parent Alerts")
        gap_phrase = " & ".join(missing[:2]) if missing else "STEM/AI program upgrade"
        wa = (
            f"Namaste {name} ({short_city}) team! While researching {board or 'leading'} schools in {short_city}, "
            f"we saw a strong opportunity to add {gap_phrase}"
            + (f" ({site_issue})" if site_issue and not flags["has_erp_software"] else "")
            + ". Can we share a short 2-page PDF + offer a free 20-min demo for Principal/Management?"
        )
        subj = f"{gap_phrase} proposal for {name}, {short_city}"
        body = (
            f"Dear Principal / Management ({name}, {short_city}),\n\n"
            f"We help schools in North India launch practical, affordable setups for:\n"
            f"- Turnkey Robotics, STEM & AI Lab + hands-on Grade 1-12 Coding Curriculum (with teacher training)\n"
            f"- Simple School ERP (Student Attendance, Fees, Report Cards & Parent WhatsApp Alerts)\n"
            + (f"- Quick fix: {site_issue}\n" if site_issue else "")
            + f"\nBased on our quick check of {name}, adding {gap_phrase} could immediately boost admissions and parent satisfaction.\n"
            f"Reply YES and I will send a 2-page sample layout & pricing sheet, or schedule a quick 20-minute live demo.\n\n"
            f"Warm regards,"
        )
        return wa, subj, body

    if category == "coaching":
        if not flags["has_lms_online"]:
            wa = (
                f"Hello {name} ({short_city}) team! We noticed your coaching operates offline without a visible student portal/app. "
                "We built a super simple tool for QR batch attendance + auto parent SMS/WhatsApp + fee reminders. "
                "Want to see a 2-min live demo video?"
            )
            subj = f"Simple attendance & fee manager for {name}, {short_city}"
            body = (
                f"Hello {name} Team,\n\n"
                f"Offline coaching centers lose hours every week tracking batch attendance, pending fees, and parent follow-ups on registers.\n"
                f"We provide a lightweight Offline Coaching Manager (QR/Biometric attendance, instant parent WhatsApp alerts, fee due reminders & test score cards)"
                + (f" plus a clean mobile-friendly website since {site_issue}" if site_issue else "")
                + ".\n\nReply YES for a 2-minute demo link and simple monthly pricing.\n\nBest regards,"
            )
            return wa, subj, body
        wa = f"Hello {name} ({short_city}) team! Would you be open to a quick look at a lower-cost automated attendance & fee reminder add-on for your offline batches?"
        subj = f"Streamlining offline batch attendance at {name}"
        body = f"Hello {name} Team,\n\nWe help institutes in {short_city} automate offline batch attendance and WhatsApp fee follow-ups at low local pricing. Happy to share a quick 2-minute walkthrough if helpful.\n\nBest regards,"
        return wa, subj, body

    biz_hook = {
        "gym": ("Member & Trainer Attendance + Expiry WhatsApp Reminders + Billing", "member renewals and daily check-ins"),
        "clinic": ("Patient Queue/Tokens, Staff Attendance & WhatsApp Report Sharing", "appointments and staff attendance"),
        "office_factory": ("Staff Shift/Biometric Attendance + Leave + Overtime Salary Sheet", "daily staff attendance and payroll sheets"),
        "salon_retail": ("Staff Attendance & Commission + Simple Billing + Repeat Customer WhatsApp", "staff attendance and repeat walk-ins"),
        "hotel_pg": ("Room/Bed Occupancy, Tenant Check-in & Auto Rent WhatsApp Reminders", "rent follow-ups and room occupancy"),
    }.get(category, ("Simple Staff Attendance & Management Software", "daily attendance and operations"))

    wa = (
        f"Hello {name} ({short_city}) team! We build easy, affordable {biz_hook[0]} for local businesses"
        + (f" ({site_issue})" if site_issue else "")
        + ". Can I share a quick 2-min demo on WhatsApp?"
    )
    subj = f"Easy software for {biz_hook[1]} — {name}"
    body = (
        f"Hello {name} Team,\n\n"
        f"We help businesses in {short_city} save time on {biz_hook[1]} with a simple, affordable system: {biz_hook[0]}"
        + (f", plus fixing that {site_issue}" if site_issue else "")
        + ".\n\nReply YES to get a 2-minute video demo and simple pricing.\n\nBest regards,"
    )
    return wa, subj, body


def _fetch_and_extract_site(
    client: httpx.Client,
    url: str,
    timeout_sec: float,
    max_pages: int = 4,
) -> dict[str, Any]:
    """Respectfully crawl homepage + up to 3 relevant internal pages + Tech Stack & Site Audit."""
    result: dict[str, Any] = {
        "text": "",
        "phones": [],
        "emails": [],
        "whatsapp": 0,
        "pages_scanned": 0,
        "tech_stack": [],
        "has_mobile_meta": True,
        "has_form": False,
        "load_ms": 0,
        "js_rendered_used": False,
        "disclosure_url": "",
        "disclosure_text": "",
        "ssl_cert_error": "",
        "structured_data": {},
        "source_url_used": "",
    }
    if not url:
        return result

    base_host = urlparse(url).netloc.lower()
    visited: set[str] = set()
    to_visit: list[str] = [url]

    while to_visit and len(visited) < max_pages:
        current = to_visit.pop(0)
        if current in visited:
            continue
        visited.add(current)

        try:
            t0 = time.time()
            resp = client.get(
                current,
                headers={"User-Agent": USER_AGENT},
                timeout=timeout_sec,
                follow_redirects=True,
            )
            elapsed_ms = int((time.time() - t0) * 1000)
            if resp.status_code >= 400:
                continue
            ctype = resp.headers.get("content-type", "").lower()
            if "text/html" not in ctype:
                continue
            html = resp.text[:250000]
            soup = BeautifulSoup(html, "html.parser")

            if len(visited) == 1:
                result["load_ms"] = elapsed_ms
                result["source_url_used"] = str(resp.url)
                result["tech_stack"] = _detect_tech_stack(html, dict(resp.headers))
                result["has_mobile_meta"] = bool(soup.find("meta", attrs={"name": re.compile("viewport", re.I)}))
                result["has_form"] = bool(soup.find("form"))
                result["structured_data"] = extract_structured_data(html, str(resp.url))
                for sp in result["structured_data"].get("phones", []):
                    result["phones"].append(sp)
                for se in result["structured_data"].get("emails", []):
                    result["emails"].append(se)

                # Detect JS-only SPA shell & use Playwright fallback if installed!
                plain_preview = soup.get_text(" ", strip=True)
                if len(plain_preview) < 180 and _sync_playwright is not None:
                    pw_html = _render_with_playwright(current, timeout_sec=12.0)
                    if pw_html and len(pw_html) > len(html):
                        html = pw_html
                        soup = BeautifulSoup(html, "html.parser")
                        result["js_rendered_used"] = True
                        result["has_form"] = result["has_form"] or bool(soup.find("form"))

            # Extract links BEFORE decomposing nav/footer
            for a in soup.find_all("a", href=True):
                href = a["href"].strip()
                low_href = href.lower()
                link_label = (a.get_text(" ", strip=True) or "") + " " + href
                if "wa.me/" in low_href or "api.whatsapp.com" in low_href:
                    result["whatsapp"] = 1
                elif low_href.startswith("tel:"):
                    result["phones"].append(href[4:].strip())
                elif low_href.startswith("mailto:"):
                    result["emails"].append(href[7:].split("?")[0].strip())
                elif DISCLOSURE_LINK_RE.search(link_label) and not result["disclosure_url"]:
                    full_disc = urljoin(str(resp.url), href).split("#")[0]
                    result["disclosure_url"] = full_disc
                    if full_disc.lower().endswith(".pdf"):
                        pdf_txt = _fetch_pdf_text(client, full_disc, timeout_sec=min(timeout_sec + 3, 12.0))
                        if pdf_txt:
                            result["disclosure_text"] += " " + pdf_txt
                            result["text"] += " " + pdf_txt
                            result["phones"].extend(PHONE_TEXT_RE.findall(pdf_txt))
                            result["emails"].extend(EMAIL_TEXT_RE.findall(pdf_txt))
                    elif urlparse(full_disc).netloc.lower() == base_host and full_disc not in visited and full_disc not in to_visit:
                        to_visit.insert(0, full_disc)
                elif len(to_visit) < 10 and len(visited) == 1:
                    if RELEVANT_LINK_RE.search(link_label):
                        full = urljoin(str(resp.url), href).split("#")[0]
                        if urlparse(full).netloc.lower() == base_host and full not in visited and full not in to_visit:
                            to_visit.append(full)

            # Use trafilatura clean main-text extraction + raw text fallback
            clean_txt = extract_clean_text(html)
            for tag in soup(["script", "style", "noscript"]):
                tag.decompose()
            text = clean_txt if len(clean_txt) > 100 else soup.get_text(" ", strip=True)
            result["text"] += " " + text[:40000]
            if result["disclosure_url"] and current == result["disclosure_url"]:
                result["disclosure_text"] += " " + text[:30000]
            result["phones"].extend(PHONE_TEXT_RE.findall(text[:30000]))
            result["emails"].extend(EMAIL_TEXT_RE.findall(text[:30000]))
            result["pages_scanned"] += 1
        except Exception as exc:
            err_msg = str(exc)
            if any(k in err_msg.lower() for k in ("certificate", "ssl", "tls", "verify failed")):
                result["ssl_cert_error"] = err_msg[:120]
            continue

    return result


def _build_school_analysis(
    name: str,
    combined_text: str,
    existing_board: str,
    website_status: str,
) -> tuple[dict[str, int], str, str, str]:
    board = existing_board
    if not board:
        for pat, label in BOARD_PATTERNS:
            if pat.search(combined_text) or pat.search(name):
                board = label
                break

    flags = {
        "has_computer_lab": 1 if SCHOOL_SIGNAL_PATTERNS["computer_lab"].search(combined_text) else 0,
        "has_science_lab": 1 if SCHOOL_SIGNAL_PATTERNS["science_lab"].search(combined_text) else 0,
        "has_robotics_lab": 1 if SCHOOL_SIGNAL_PATTERNS["robotics_lab"].search(combined_text) else 0,
        "has_curriculum_coding": 1 if SCHOOL_SIGNAL_PATTERNS["coding_curriculum"].search(combined_text) else 0,
        "has_smart_class": 1 if SCHOOL_SIGNAL_PATTERNS["smart_class"].search(combined_text) else 0,
        "has_erp_software": 1 if SCHOOL_SIGNAL_PATTERNS["erp_software"].search(combined_text) else 0,
        "has_attendance_system": 1 if SCHOOL_SIGNAL_PATTERNS["attendance_system"].search(combined_text) else 0,
        "has_lms_online": 0,
    }

    web_label = (
        "Live HTTPS"
        if website_status == "live"
        else ("Outdated HTTP" if website_status == "http_only" else "No Website")
    )

    if website_status in ("none", "dead"):
        summary = (
            f"Website: {web_label} | Board: {board or 'Unknown'} | "
            f"Labs/ERP: Unverified (no live site found — strong pitch opportunity for Labs + Robotics + Basic ERP)"
        )
        pitch_items = [
            "Turnkey Robotics & STEM Lab + Grade 1-12 Coding Curriculum",
            "Basic School ERP (Attendance, Fees, Report Cards, Parent WhatsApp Alerts)",
            "Modern School Website + Admission Enquiry Form",
        ]
        if any(k in name.lower() for k in ("play", "pre", "kids", "montessori")):
            pitch_items = [
                "Play-School Parent App (Daily Photos, Attendance, Fee Reminders)",
                "Early STEM / Activity Kit & Curriculum",
                "Simple School Website + Admission Funnel",
            ]
        return flags, board, summary, "Pitch: " + " + ".join(pitch_items) + "."

    parts = [
        f"Board: {board or 'Unknown'}",
        f"Website: {web_label}",
        f"Computer Lab: {'YES' if flags['has_computer_lab'] else 'NOT found'}",
        f"Science Lab: {'YES' if flags['has_science_lab'] else 'NOT found'}",
        f"Robotics/STEM Lab: {'YES' if flags['has_robotics_lab'] else 'NOT found'}",
        f"Coding/Robotics Curriculum: {'YES' if flags['has_curriculum_coding'] else 'NOT found'}",
        f"School ERP/Portal: {'YES' if flags['has_erp_software'] else 'NOT found'}",
        f"Smart Class: {'YES' if flags['has_smart_class'] else 'NOT found'}",
    ]
    summary = " | ".join(parts)

    pitch_items = []
    if not flags["has_robotics_lab"]:
        pitch_items.append("Turnkey Robotics / STEM / AI Lab setup")
    if not flags["has_curriculum_coding"]:
        pitch_items.append("Structured Robotics & Coding Curriculum (with teacher training)")
    if not flags["has_computer_lab"] or not flags["has_science_lab"]:
        missing_labs = []
        if not flags["has_computer_lab"]:
            missing_labs.append("Computer")
        if not flags["has_science_lab"]:
            missing_labs.append("Composite/Science")
        pitch_items.append(f"{' & '.join(missing_labs)} Lab upgrade")
    if not flags["has_erp_software"]:
        pitch_items.append("Basic School ERP (Attendance, Fee Management, Parent Portal & WhatsApp Alerts)")
    elif not flags["has_attendance_system"]:
        pitch_items.append("RFID/Biometric Student & Staff Attendance add-on")
    if website_status == "http_only":
        pitch_items.append("SSL Website Modernization")

    if not pitch_items:
        pitch = "Already shows labs & ERP online — pitch annual Robotics Competition/Curriculum upgrade, AMC, or custom AI module."
    else:
        pitch = "Pitch: " + " + ".join(pitch_items) + ". Offer a free 30-min live Principal/Management demo."

    return flags, board, summary, pitch


def _build_business_analysis(
    category: str,
    combined_text: str,
    website_status: str,
) -> tuple[dict[str, int], str, str]:
    web_label = (
        "Live HTTPS"
        if website_status == "live"
        else ("Outdated HTTP" if website_status == "http_only" else "No Website")
    )
    flags = {
        "has_computer_lab": 0,
        "has_science_lab": 0,
        "has_robotics_lab": 0,
        "has_curriculum_coding": 0,
        "has_smart_class": 0,
        "has_erp_software": 0,
        "has_attendance_system": 0,
        "has_lms_online": 0,
    }

    if category == "coaching":
        has_online = bool(COACHING_ONLINE_PATTERNS.search(combined_text))
        flags["has_lms_online"] = 1 if has_online else 0
        flags["has_erp_software"] = 1 if has_online else 0
        if has_online:
            summary = f"Website: {web_label} | Online/LMS/App: Mentioned (hybrid or online coaching)"
            pitch = "Already uses online/app tools — pitch lightweight offline batch attendance, automated WhatsApp fee reminders, or custom branded website."
        else:
            summary = f"Website: {web_label} | PURE OFFLINE (No LMS/App/Portal found — HIGH PRIORITY)"
            pitch = (
                "Pitch Offline Coaching Manager: Batch & Student Attendance (QR/Biometric + Parent SMS/WhatsApp), "
                "Fee Due Tracking, Test Scores Sheet"
                + (" + Clean Mobile-Friendly Website." if website_status in ("none", "dead", "http_only") else ".")
            )
        return flags, summary, pitch

    pat = BUSINESS_SOFTWARE_PATTERNS.get(category)
    has_sw = bool(pat.search(combined_text)) if pat else False
    flags["has_erp_software"] = 1 if has_sw else 0
    flags["has_attendance_system"] = 1 if re.search(r"\b(biometric|attendance|rfid|hrms|payroll)\b", combined_text, re.I) else 0

    pitch_map = {
        "gym": (
            "Pitch Gym Manager Software: Member & Trainer Attendance (QR/Biometric), Membership Expiry & "
            "WhatsApp Renewal Reminders, Fee/Plan Billing"
        ),
        "clinic": (
            "Pitch Clinic Manager: Patient Queue/Token & Appointments, Staff Attendance, Simple Billing & "
            "Prescription/Report WhatsApp Sharing"
        ),
        "office_factory": (
            "Pitch Staff Attendance & Workforce Tool: Shift/Geo/Biometric Attendance, Leave Tracking, "
            "Salary/Overtime Sheet Export & Visitor Register"
        ),
        "salon_retail": (
            "Pitch Small Shop/Salon Manager: Staff Attendance & Commission, Simple POS Billing, "
            "Customer Repeat WhatsApp Offers & Appointment/Stock Sheet"
        ),
        "hotel_pg": (
            "Pitch Hotel/PG Manager: Room/Bed Occupancy, Guest/Tenant ID Check-in, Monthly Rent & Bill "
            "WhatsApp Reminders + Staff Attendance"
        ),
    }

    if has_sw:
        summary = f"Website: {web_label} | Software/Booking: Some tool mentioned"
        pitch = "Pitch lightweight attendance/WhatsApp automation upgrade or lower-cost local alternative to existing tool."
    else:
        summary = f"Website: {web_label} | Management/Attendance Software: NOT found"
        pitch = pitch_map.get(category, "Pitch simple Attendance & Operations Software")
        if website_status in ("none", "dead", "http_only"):
            pitch += " + Simple Business Website."
        else:
            pitch += "."

    return flags, summary, pitch


def run_verifier(run_id: int | None = None, lead_ids: list[int] | None = None, force: bool = False) -> dict[str, Any]:
    """Run Agent 3: crawl live websites, backfill missing contacts, detect gaps & generate tailored pitches."""
    settings = get_settings()
    do_crawl = settings.get("crawl_websites", "true").lower() == "true"
    use_scrapy = settings.get("use_scrapy_crawler", "true").lower() == "true"
    use_whois = settings.get("use_whois_lookup", "true").lower() == "true"
    check_dns = settings.get("check_dns_mx", "true").lower() == "true"
    check_smtp = settings.get("check_smtp_probe", "true").lower() == "true"
    timeout_sec = float(settings.get("crawl_timeout_sec") or 8.0)

    conn = get_conn()
    stats = {
        "verified": 0,
        "sites_crawled": 0,
        "phones_backfilled": 0,
        "emails_backfilled": 0,
        "schools_missing_robotics": 0,
        "schools_missing_erp": 0,
        "offline_coaching": 0,
    }

    try:
        if lead_ids:
            placeholders = ",".join("?" for _ in lead_ids)
            rows = conn.execute(
                f"SELECT * FROM leads WHERE id IN ({placeholders}) AND validation_status != 'TRASH'",
                lead_ids,
            ).fetchall()
        elif force:
            rows = conn.execute(
                "SELECT * FROM leads WHERE validation_status != 'TRASH' ORDER BY id ASC"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM leads WHERE agent2_done = 1 AND agent3_done = 0 AND validation_status != 'TRASH' ORDER BY id ASC"
            ).fetchall()

        if not rows:
            log_agent(run_id, "verifier", "No non-trash leads waiting for Agent 3.")
            return stats

        log_agent(
            run_id,
            "verifier",
            f"Starting Agent 3 (Verifier & Gap Analyzer): analyzing {len(rows)} lead(s) (Web Crawl={'ON' if do_crawl else 'OFF'})...",
        )

        def _process_one(row_dict: dict[str, Any]) -> dict[str, Any]:
            website = row_dict["website"] or ""
            web_status = row_dict["website_status"] or "none"
            mobile = row_dict["mobile"] or ""
            mob_valid = int(row_dict["mobile_valid"] or 0)
            mob_reason = row_dict["mobile_reason"] or "missing"
            email = row_dict["email"] or ""
            email_valid = int(row_dict["email_valid"] or 0)
            email_reason = row_dict["email_reason"] or "missing"
            whatsapp = int(row_dict["has_whatsapp_link"] or 0)

            site_text = ""
            tech_stack_str = ""
            site_audit_str = "No live website"
            has_mobile_meta = True
            crawled_hit = False
            phone_rescued = False
            email_rescued = False
            disc_url = row_dict.get("disclosure_url") or ""
            disc_summary = row_dict.get("disclosure_summary") or ""
            dm_name = row_dict.get("decision_maker_name") or ""
            dm_role = row_dict.get("decision_maker_role") or ""
            ssl_cert_error = row_dict.get("ssl_cert_error") or ""
            structured_data: dict[str, Any] = {}
            evidence_url = ""
            dom_age_days = row_dict.get("domain_age_days")
            dom_created_at = row_dict.get("domain_created_at") or ""

            if do_crawl and website and web_status in ("live", "http_only"):
                # Pre-fetched via Scrapy batch spider (robots.txt + AutoThrottle + per-domain=1) if available!
                sc_data = scrapy_results.get(str(row_dict["id"]))
                if sc_data and sc_data.get("pages"):
                    crawled_hit = True
                    pages = sc_data["pages"]
                    evidence_url = pages[0].get("url") or website
                    site_text = " ".join(p.get("text") or "" for p in pages)
                    structured_data = sc_data.get("structured") or {}
                    disc_pages = [p for p in pages if p.get("is_disclosure")]
                    if disc_pages:
                        disc_url = disc_pages[0].get("url") or disc_url
                        parsed_disc = _parse_disclosure_summary(" ".join(p.get("text") or "" for p in disc_pages))
                        if parsed_disc:
                            disc_summary = parsed_disc
                    if sc_data.get("ssl_error") and not ssl_cert_error:
                        ssl_cert_error = sc_data["ssl_error"]
                    raw_head = sc_data.get("raw_head_html") or ""
                    tech_stack_str = ", ".join(_detect_tech_stack(raw_head, {})) or "Custom HTML"
                    has_mobile_meta = "viewport" in raw_head.lower()
                    site_audit_str = " | ".join(
                        b for b in [
                            "HTTPS OK" if web_status == "live" and not ssl_cert_error else f"SSL Issue ({ssl_cert_error or 'HTTP'})",
                            "Mobile OK" if has_mobile_meta else "NOT Mobile-Friendly",
                            "Scrapy+robots.txt",
                        ] if b
                    )
                    extracted_phones = list(structured_data.get("phones") or []) + PHONE_TEXT_RE.findall(site_text[:30000])
                    extracted_emails = list(structured_data.get("emails") or []) + EMAIL_TEXT_RE.findall(site_text[:30000])
                    crawled = {"phones": extracted_phones, "emails": extracted_emails, "whatsapp": 1 if "wa.me/" in raw_head.lower() else 0, "disclosure_text": " ".join(p.get("text") or "" for p in disc_pages)}
                else:
                    # Fallback direct crawl WITH STRICT SSL (verify=True)
                    with httpx.Client(follow_redirects=True, verify=True) as local_client:
                        crawled = _fetch_and_extract_site(local_client, website, timeout_sec=timeout_sec)
                    site_text = crawled["text"]
                    has_mobile_meta = crawled["has_mobile_meta"]
                    structured_data = crawled.get("structured_data") or {}
                    evidence_url = crawled.get("source_url_used") or website
                    if crawled.get("ssl_cert_error") and not ssl_cert_error:
                        ssl_cert_error = crawled["ssl_cert_error"]
                    if crawled["disclosure_url"]:
                        disc_url = crawled["disclosure_url"]
                        parsed_disc = _parse_disclosure_summary(crawled["disclosure_text"] or site_text)
                        if parsed_disc:
                            disc_summary = parsed_disc
                    if crawled["pages_scanned"] > 0:
                        crawled_hit = True
                        tech_stack_str = ", ".join(crawled["tech_stack"]) if crawled["tech_stack"] else "Custom HTML"
                        audit_bits = [
                            "HTTPS OK" if web_status == "live" and not ssl_cert_error else f"SSL Issue ({ssl_cert_error or 'HTTP'})",
                            "Mobile OK" if crawled["has_mobile_meta"] else "NOT Mobile-Friendly",
                            f"{crawled['load_ms']}ms" if crawled["load_ms"] else "",
                            "Form OK" if crawled["has_form"] else "No Form",
                            "WA Button" if crawled["whatsapp"] else "No WA Button",
                            "JS-Rendered" if crawled["js_rendered_used"] else "",
                        ]
                        site_audit_str = " | ".join(b for b in audit_bits if b)

                if use_whois and dom_age_days is None:
                    dom_age_days, dom_created_at = _whois_domain_age(website)

                if not dm_name:
                    dm_name, dm_role = _extract_decision_maker(crawled.get("disclosure_text", "") + " " + site_text)
                if not dm_name and structured_data.get("names"):
                    dm_name = structured_data["names"][0]
                    dm_role = "Schema Contact"
                if crawled.get("whatsapp"):
                    whatsapp = 1

                if not mob_valid and crawled["phones"]:
                    cand_mob, _cand_alt, cand_ok, cand_reason = validate_indian_phone(
                        ", ".join(crawled["phones"][:10])
                    )
                    if cand_ok:
                        mobile = cand_mob
                        mob_valid = 1
                        mob_reason = "crawled_from_site"
                        phone_rescued = True
                    elif not mobile and cand_mob:
                        mobile = cand_mob
                        mob_reason = cand_reason

                if not email_valid and crawled["emails"]:
                    cand_email, cand_e_ok, cand_e_reason = validate_email(
                        ", ".join(crawled["emails"][:10]), check_dns=check_dns
                    )
                    if cand_e_ok:
                        email = cand_email
                        email_valid = 1
                        email_reason = f"crawled_{cand_e_reason}"
                        email_rescued = True

            clean_details = re.sub(
                r"Schools\s*\(Labs,\s*Robotics\s*&\s*ERP\)|Offline\s*Coaching\s*&\s*Tuition|"
                r"Gyms,\s*Fitness\s*&\s*Yoga|Clinics,\s*Diagnostics\s*&\s*Hospitals|"
                r"Small\s*Offices,\s*Factories\s*&\s*Warehouses|Salons,\s*Spas\s*&\s*Retail\s*Shops|"
                r"Hotels,\s*PGs\s*&\s*Hostels",
                "",
                row_dict["details"] or "",
                flags=re.I,
            )
            combined_text = " ".join([row_dict["name"] or "", clean_details, site_text])

            if row_dict["track"] == "school":
                flags, board, summary, pitch = _build_school_analysis(
                    row_dict["name"] or "",
                    combined_text,
                    row_dict["board_type"] or "",
                    web_status,
                )
            else:
                board = row_dict["board_type"] or ""
                flags, summary, pitch = _build_business_analysis(
                    row_dict["category"] or "office_factory",
                    combined_text,
                    web_status,
                )

            wa_opener, email_subj, email_body = _generate_sales_copy(
                name=row_dict["name"] or "",
                city=row_dict["city"] or "",
                track=row_dict["track"] or "business",
                category=row_dict["category"] or "office_factory",
                board=board,
                website_status=web_status,
                flags=flags,
                has_mobile_meta=has_mobile_meta,
            )

            # V4 strict rule: VALID only if phone passes type check (email-only stays PARTIAL)
            v_status = row_dict["validation_status"]
            if mob_valid:
                v_status = "VALID"
            elif v_status == "VALID":
                v_status = "PARTIAL"

            # Honest tri-state signals: YES / NO only when a real page URL was crawled! Else UNKNOWN.
            def _tri(flag_val: int) -> str:
                if not crawled_hit or not evidence_url:
                    return "UNKNOWN"
                return "YES" if flag_val else "NO"

            tri_signals = {
                "computer_lab": _tri(flags["has_computer_lab"]),
                "science_lab": _tri(flags["has_science_lab"]),
                "robotics_lab": _tri(flags["has_robotics_lab"]),
                "coding_curriculum": _tri(flags["has_curriculum_coding"]),
                "smart_class": _tri(flags["has_smart_class"]),
                "erp_software": _tri(flags["has_erp_software"]),
                "lms_online": _tri(flags["has_lms_online"]),
                "attendance_system": _tri(flags["has_attendance_system"]),
            }

            phone_type = "MOBILE" if mob_valid else ("LANDLINE" if mob_reason == "landline_only" else ("INVALID" if mobile else "MISSING"))
            phone_score = 1.0 if mob_valid else (0.5 if mob_reason == "landline_only" else 0.0)
            email_score = float(row_dict.get("email_score") or (0.8 if email_valid else 0.0))
            smtp_status = row_dict.get("smtp_status") or ("MX_OK" if email_valid else "MISSING")
            carrier_name = get_phone_carrier(mobile) if mob_valid and not (row_dict.get("phone_carrier") or "") else (row_dict.get("phone_carrier") or "")

            return {
                "id": row_dict["id"],
                "track": row_dict["track"],
                "category": row_dict["category"],
                "crawled_hit": crawled_hit,
                "evidence_url": evidence_url,
                "phone_rescued": phone_rescued,
                "email_rescued": email_rescued,
                "mobile": mobile,
                "mob_valid": mob_valid,
                "mob_reason": mob_reason,
                "phone_type": phone_type,
                "phone_carrier": carrier_name,
                "phone_score": phone_score,
                "email": email,
                "email_valid": email_valid,
                "email_reason": email_reason,
                "email_score": email_score,
                "smtp_status": smtp_status,
                "whatsapp": whatsapp,
                "board": board,
                "flags": flags,
                "tri_signals": tri_signals,
                "summary": summary,
                "pitch": pitch,
                "tech_stack": tech_stack_str,
                "site_audit": site_audit_str,
                "ssl_cert_error": ssl_cert_error,
                "dom_age_days": dom_age_days,
                "dom_created_at": dom_created_at,
                "structured_data": structured_data,
                "wa_opener": wa_opener,
                "email_subject": email_subj,
                "email_draft": email_body,
                "dm_name": dm_name,
                "dm_role": dm_role,
                "disc_url": disc_url,
                "disc_summary": disc_summary,
                "v_status": v_status,
            }

        row_dicts = [dict(r) for r in rows]
        scrapy_results: dict[str, dict[str, Any]] = {}
        if do_crawl and use_scrapy:
            sc_targets = [
                {"id": rd["id"], "url": rd["website"]}
                for rd in row_dicts
                if (rd.get("website") or "") and rd.get("website_status") in ("live", "http_only")
            ]
            if sc_targets:
                log_agent(run_id, "verifier", f"Running polite Scrapy spider (robots.txt=ON, AutoThrottle=ON, per-domain=1) on {len(sc_targets)} site(s)...")
                scrapy_results = crawl_batch_with_scrapy(sc_targets, timeout_sec=min(120, max(45, len(sc_targets) * 4)))

        with ThreadPoolExecutor(max_workers=4) as ex:
            futures = [ex.submit(_process_one, rd) for rd in row_dicts]
            for fut in as_completed(futures):
                res = fut.result()
                if res["crawled_hit"]:
                    stats["sites_crawled"] += 1
                if res["phone_rescued"]:
                    stats["phones_backfilled"] += 1
                if res["email_rescued"]:
                    stats["emails_backfilled"] += 1
                if res["track"] == "school":
                    if res["tri_signals"]["robotics_lab"] == "NO":
                        stats["schools_missing_robotics"] += 1
                    if res["tri_signals"]["erp_software"] == "NO":
                        stats["schools_missing_erp"] += 1
                elif res["category"] == "coaching" and res["tri_signals"]["lms_online"] == "NO":
                    stats["offline_coaching"] += 1

                import json as _json
                conn.execute(
                    """
                    UPDATE leads SET
                        mobile=?, mobile_valid=?, mobile_reason=?, phone_type=?, phone_carrier=?, phone_score=?,
                        email=?, email_valid=?, email_reason=?, email_score=?, smtp_status=?,
                        has_whatsapp_link=?, board_type=?,
                        has_computer_lab=?, has_science_lab=?, has_robotics_lab=?,
                        has_curriculum_coding=?, has_smart_class=?, has_erp_software=?,
                        has_lms_online=?, has_attendance_system=?,
                        sig_computer_lab=?, sig_science_lab=?, sig_robotics_lab=?,
                        sig_coding_curriculum=?, sig_smart_class=?, sig_erp_software=?,
                        sig_lms_online=?, sig_attendance_system=?,
                        lab_software_summary=?, pitch_summary=?,
                        tech_stack=?, site_audit_summary=?, ssl_cert_error=?,
                        domain_age_days=?, domain_created_at=?, structured_data_json=?,
                        whatsapp_opener=?, email_subject=?, email_draft=?,
                        decision_maker_name=?, decision_maker_role=?,
                        disclosure_url=?, disclosure_summary=?,
                        validation_status=?, agent3_done=1, updated_at=?
                    WHERE id=?
                    """,
                    (
                        res["mobile"],
                        res["mob_valid"],
                        res["mob_reason"],
                        res["phone_type"],
                        res["phone_carrier"],
                        res["phone_score"],
                        res["email"],
                        res["email_valid"],
                        res["email_reason"],
                        res["email_score"],
                        res["smtp_status"],
                        res["whatsapp"],
                        res["board"],
                        res["flags"]["has_computer_lab"],
                        res["flags"]["has_science_lab"],
                        res["flags"]["has_robotics_lab"],
                        res["flags"]["has_curriculum_coding"],
                        res["flags"]["has_smart_class"],
                        res["flags"]["has_erp_software"],
                        res["flags"]["has_lms_online"],
                        res["flags"]["has_attendance_system"],
                        res["tri_signals"]["computer_lab"],
                        res["tri_signals"]["science_lab"],
                        res["tri_signals"]["robotics_lab"],
                        res["tri_signals"]["coding_curriculum"],
                        res["tri_signals"]["smart_class"],
                        res["tri_signals"]["erp_software"],
                        res["tri_signals"]["lms_online"],
                        res["tri_signals"]["attendance_system"],
                        res["summary"],
                        res["pitch"],
                        res["tech_stack"],
                        res["site_audit"],
                        res["ssl_cert_error"],
                        res["dom_age_days"],
                        res["dom_created_at"],
                        _json.dumps(res["structured_data"], ensure_ascii=False)[:3000],
                        res["wa_opener"],
                        res["email_subject"],
                        res["email_draft"],
                        res["dm_name"],
                        res["dm_role"],
                        res["disc_url"],
                        res["disc_summary"],
                        res["v_status"],
                        utc_now(),
                        res["id"],
                    ),
                )
                # Write signal_evidence rows (enforces confirmed-NO URL invariant!)
                for sname, sval in res["tri_signals"].items():
                    if sval in ("YES", "NO") and res["evidence_url"]:
                        record_signal_evidence(conn, res["id"], sname, sval, res["evidence_url"], res["summary"][:200])
                # Write per-field provenance
                if res["phone_rescued"]:
                    record_provenance(conn, res["id"], "mobile", res["mobile"], "crawl", 0.85, res["evidence_url"])
                if res["email_rescued"]:
                    record_provenance(conn, res["id"], "email", res["email"], "crawl", 0.85, res["evidence_url"])
                if res["dm_name"]:
                    record_provenance(conn, res["id"], "decision_maker", res["dm_name"], "pdf_or_crawl", 0.78, res["disc_url"] or res["evidence_url"])
                if res["dom_age_days"] is not None:
                    record_provenance(conn, res["id"], "domain_age_days", str(res["dom_age_days"]), "whois", 0.9, res["evidence_url"])
                stats["verified"] += 1
                if stats["verified"] % 15 == 0:
                    conn.commit()
        conn.commit()
    finally:
        conn.close()

    log_agent(
        run_id,
        "verifier",
        f"Agent 3 complete: {stats['verified']} analyzed, {stats['sites_crawled']} sites crawled, "
        f"+{stats['phones_backfilled']} phones & +{stats['emails_backfilled']} emails rescued from sites | "
        f"Schools w/o Robotics: {stats['schools_missing_robotics']}, w/o ERP: {stats['schools_missing_erp']}, "
        f"Pure Offline Coaching: {stats['offline_coaching']}.",
    )
    return stats
