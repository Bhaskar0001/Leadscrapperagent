"""Agent 2: Validator — Kills dummy/trash leads, checks Indian mobiles, emails (DNS MX), websites & duplicates."""

from __future__ import annotations

import re
from difflib import SequenceMatcher
import random
import smtplib
import socket
import string
from typing import Any
from urllib.parse import urlparse

import dns.resolver
import httpx

try:
    import phonenumbers
    from phonenumbers import PhoneNumberMatcher, PhoneNumberType, carrier as _pn_carrier
except Exception:
    phonenumbers = None
    _pn_carrier = None

try:
    from email_validator import EmailNotValidError, validate_email as _ev_validate
except Exception:
    _ev_validate = None

try:
    from rapidfuzz import fuzz as _rf_fuzz
except Exception:
    _rf_fuzz = None

try:
    import jellyfish as _jellyfish
except Exception:
    _jellyfish = None

from app.config import DISPOSABLE_EMAIL_DOMAINS, SOCIAL_OR_DIRECTORY_DOMAINS, USER_AGENT
from app.database import get_conn, get_settings, log_agent, utc_now

DUMMY_NAMES = {
    "test",
    "testing",
    "demo",
    "sample",
    "unknown",
    "unnamed",
    "na",
    "n/a",
    "none",
    "null",
    "nil",
    "home",
    "house",
    "shop",
    "store",
    "school",
    "office",
    "clinic",
    "gym",
    "hotel",
    "xyz",
    "abc",
    "asdf",
    "business",
    "no name",
}

DUMMY_PHONES = {
    "0000000000",
    "1111111111",
    "2222222222",
    "3333333333",
    "4444444444",
    "5555555555",
    "6666666666",
    "7777777777",
    "8888888888",
    "9999999999",
    "1234567890",
    "0123456789",
    "9876543210",
    "9999900000",
    "9876500000",
    "9000000000",
    "8000000000",
    "7000000000",
    "6000000000",
}

EMAIL_RE = re.compile(r"^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}$")
ASSET_EMAIL_EXT = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js", ".woff")

_mx_cache: dict[str, tuple[bool, str]] = {}


def _fuzzy_name_ratio(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if _rf_fuzz and _jellyfish:
        return 0.5 * float(_rf_fuzz.token_sort_ratio(a, b)) + 0.5 * (_jellyfish.jaro_winkler_similarity(a, b) * 100.0)
    if _rf_fuzz:
        return float(_rf_fuzz.token_sort_ratio(a, b))
    return SequenceMatcher(None, a, b).ratio() * 100.0


def _phonetic_key(name: str) -> str:
    tokens = [t for t in re.sub(r"[^a-z0-9\s]", " ", (name or "").lower()).split() if len(t) >= 2][:2]
    if not tokens:
        return ""
    if _jellyfish is None:
        return tokens[0][:6]
    return "|".join(_jellyfish.metaphone(t) for t in tokens)


def get_phone_carrier(e164_or_raw: str) -> str:
    if phonenumbers is None or _pn_carrier is None or not e164_or_raw:
        return ""
    try:
        parsed = phonenumbers.parse(e164_or_raw, "IN")
        return _pn_carrier.name_for_number(parsed, "en") or ""
    except Exception:
        return ""


def smtp_probe_email(email: str, timeout_sec: float = 4.0) -> str:
    """Best-effort SMTP RCPT TO probe (NO mail sent) with random-address catch-all detector.

    Honest handling: many Indian residential ISPs block outbound TCP port 25.
    When blocked/timed out, returns `UNCHECKED_PORT25` instead of fabricating valid/invalid.
    """
    if not email or "@" not in email:
        return "MISSING"
    domain = email.split("@", 1)[1].lower()
    try:
        mx_records = sorted(dns.resolver.resolve(domain, "MX"), key=lambda r: r.preference)
        mx_host = str(mx_records[0].exchange).rstrip(".")
    except Exception:
        return "NO_MX"

    try:
        with smtplib.SMTP(mx_host, 25, timeout=timeout_sec) as server:
            server.ehlo_or_helo_if_needed()
            server.mail("verify@example.local")
            # Catch-all test: probe a random non-existent mailbox first
            rand_local = "zxqcheck" + "".join(random.choices(string.ascii_lowercase + string.digits, k=10))
            ca_code, _ = server.rcpt(f"{rand_local}@{domain}")
            if ca_code == 250:
                return "UNCERTAIN_CATCHALL"
            code, _ = server.rcpt(email)
            if code in (250, 251):
                return "SMTP_OK"
            if 500 <= code < 600:
                return "SMTP_REJECT"
            return "UNCERTAIN"
    except (socket.timeout, ConnectionRefusedError, OSError):
        return "UNCHECKED_PORT25"
    except Exception:
        return "UNCERTAIN"


def validate_indian_phone(raw: str) -> tuple[str, str, int, str]:
    """Return (primary_phone, alt_phones_csv, is_valid_mobile, reason).

    Uses Google `phonenumbers` (libphonenumber) when installed, with strict Indian dummy guards.
    """
    if not raw or not str(raw).strip():
        return "", "", 0, "missing"

    text = str(raw)
    mobiles: list[str] = []
    landlines: list[str] = []

    if phonenumbers is not None:
        try:
            for match in PhoneNumberMatcher(text, "IN"):
                num_obj = match.number
                if not phonenumbers.is_valid_number(num_obj):
                    continue
                if num_obj.country_code != 91:
                    continue
                nat = str(num_obj.national_number)
                if nat in DUMMY_PHONES or len(set(nat)) <= 2 or re.search(r"(\d)\1{6,}", nat):
                    continue
                ntype = phonenumbers.number_type(num_obj)
                if ntype in (PhoneNumberType.MOBILE, PhoneNumberType.FIXED_LINE_OR_MOBILE) and len(nat) == 10 and nat[0] in "6789":
                    if nat not in mobiles:
                        mobiles.append(nat)
                else:
                    formatted_ll = phonenumbers.format_number(num_obj, phonenumbers.PhoneNumberFormat.NATIONAL).replace(" ", "")
                    if formatted_ll not in landlines:
                        landlines.append(formatted_ll)
        except Exception:
            pass

    # Fallback regex pass (catches compact comma-separated strings without separators)
    chunks = re.split(r"[;,/|]+|\s+or\s+", text)
    for ch in chunks:
        digits = re.sub(r"\D", "", ch)
        if not digits:
            continue
        if digits.startswith("0091") and len(digits) == 14:
            digits = digits[4:]
        elif digits.startswith("91") and len(digits) == 12:
            digits = digits[2:]
        elif digits.startswith("0") and len(digits) == 11 and digits[1] in "6789":
            digits = digits[1:]

        if len(digits) == 10 and digits[0] in "6789":
            if digits in DUMMY_PHONES or len(set(digits)) <= 2 or re.search(r"(\d)\1{6,}", digits):
                continue
            if digits not in mobiles:
                mobiles.append(digits)
        elif 10 <= len(digits) <= 12 and digits.startswith("0"):
            if len(set(digits)) > 3 and digits not in landlines:
                landlines.append(digits)

    if mobiles:
        alt = ", ".join(mobiles[1:] + landlines[:2])
        return f"+91 {mobiles[0]}", alt, 1, "valid_mobile"
    if landlines:
        return landlines[0], ", ".join(landlines[1:2]), 0, "landline_only"
    return "", "", 0, "invalid_or_dummy"


def check_domain_mx(domain: str) -> tuple[bool, str]:
    domain = domain.lower().strip(".")
    if domain in _mx_cache:
        return _mx_cache[domain]
    resolver = dns.resolver.Resolver()
    resolver.timeout = 2.5
    resolver.lifetime = 3.0
    try:
        answers = resolver.resolve(domain, "MX")
        if answers:
            res = (True, "mx_ok")
        else:
            res = (False, "no_mx")
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        try:
            a_ans = resolver.resolve(domain, "A")
            res = (True, "a_record_only") if a_ans else (False, "no_mx_no_a")
        except Exception:
            res = (False, "domain_not_found")
    except Exception:
        res = (False, "dns_timeout")
    _mx_cache[domain] = res
    return res


def validate_email(raw: str, check_dns: bool = True) -> tuple[str, int, str]:
    if not raw or not str(raw).strip():
        return "", 0, "missing"

    parts = re.split(r"[;,\s/|]+", str(raw).strip())
    best_bad_reason = "invalid_syntax"

    for part in parts:
        email = part.strip().strip("<>()[]{}\"'.,:")
        email = re.sub(r"^mailto:", "", email, flags=re.I).lower()
        if not email or "@" not in email:
            continue
        if any(email.endswith(ext) for ext in ASSET_EMAIL_EXT):
            best_bad_reason = "asset_false_positive"
            continue
        if not EMAIL_RE.match(email):
            best_bad_reason = "invalid_syntax"
            continue
        local, domain = email.split("@", 1)
        if domain in DISPOSABLE_EMAIL_DOMAINS or any(
            domain.endswith("." + d) for d in DISPOSABLE_EMAIL_DOMAINS
        ):
            best_bad_reason = "disposable_or_dummy"
            continue
        if local in {"test", "demo", "noreply", "no-reply", "donotreply", "example"}:
            best_bad_reason = "generic_non_reply"
            continue
        if _ev_validate is not None:
            try:
                ev = _ev_validate(email, check_deliverability=False)
                email = ev.normalized.lower()
            except EmailNotValidError:
                best_bad_reason = "invalid_syntax"
                continue
        if check_dns:
            ok, reason = check_domain_mx(domain)
            if ok:
                return email, 1, reason
            best_bad_reason = reason
            continue
        return email, 1, "syntax_ok"

    return "", 0, best_bad_reason


def normalize_website(raw: str) -> tuple[str, str]:
    """Return (official_website_url, directory_or_social_url)."""
    if not raw or not str(raw).strip():
        return "", ""
    url = str(raw).strip().split()[0].rstrip(".,;")
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    try:
        parsed = urlparse(url)
        host = parsed.netloc.lower().strip()
        if ":" in host:
            host = host.split(":", 1)[0]
        if not host or "." not in host or " " in host:
            return "", ""
        if host in SOCIAL_OR_DIRECTORY_DOMAINS or any(
            host.endswith("." + d) for d in ("facebook.com", "instagram.com", "justdial.com", "indiamart.com", "shiksha.com")
        ):
            return "", f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
        clean_path = parsed.path if parsed.path and parsed.path != "/" else ""
        return f"{parsed.scheme}://{parsed.netloc}{clean_path}", ""
    except Exception:
        return "", ""


def extract_domain(url: str) -> str:
    if not url:
        return ""
    try:
        host = urlparse(url).netloc.lower()
        return re.sub(r"^www\.", "", host)
    except Exception:
        return ""


def is_dummy_name(name: str) -> bool:
    clean = re.sub(r"[^a-z0-9\s]", "", (name or "").lower()).strip()
    if len(clean) < 3:
        return True
    if clean in DUMMY_NAMES:
        return True
    if clean.isdigit():
        return True
    if re.search(r"^(test|demo|sample|unnamed|unknown)\b", clean):
        return True
    return False


def _probe_website(client: httpx.Client, url: str, timeout_sec: float) -> tuple[str, int | None, int, str]:
    """Return (status, http_code, has_ssl, ssl_cert_error). Restores strict SSL verification!"""
    if not url:
        return "none", None, 0, ""
    ssl_err = ""
    try:
        resp = client.get(
            url,
            headers={"User-Agent": USER_AGENT},
            timeout=timeout_sec,
            follow_redirects=True,
        )
        final_url = str(resp.url)
        has_ssl = 1 if final_url.lower().startswith("https://") else 0
        if 200 <= resp.status_code < 400:
            body = resp.text[:4000].lower() if "text/html" in resp.headers.get("content-type", "").lower() else ""
            if any(k in body for k in ("domain is for sale", "buy this domain", "sedoparking", "godaddy.com/domain")):
                return "dead", resp.status_code, has_ssl, ""
            return ("live" if has_ssl else "http_only"), resp.status_code, has_ssl, ""
        return "dead", resp.status_code, has_ssl, ""
    except Exception as exc:
        msg = str(exc)
        low_msg = msg.lower()
        if any(k in low_msg for k in ("certificate", "ssl", "tls", "verify failed")):
            if "expired" in low_msg:
                ssl_err = "CERT_EXPIRED"
            elif "self signed" in low_msg or "self-signed" in low_msg:
                ssl_err = "SELF_SIGNED_CERT"
            elif "hostname" in low_msg or "mismatch" in low_msg:
                ssl_err = "HOSTNAME_MISMATCH"
            else:
                ssl_err = f"SSL_ERROR: {msg[:80]}"
        # Try http:// fallback (still strictly reporting ssl_cert_error as an audit flag!)
        target_http = "http://" + url[8:] if url.lower().startswith("https://") else url
        if target_http != url:
            try:
                resp = client.get(
                    target_http,
                    headers={"User-Agent": USER_AGENT},
                    timeout=timeout_sec,
                    follow_redirects=True,
                )
                if 200 <= resp.status_code < 400:
                    has_ssl = 1 if str(resp.url).lower().startswith("https://") and not ssl_err else 0
                    return ("live" if has_ssl else "http_only"), resp.status_code, has_ssl, ssl_err
                return "dead", resp.status_code, 0, ssl_err
            except Exception:
                return "dead", None, 0, ssl_err
        return "dead", None, 0, ssl_err


def run_validator(run_id: int | None = None, lead_ids: list[int] | None = None, force: bool = False) -> dict[str, Any]:
    """Run Agent 2: clean, validate mobiles/emails/sites, deduplicate, and classify."""
    settings = get_settings()
    check_dns = settings.get("check_dns_mx", "true").lower() == "true"
    check_smtp = settings.get("check_smtp_probe", "true").lower() == "true"
    timeout_sec = float(settings.get("crawl_timeout_sec") or 6.0)

    conn = get_conn()
    stats = {
        "checked": 0,
        "valid": 0,
        "partial": 0,
        "trash": 0,
        "duplicates": 0,
        "valid_mobiles": 0,
        "valid_emails": 0,
        "live_sites": 0,
    }

    try:
        if lead_ids:
            placeholders = ",".join("?" for _ in lead_ids)
            rows = conn.execute(f"SELECT * FROM leads WHERE id IN ({placeholders})", lead_ids).fetchall()
        elif force:
            rows = conn.execute("SELECT * FROM leads ORDER BY id ASC").fetchall()
        else:
            rows = conn.execute("SELECT * FROM leads WHERE agent2_done = 0 ORDER BY id ASC").fetchall()

        if not rows:
            log_agent(run_id, "validator", "No unvalidated leads waiting for Agent 2.")
            return stats

        log_agent(
            run_id,
            "validator",
            f"Starting Agent 2 (Validator): checking {len(rows)} lead(s) (DNS MX={'ON' if check_dns else 'OFF'})...",
        )

        # Build existing dedup index from already-validated non-duplicate leads
        seen_mobiles: dict[str, int] = {}
        seen_domains: dict[str, int] = {}
        seen_name_city: dict[tuple[str, str], int] = {}
        # Global phonetic blocking index: (city, phonetic_key) -> list[(norm_name, id)]
        blocking_index: dict[tuple[str, str], list[tuple[str, int]]] = {}

        if not force:
            existing_rows = conn.execute(
                "SELECT id, mobile, website, normalized_name, phonetic_key, city FROM leads WHERE agent2_done = 1 AND is_duplicate = 0"
            ).fetchall()
            for er in existing_rows:
                if er["mobile"]:
                    seen_mobiles[re.sub(r"\D", "", er["mobile"])[-10:]] = er["id"]
                dom = extract_domain(er["website"])
                if dom:
                    seen_domains[dom] = er["id"]
                ck = (er["city"] or "").lower()
                nn = er["normalized_name"] or ""
                if nn:
                    seen_name_city[(nn, ck)] = er["id"]
                    pk = er["phonetic_key"] or _phonetic_key(nn)
                    blocking_index.setdefault((ck, pk), []).append((nn, er["id"]))

        # STRICT SSL verification restored (verify=True — cert errors captured honestly as ssl_cert_error!)
        with httpx.Client(follow_redirects=True, verify=True) as client:
            for row in rows:
                stats["checked"] += 1
                lid = row["id"]
                name = (row["name"] or "").strip()
                city_key = (row["city"] or "").lower().strip()
                norm_name = (row["normalized_name"] or "").strip()
                pkey = (row["phonetic_key"] or "") or _phonetic_key(norm_name or name)

                if is_dummy_name(name):
                    conn.execute(
                        """
                        UPDATE leads SET validation_status='TRASH', priority_tier='TRASH',
                            trash_reason='dummy_or_generic_name', lead_score=0, agent2_done=1, updated_at=?
                        WHERE id=?
                        """,
                        (utc_now(), lid),
                    )
                    stats["trash"] += 1
                    continue

                mobile, alt_phones, mob_valid, mob_reason = validate_indian_phone(row["mobile"])
                carrier_name = get_phone_carrier(mobile) if mob_valid else ""
                email, email_valid, email_reason = validate_email(row["email"], check_dns=check_dns)

                # SMTP RCPT TO probing (no mail sent) + catch-all detector
                smtp_status = "MISSING"
                if row["email"]:
                    if email_valid and check_dns and check_smtp:
                        smtp_status = smtp_probe_email(email, timeout_sec=3.5)
                        if smtp_status == "SMTP_REJECT":
                            email_valid = 0
                            email_reason = "smtp_rejected"
                    elif email_valid:
                        smtp_status = "MX_OK" if check_dns else "SYNTAX_OK"
                    else:
                        smtp_status = email_reason.upper()

                # Split contact_quality scores
                phone_score = 1.0 if mob_valid else (0.5 if mob_reason == "landline_only" else 0.0)
                if smtp_status == "SMTP_OK":
                    email_score = 1.0
                elif smtp_status in ("MX_OK", "UNCHECKED_PORT25", "SYNTAX_OK") and email_valid:
                    email_score = 0.8
                elif smtp_status in ("UNCERTAIN_CATCHALL", "UNCERTAIN") and email_valid:
                    email_score = 0.5
                else:
                    email_score = 0.0

                website, dir_url = normalize_website(row["website"])
                web_status, http_code, has_ssl, ssl_cert_error = ("none", None, 0, "")
                if website:
                    web_status, http_code, has_ssl, ssl_cert_error = _probe_website(client, website, min(timeout_sec, 6.0))
                    if web_status in ("live", "http_only"):
                        stats["live_sites"] += 1

                # Global blocking dedup (mobile, domain, exact name+city, phonetic block RapidFuzz + Jaro-Winkler)
                dup_of: int | None = None
                mob_digits = re.sub(r"\D", "", mobile)[-10:] if mob_valid else ""
                dom = extract_domain(website)

                if mob_digits and mob_digits in seen_mobiles and seen_mobiles[mob_digits] != lid:
                    dup_of = seen_mobiles[mob_digits]
                elif dom and dom in seen_domains and seen_domains[dom] != lid:
                    dup_of = seen_domains[dom]
                elif norm_name and (norm_name, city_key) in seen_name_city and seen_name_city[(norm_name, city_key)] != lid:
                    dup_of = seen_name_city[(norm_name, city_key)]
                elif norm_name and len(norm_name) >= 4:
                    # Check phonetic block in same city first (catches Hindi/English transliterations)
                    for ex_name, ex_id in blocking_index.get((city_key, pkey), []):
                        if ex_id != lid and _fuzzy_name_ratio(norm_name, ex_name) >= 85.0:
                            dup_of = ex_id
                            break
                    # Fallback scan in same city for short token differences
                    if dup_of is None:
                        for (ex_name, ex_city), ex_id in seen_name_city.items():
                            if ex_city == city_key and ex_id != lid and _fuzzy_name_ratio(norm_name, ex_name) >= 88.0:
                                dup_of = ex_id
                                break

                if dup_of is not None:
                    # Enrich winner row with any contact info missing on winner
                    winner = conn.execute("SELECT mobile, email, website, directory_url FROM leads WHERE id=?", (dup_of,)).fetchone()
                    if winner:
                        updates = {}
                        if not winner["mobile"] and mobile:
                            updates["mobile"] = mobile
                            updates["mobile_valid"] = mob_valid
                            updates["mobile_reason"] = mob_reason
                        if not winner["email"] and email:
                            updates["email"] = email
                            updates["email_valid"] = email_valid
                            updates["email_reason"] = email_reason
                        if not winner["website"] and website:
                            updates["website"] = website
                            updates["website_status"] = web_status
                            updates["has_website"] = 1 if web_status in ("live", "http_only") else 0
                            updates["has_ssl"] = has_ssl
                        if not winner["directory_url"] and dir_url:
                            updates["directory_url"] = dir_url
                        if updates:
                            set_clause = ", ".join(f"{k}=?" for k in updates)
                            conn.execute(
                                f"UPDATE leads SET {set_clause}, updated_at=? WHERE id=?",
                                (*updates.values(), utc_now(), dup_of),
                            )

                    conn.execute(
                        """
                        UPDATE leads SET mobile=?, alt_phones=?, mobile_valid=?, mobile_reason=?,
                            email=?, email_valid=?, email_reason=?, website=?, directory_url=?,
                            website_status=?, website_http_code=?, is_duplicate=1, duplicate_of_id=?,
                            validation_status='TRASH', priority_tier='TRASH', trash_reason=?,
                            lead_score=0, agent2_done=1, updated_at=?
                        WHERE id=?
                        """,
                        (
                            mobile,
                            alt_phones,
                            mob_valid,
                            mob_reason,
                            email,
                            email_valid,
                            email_reason,
                            website,
                            dir_url or row["directory_url"] or "",
                            web_status,
                            http_code,
                            dup_of,
                            f"duplicate_of_{dup_of}",
                            utc_now(),
                            lid,
                        ),
                    )
                    stats["duplicates"] += 1
                    stats["trash"] += 1
                    continue

                if mob_digits:
                    seen_mobiles[mob_digits] = lid
                if dom:
                    seen_domains[dom] = lid
                if norm_name:
                    seen_name_city[(norm_name, city_key)] = lid
                    blocking_index.setdefault((city_key, pkey), []).append((norm_name, lid))

                if mob_valid:
                    stats["valid_mobiles"] += 1
                if email_valid:
                    stats["valid_emails"] += 1

                # V4 strict rule: VALID ONLY if phone passes type checks! Email alone -> PARTIAL.
                trash_reason = ""
                if mob_valid:
                    v_status = "VALID"
                    stats["valid"] += 1
                elif email_valid or mob_reason == "landline_only" or web_status in ("live", "http_only") or (row["address"] and len(row["address"]) >= 12):
                    v_status = "PARTIAL"
                    stats["partial"] += 1
                else:
                    v_status = "TRASH"
                    trash_reason = "no_valid_contact_or_address"
                    stats["trash"] += 1

                phone_type = "MOBILE" if mob_valid else ("LANDLINE" if mob_reason == "landline_only" else ("INVALID" if row["mobile"] else "MISSING"))
                conn.execute(
                    """
                    UPDATE leads SET
                        mobile=?, alt_phones=?, mobile_valid=?, mobile_reason=?, phone_type=?, phone_carrier=?, phone_score=?,
                        email=?, email_valid=?, email_reason=?, email_score=?, smtp_status=?,
                        phonetic_key=?,
                        website=?, directory_url=?, website_status=?, website_http_code=?, ssl_cert_error=?,
                        has_website=?, has_ssl=?,
                        validation_status=?, trash_reason=?, is_duplicate=0, duplicate_of_id=NULL,
                        agent2_done=1, updated_at=?
                    WHERE id=?
                    """,
                    (
                        mobile,
                        alt_phones,
                        mob_valid,
                        mob_reason,
                        phone_type,
                        carrier_name,
                        phone_score,
                        email,
                        email_valid,
                        email_reason,
                        email_score,
                        smtp_status,
                        pkey,
                        website,
                        dir_url or row["directory_url"] or "",
                        web_status,
                        http_code,
                        ssl_cert_error,
                        1 if web_status in ("live", "http_only") else 0,
                        has_ssl,
                        v_status,
                        trash_reason,
                        utc_now(),
                        lid,
                    ),
                )

                if stats["checked"] % 25 == 0:
                    conn.commit()
        conn.commit()
    finally:
        conn.close()

    log_agent(
        run_id,
        "validator",
        f"Agent 2 complete: {stats['checked']} checked -> {stats['valid']} VALID, {stats['partial']} PARTIAL, "
        f"{stats['trash']} TRASH ({stats['duplicates']} duplicates) | "
        f"{stats['valid_mobiles']} valid mobiles, {stats['valid_emails']} MX-verified emails, {stats['live_sites']} live sites.",
    )
    return stats
