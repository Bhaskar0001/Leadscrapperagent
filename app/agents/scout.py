"""Agent 1: Scout — Discovers raw leads from free open-source data & optional official APIs.

Target geography strictly enforced: UP, UK, HP, Haryana (HR), Punjab (PB).
Sources:
  1. OpenStreetMap Overpass API (100% free, open data, zero CAPTCHA)
  2. Optional Google Places API (New Text Search) — only if user provides key in Settings
  3. Optional Serper.dev Google Search API — only if user provides key in Settings
  4. User CSV Upload normalizer (turn any raw CSV into validated, enriched leads)
"""

from __future__ import annotations

import csv
import io
import json
import re
from typing import Any
from urllib.parse import urlparse

import httpx

from app.config import (
    CATEGORIES,
    DEFAULT_OVERPASS_MIRRORS,
    SOCIAL_OR_DIRECTORY_DOMAINS,
    STATE_ALIASES,
    TARGET_STATES,
    USER_AGENT,
)
from app.database import get_conn, get_settings, log_agent, record_provenance, utc_now

try:
    import jellyfish as _jellyfish
except Exception:
    _jellyfish = None


def compute_phonetic_key(name: str) -> str:
    norm = normalize_name(name)
    if not norm:
        return ""
    if _jellyfish is None:
        return norm[:8]
    # Metaphone of first 2 significant tokens handles Hindi/English transliterations
    tokens = [t for t in norm.split() if len(t) >= 2][:2]
    return "|".join(_jellyfish.metaphone(t) for t in tokens)


def geocode_address_nominatim(address: str, city: str, state_code: str) -> tuple[float | None, float | None, str]:
    """Rate-limited (1 req/s) Nominatim geocoder via geopy (MIT)."""
    try:
        from geopy.geocoders import Nominatim
        from geopy.extra.rate_limiter import RateLimiter
    except Exception:
        return None, None, ""
    try:
        geo = Nominatim(user_agent="LeadEngineOS/4.0 (local research tool)", timeout=8)
        geocode = RateLimiter(geo.geocode, min_delay_seconds=1.1, swallow_exceptions=True)
        state_name = TARGET_STATES.get(state_code, {}).get("name", state_code)
        q = ", ".join(p for p in [address, city, state_name, "India"] if p)
        loc = geocode(q)
        if loc:
            return float(loc.latitude), float(loc.longitude), "nominatim"
    except Exception:
        pass
    return None, None, ""

try:
    from rapidfuzz import fuzz as _rf_fuzz
except Exception:
    _rf_fuzz = None


def _name_match_score(a: str, b: str) -> float:
    na = normalize_name(a)
    nb = normalize_name(b)
    if not na or not nb:
        return 0.0
    if _rf_fuzz:
        return float(_rf_fuzz.token_set_ratio(na, nb))
    a_toks = set(na.split())
    b_toks = set(nb.split())
    return (len(a_toks & b_toks) / max(1, len(a_toks))) * 100.0


def normalize_name(name: str) -> str:
    text = (name or "").lower().strip()
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    text = re.sub(
        r"\b(the|pvt|private|ltd|limited|inc|llp|sr|sec|senior|secondary|public|high|inter|college|school|academy|institute|classes|center|centre|clinic|gym)\b",
        " ",
        text,
    )
    return re.sub(r"\s+", " ", text).strip()


def normalize_state(raw_state: str | None) -> str:
    if not raw_state:
        return ""
    s = raw_state.strip().lower()
    if s.upper() in TARGET_STATES:
        return s.upper()
    return STATE_ALIASES.get(s, "")


def infer_state_from_text(text: str) -> str:
    low = (text or "").lower()
    for state_code, info in TARGET_STATES.items():
        if info["name"].lower() in low:
            return state_code
        for city in info["cities"]:
            if re.search(rf"\b{re.escape(city.lower())}\b", low):
                return state_code
    for alias, code in STATE_ALIASES.items():
        if len(alias) >= 4 and alias in low:
            return code
    return ""


def _build_address(tags: dict[str, str], city: str, state_code: str) -> str:
    parts = []
    for key in (
        "addr:housenumber",
        "addr:street",
        "addr:suburb",
        "addr:neighbourhood",
        "addr:locality",
        "addr:district",
        "addr:city",
        "addr:postcode",
    ):
        val = tags.get(key)
        if val and val.strip() and val.strip() not in parts:
            parts.append(val.strip())
    state_name = TARGET_STATES.get(state_code, {}).get("name", state_code)
    if city and not any(city.lower() in p.lower() for p in parts):
        parts.append(city)
    if state_name and not any(state_name.lower() in p.lower() for p in parts):
        parts.append(state_name)
    return ", ".join(parts)


NON_SCHOOL_RE = re.compile(
    r"\b(ielts|pte|toefl|visa|immigration|study\s*abroad|overseas|defence|defense|nda|cds|ssb|"
    r"coaching|tuition|neet|jee|iit|upsc|ias|pcs|ssc|banking|cat\s+prep|it\s*cent(?:er|re)|"
    r"computer\s*cent(?:er|re)|computer\s*training|spoken\s*english|driving\s*school|music\s*school|"
    r"dance\s*school|dance\s*academy|makeup|beauty\s*academy|hair\s*academy|online\b|edtech|"
    r"digital\s*marketing|coding\s*bootcamp|martial\s*arts|karate|taekwondo|tennis\s*academy|"
    r"cricket\s*academy|football\s*academy|swimming|chess\s*academy|yoga\s*school|aviation|"
    r"hotel\s*management|paramedical|nursing\s*college|pharmacy|polytechnic|b\.?ed|mba\b)\b",
    re.I,
)


def _is_non_k12_school(name: str, tags: dict[str, str]) -> bool:
    blob = " ".join([name, tags.get("description", ""), tags.get("amenity", ""), tags.get("training", "")])
    return bool(NON_SCHOOL_RE.search(blob))


def _is_delhi_border_leak(tags: dict[str, str]) -> bool:
    pc = (tags.get("addr:postcode") or "").strip()
    if pc.startswith("110") and len(pc) == 6:
        return True
    addr_state = (tags.get("addr:state") or "").strip().lower()
    if addr_state in ("delhi", "nct of delhi", "new delhi"):
        return True
    return False


def _extract_osm_phone(tags: dict[str, str]) -> str:
    for key in (
        "contact:mobile",
        "mobile",
        "contact:phone",
        "phone",
        "telephone",
        "contact:whatsapp",
    ):
        val = tags.get(key)
        if val and val.strip():
            return val.strip()
    return ""


def _extract_osm_email(tags: dict[str, str]) -> str:
    for key in ("contact:email", "email"):
        val = tags.get(key)
        if val and val.strip():
            return val.strip()
    return ""


def _extract_osm_website(tags: dict[str, str]) -> str:
    for key in ("contact:website", "website", "url"):
        val = tags.get(key)
        if val and val.strip():
            return val.strip()
    return ""


def _extract_board_from_osm(tags: dict[str, str], name: str) -> str:
    combined = " ".join(
        [
            name,
            tags.get("description", ""),
            tags.get("operator", ""),
            tags.get("education", ""),
            tags.get("grades", ""),
            tags.get("isced:level", ""),
            tags.get("curriculum", ""),
        ]
    ).lower()
    if "cbse" in combined:
        return "CBSE"
    if "icse" in combined or "isc" in combined:
        return "ICSE/ISC"
    if "ib " in combined or "cambridge" in combined or "igcse" in combined:
        return "IB/Cambridge"
    if any(k in combined for k in ("kendriya vidyalaya", "kv ", "jnv", "navodaya")):
        return "Govt (KV/JNV)"
    if any(k in combined for k in ("upmsp", "up board")):
        return "State Board (UPMSP)"
    if any(k in combined for k in ("ubse", "uk board", "uttarakhand board")):
        return "State Board (UK)"
    if "hpbose" in combined:
        return "State Board (HPBOSE)"
    if "hbse" in combined:
        return "State Board (HBSE)"
    if "pseb" in combined:
        return "State Board (PSEB)"
    if any(k in combined for k in ("play school", "preschool", "pre-school", "montessori", "kindergarten")):
        return "Pre-School"
    if any(k in combined for k in ("convent", "public school", "international school", "academy")):
        return "Private School"
    if any(k in combined for k in ("govt", "government", "sarkari", "rajkiya", "primary school")):
        return "Govt/Primary School"
    return ""


def _build_details(tags: dict[str, str], category: str, city: str, state_code: str) -> str:
    pieces = [CATEGORIES[category]["label"]]
    if tags.get("operator"):
        pieces.append(f"Operator: {tags['operator']}")
    if tags.get("operator:type"):
        pieces.append(f"Type: {tags['operator:type']}")
    if tags.get("description"):
        pieces.append(tags["description"][:140])
    if tags.get("opening_hours"):
        pieces.append(f"Hours: {tags['opening_hours']}")
    if tags.get("board") or tags.get("curriculum"):
        pieces.append(f"Board/Curriculum: {tags.get('board') or tags.get('curriculum')}")
    if tags.get("amenity"):
        pieces.append(f"Tag: {tags['amenity']}")
    elif tags.get("leisure"):
        pieces.append(f"Tag: {tags['leisure']}")
    elif tags.get("shop"):
        pieces.append(f"Tag: {tags['shop']}")
    elif tags.get("tourism"):
        pieces.append(f"Tag: {tags['tourism']}")
    elif tags.get("office"):
        pieces.append(f"Tag: {tags['office']}")
    pieces.append(f"{city}, {TARGET_STATES[state_code]['name']}")
    return " | ".join(pieces)


def _insert_lead(conn, lead: dict[str, Any]) -> bool:
    ext_id = lead.get("external_id") or ""
    if ext_id:
        existing = conn.execute(
            "SELECT id FROM leads WHERE source = ? AND external_id = ? LIMIT 1",
            (lead["source"], ext_id),
        ).fetchone()
        if existing:
            return False
    now = utc_now()
    norm_nm = normalize_name(lead["name"])
    pkey = compute_phonetic_key(lead["name"])
    cur = conn.execute(
        """
        INSERT INTO leads (
            run_id, track, category, state, city, name, normalized_name, phonetic_key,
            mobile, alt_phones, email, address, details, lat, lon,
            website, source, external_id, board_type,
            validation_status, agent1_done, raw_json, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', 1, ?, ?, ?)
        """,
        (
            lead.get("run_id"),
            lead["track"],
            lead["category"],
            lead["state"],
            lead["city"],
            lead["name"][:220],
            norm_nm,
            pkey,
            lead.get("mobile", ""),
            lead.get("alt_phones", ""),
            lead.get("email", ""),
            lead.get("address", "")[:400],
            lead.get("details", "")[:600],
            lead.get("lat"),
            lead.get("lon"),
            lead.get("website", "")[:350],
            lead["source"],
            ext_id,
            lead.get("board_type", ""),
            json.dumps(lead.get("raw", {}), ensure_ascii=False)[:4000],
            now,
            now,
        ),
    )
    lid = int(cur.lastrowid)
    src = lead["source"]
    base_conf = {"google_places": 0.9, "osm": 0.72, "cbse_udise_csv": 0.88, "csv_upload": 0.65, "manual": 0.8}.get(src, 0.6)
    record_provenance(conn, lid, "name", lead["name"], src, base_conf)
    if lead.get("mobile"):
        record_provenance(conn, lid, "mobile", lead["mobile"], src, base_conf)
    if lead.get("email"):
        record_provenance(conn, lid, "email", lead["email"], src, base_conf)
    if lead.get("website"):
        record_provenance(conn, lid, "website", lead["website"], src, base_conf)
    if lead.get("address"):
        record_provenance(conn, lid, "address", lead["address"], src, base_conf)
    return True


def _query_overpass(
    client: httpx.Client,
    city: str,
    lat: float,
    lon: float,
    radius_m: int,
    category: str,
    limit: int,
    mirrors: list[str],
) -> list[dict[str, Any]]:
    cat_cfg = CATEGORIES[category]
    out_limit = max(limit * 3, 120)
    radii = [min(radius_m, 9500), min(int(radius_m * 0.6), 6000)]

    last_err = None
    for rad in radii:
        blocks = [f"  nwr{f}(around:{rad},{lat},{lon});" for f in cat_cfg["osm_filters"]]
        query = (
            f"[out:json][timeout:20];\n(\n"
            + "\n".join(blocks)
            + f"\n);\nout center tags {out_limit};"
        )
        for url in mirrors:
            try:
                resp = client.post(
                    url,
                    data={"data": query},
                    headers={"User-Agent": USER_AGENT},
                    timeout=httpx.Timeout(connect=5.0, read=22.0, write=8.0, pool=8.0),
                )
                if resp.status_code == 200:
                    data = resp.json()
                    return data.get("elements", [])
                last_err = f"HTTP {resp.status_code} from {url}"
            except Exception as exc:
                last_err = f"{type(exc).__name__}: {exc} ({url})"
    raise RuntimeError(last_err or "All Overpass mirrors failed")


def _query_google_places(
    client: httpx.Client,
    api_key: str,
    city: str,
    state_name: str,
    category: str,
    limit: int,
) -> list[dict[str, Any]]:
    query_text = f"{CATEGORIES[category]['places_query']} in {city}, {state_name}, India"
    resp = client.post(
        "https://places.googleapis.com/v1/places:searchText",
        headers={
            "Content-Type": "application/json",
            "X-Goog-Api-Key": api_key,
            "X-Goog-FieldMask": (
                "places.id,places.displayName,places.formattedAddress,"
                "places.nationalPhoneNumber,places.internationalPhoneNumber,"
                "places.websiteUri,places.location,places.rating,places.userRatingCount,"
                "places.businessStatus,places.primaryTypeDisplayName"
            ),
        },
        json={"textQuery": query_text, "pageSize": min(limit, 20), "languageCode": "en"},
        timeout=20.0,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Google Places HTTP {resp.status_code}: {resp.text[:250]}")
    return resp.json().get("places", [])


def _query_serper(
    client: httpx.Client,
    api_key: str,
    city: str,
    state_name: str,
    category: str,
    limit: int,
) -> list[dict[str, Any]]:
    query_text = f"{CATEGORIES[category]['places_query']} {city} {state_name}"
    resp = client.post(
        "https://google.serper.dev/places",
        headers={"X-API-KEY": api_key, "Content-Type": "application/json"},
        json={"q": query_text, "gl": "in", "hl": "en", "num": min(limit, 20)},
        timeout=20.0,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Serper HTTP {resp.status_code}: {resp.text[:250]}")
    return resp.json().get("places", [])


def run_scout(
    run_id: int,
    states: list[str],
    cities: list[str] | None,
    categories: list[str],
    max_per_query: int | None = None,
    use_google_places: bool = True,
    use_serper: bool = True,
) -> dict[str, Any]:
    """Run Agent 1 across selected states, cities, and categories."""
    settings = get_settings()
    limit = int(max_per_query or settings.get("max_leads_per_query") or 60)
    limit = max(5, min(limit, 200))

    custom_overpass = (settings.get("overpass_url") or "").strip()
    mirrors = ([custom_overpass] if custom_overpass else []) + DEFAULT_OVERPASS_MIRRORS
    google_key = (settings.get("google_places_api_key") or "").strip() if use_google_places else ""
    serper_key = (settings.get("serper_api_key") or "").strip() if use_serper else ""

    valid_states = [s for s in states if s in TARGET_STATES]
    valid_categories = [c for c in categories if c in CATEGORIES]
    if not valid_states:
        raise ValueError("Select at least one valid target state: UP, UK, HP, HR, PB")
    if not valid_categories:
        raise ValueError("Select at least one valid category.")

    city_filter = {c.strip().lower() for c in (cities or []) if c.strip()}
    targets: list[tuple[str, str, tuple[float, float, int]]] = []
    for st in valid_states:
        st_cities = TARGET_STATES[st]["cities"]
        chosen = (
            [(c, coords) for c, coords in st_cities.items() if c.lower() in city_filter]
            if city_filter
            else list(st_cities.items())[:2]  # default top 2 hubs per state for fast runs
        )
        for city, coords in chosen:
            targets.append((st, city, coords))

    if not targets:
        raise ValueError("No matching cities found for the selected states.")

    log_agent(
        run_id,
        "scout",
        f"Starting Agent 1 (Scout): {len(targets)} city-target(s) x {len(valid_categories)} category(ies) | "
        f"Sources: OpenStreetMap"
        + (" + Google Places API" if google_key else "")
        + (" + Serper API" if serper_key else ""),
    )

    stats = {"inserted": 0, "skipped_existing": 0, "osm_hits": 0, "places_hits": 0, "serper_hits": 0, "errors": 0}
    conn = get_conn()
    try:
        with httpx.Client(follow_redirects=True) as client:
            for st, city, (lat, lon, radius_m) in targets:
                state_name = TARGET_STATES[st]["name"]
                for cat in valid_categories:
                    track = CATEGORIES[cat]["track"]
                    # 1. Primary 100% Free Source: OpenStreetMap Overpass API
                    try:
                        elements = _query_overpass(client, city, lat, lon, radius_m, cat, limit, mirrors)
                        city_added = 0
                        # Prioritize elements that have phone/website/email first!
                        elements.sort(
                            key=lambda el: (
                                1 if _extract_osm_phone(el.get("tags", {})) else 0,
                                1 if _extract_osm_website(el.get("tags", {})) else 0,
                                1 if _extract_osm_email(el.get("tags", {})) else 0,
                            ),
                            reverse=True,
                        )
                        for el in elements:
                            if city_added >= limit:
                                break
                            tags = el.get("tags", {}) or {}
                            name = (tags.get("name") or tags.get("name:en") or "").strip()
                            if not name:
                                continue
                            # Skip border leaks into Delhi NCT (outside UP/UK/HP/HR/PB)
                            if _is_delhi_border_leak(tags):
                                continue
                            # Keep Schools track strictly K-12! Route coaching/IELTS/IT/defence to coaching track.
                            actual_cat = cat
                            actual_track = track
                            if cat == "school" and _is_non_k12_school(name, tags):
                                continue
                            if cat == "coaching" and tags.get("amenity") == "school":
                                if not _is_non_k12_school(name, tags) and not re.search(
                                    r"coach|tuition|neet|jee|upsc|ssc|ielts|classes|academy",
                                    name,
                                    re.I,
                                ):
                                    continue
                            center = el.get("center") or {}
                            lead = {
                                "run_id": run_id,
                                "track": actual_track,
                                "category": actual_cat,
                                "state": st,
                                "city": city,
                                "name": name,
                                "mobile": _extract_osm_phone(tags),
                                "email": _extract_osm_email(tags),
                                "website": _extract_osm_website(tags),
                                "address": _build_address(tags, city, st),
                                "details": _build_details(tags, cat, city, st),
                                "lat": el.get("lat") or center.get("lat"),
                                "lon": el.get("lon") or center.get("lon"),
                                "source": "osm",
                                "external_id": f"{el.get('type', 'n')}/{el.get('id', '')}",
                                "board_type": _extract_board_from_osm(tags, name) if track == "school" else "",
                                "raw": tags,
                            }
                            if _insert_lead(conn, lead):
                                stats["inserted"] += 1
                                stats["osm_hits"] += 1
                                city_added += 1
                            else:
                                stats["skipped_existing"] += 1
                        conn.commit()
                        log_agent(
                            run_id,
                            "scout",
                            f"[OSM] {city} ({st}) · {cat}: found {len(elements)} raw, added {city_added} new leads.",
                        )
                    except Exception as exc:
                        stats["errors"] += 1
                        log_agent(
                            run_id,
                            "scout",
                            f"[OSM] {city} ({st}) · {cat} failed: {exc}",
                            level="warning",
                        )

                    # 2. Optional Google Places API (official key from Settings)
                    if google_key:
                        try:
                            places = _query_google_places(client, google_key, city, state_name, cat, min(limit, 20))
                            added = 0
                            for p in places:
                                if p.get("businessStatus") == "CLOSED_PERMANENTLY":
                                    continue
                                name = (p.get("displayName") or {}).get("text", "").strip()
                                if not name:
                                    continue
                                loc = p.get("location") or {}
                                rating = p.get("rating")
                                rcount = p.get("userRatingCount")
                                details = f"{CATEGORIES[cat]['label']} | Google Rating: {rating or 'N/A'} ({rcount or 0} reviews) | {city}, {state_name}"
                                lead = {
                                    "run_id": run_id,
                                    "track": track,
                                    "category": cat,
                                    "state": st,
                                    "city": city,
                                    "name": name,
                                    "mobile": p.get("nationalPhoneNumber") or p.get("internationalPhoneNumber") or "",
                                    "email": "",
                                    "website": p.get("websiteUri") or "",
                                    "address": p.get("formattedAddress") or f"{city}, {state_name}",
                                    "details": details,
                                    "lat": loc.get("latitude"),
                                    "lon": loc.get("longitude"),
                                    "source": "google_places",
                                    "external_id": p.get("id") or "",
                                    "board_type": _extract_board_from_osm({}, name) if track == "school" else "",
                                    "raw": p,
                                }
                                if _insert_lead(conn, lead):
                                    stats["inserted"] += 1
                                    stats["places_hits"] += 1
                                    added += 1
                                else:
                                    stats["skipped_existing"] += 1
                            conn.commit()
                            log_agent(run_id, "scout", f"[Google Places] {city} ({st}) · {cat}: added {added} leads.")
                        except Exception as exc:
                            stats["errors"] += 1
                            log_agent(run_id, "scout", f"[Google Places] {city} ({st}) · {cat} error: {exc}", level="warning")

                    # 3. Optional Serper.dev API (free-tier key from Settings)
                    if serper_key:
                        try:
                            places = _query_serper(client, serper_key, city, state_name, cat, min(limit, 20))
                            added = 0
                            for p in places:
                                name = (p.get("title") or "").strip()
                                if not name:
                                    continue
                                details = f"{CATEGORIES[cat]['label']} | Rating: {p.get('rating', 'N/A')} ({p.get('ratingCount', 0)} reviews) | {city}, {state_name}"
                                lead = {
                                    "run_id": run_id,
                                    "track": track,
                                    "category": cat,
                                    "state": st,
                                    "city": city,
                                    "name": name,
                                    "mobile": p.get("phoneNumber") or "",
                                    "email": "",
                                    "website": p.get("website") or "",
                                    "address": p.get("address") or f"{city}, {state_name}",
                                    "details": details,
                                    "lat": p.get("latitude"),
                                    "lon": p.get("longitude"),
                                    "source": "serper",
                                    "external_id": str(p.get("cid") or p.get("placeId") or f"{name}:{city}"),
                                    "board_type": _extract_board_from_osm({}, name) if track == "school" else "",
                                    "raw": p,
                                }
                                if _insert_lead(conn, lead):
                                    stats["inserted"] += 1
                                    stats["serper_hits"] += 1
                                    added += 1
                                else:
                                    stats["skipped_existing"] += 1
                            conn.commit()
                            log_agent(run_id, "scout", f"[Serper] {city} ({st}) · {cat}: added {added} leads.")
                        except Exception as exc:
                            stats["errors"] += 1
                            log_agent(run_id, "scout", f"[Serper] {city} ({st}) · {cat} error: {exc}", level="warning")
    finally:
        conn.close()

    log_agent(
        run_id,
        "scout",
        f"Agent 1 complete: {stats['inserted']} new leads stored, {stats['skipped_existing']} already existed, {stats['errors']} warnings.",
    )
    return stats


def _pick_col(row: dict[str, str], aliases: list[str]) -> str:
    lower_map = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
    for alias in aliases:
        if alias in lower_map and lower_map[alias]:
            return lower_map[alias]
    for alias in aliases:
        for k, v in lower_map.items():
            if alias in k and v:
                return v
    return ""


def import_csv_leads(
    csv_bytes: bytes,
    default_state: str = "",
    default_category: str = "school",
    run_id: int | None = None,
) -> dict[str, Any]:
    """Import raw leads from any user-uploaded CSV and prepare them for Agents 2, 3 & 4."""
    text = csv_bytes.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("Uploaded CSV has no header row.")

    fallback_cat = default_category if default_category in CATEGORIES else "school"
    fallback_state = normalize_state(default_state)

    stats = {"imported": 0, "skipped_empty": 0, "skipped_out_of_region": 0}
    conn = get_conn()
    try:
        for idx, row in enumerate(reader, start=1):
            name = _pick_col(
                row,
                [
                    "business / school name",
                    "school name",
                    "business name",
                    "schname",
                    "school_name",
                    "name",
                    "title",
                    "institute",
                ],
            )
            if not name:
                stats["skipped_empty"] += 1
                continue

            address = _pick_col(row, ["details & address", "address", "full address", "location", "street"])
            city = _pick_col(row, ["city", "town", "district", "block_name"])
            pincode = _pick_col(row, ["pincode", "pin", "postal", "postcode"])
            if pincode and pincode not in address:
                address = f"{address}, {pincode}".strip(", ")
            aff_no = _pick_col(row, ["affiliation no", "aff_no", "affiliation", "udise_code", "schcd", "udise"])
            raw_state = _pick_col(row, ["state", "region", "province"])
            if raw_state:
                state = normalize_state(raw_state)
                if state not in TARGET_STATES:
                    stats["skipped_out_of_region"] += 1
                    continue
            else:
                state = infer_state_from_text(f"{address} {city}") or fallback_state
                if state not in TARGET_STATES:
                    stats["skipped_out_of_region"] += 1
                    continue

            raw_cat = _pick_col(row, ["category", "type", "segment", "business type"]).lower()
            cat = fallback_cat
            if any(k in raw_cat for k in ("school", "cbse", "icse", "vidyalaya", "convent")):
                cat = "school"
            elif any(k in raw_cat for k in ("coach", "tuition", "academy", "neet", "jee", "upsc", "ielts")):
                cat = "coaching"
            elif any(k in raw_cat for k in ("gym", "fitness", "yoga")):
                cat = "gym"
            elif any(k in raw_cat for k in ("clinic", "hospital", "dental", "diagnostic", "lab")):
                cat = "clinic"
            elif any(k in raw_cat for k in ("hotel", "pg", "hostel", "guest")):
                cat = "hotel_pg"
            elif any(k in raw_cat for k in ("salon", "spa", "retail", "shop", "store", "showroom")):
                cat = "salon_retail"
            elif any(k in raw_cat for k in ("office", "factory", "warehouse", "company")):
                cat = "office_factory"

            mobile = _pick_col(row, ["mobile", "phone", "contact", "whatsapp", "tel", "number"])
            email = _pick_col(row, ["email", "mail", "e-mail"])
            website = _pick_col(row, ["website", "url", "site", "web", "domain"])
            details = _pick_col(row, ["details", "description", "notes", "info"]) or f"{CATEGORIES[cat]['label']} | Imported CSV"
            principal = _pick_col(row, ["principal", "headmaster", "contact person", "owner"])
            if principal and principal.lower() not in details.lower():
                details = f"{details} | Contact: {principal}"
            if aff_no and aff_no not in details:
                details = f"{details} | Aff/UDISE: {aff_no}"

            # Make external_id stable enough to avoid double-importing same row
            domain = urlparse(website if website.startswith("http") else f"https://{website}").netloc.lower() if website else ""
            ext_id = f"csv:{normalize_name(name)}:{state}:{city.lower() or domain or idx}"

            lead = {
                "run_id": run_id,
                "track": CATEGORIES[cat]["track"],
                "category": cat,
                "state": state,
                "city": city or TARGET_STATES[state]["name"],
                "name": name,
                "mobile": mobile,
                "email": email,
                "website": website,
                "address": address or f"{city}, {TARGET_STATES[state]['name']}",
                "details": details,
                "source": "cbse_udise_csv" if aff_no else "csv_upload",
                "external_id": ext_id,
                "board_type": _extract_board_from_osm({"description": details}, name) if cat == "school" else "",
                "raw": dict(row),
            }
            if _insert_lead(conn, lead):
                if aff_no:
                    conn.execute(
                        "UPDATE leads SET affiliation_no=? WHERE source=? AND external_id=?",
                        (aff_no, lead["source"], ext_id),
                    )
                stats["imported"] += 1
        conn.commit()
    finally:
        conn.close()

    log_agent(
        run_id,
        "scout",
        f"[CSV Upload] Imported {stats['imported']} leads | skipped empty: {stats['skipped_empty']} | out-of-region (not UP/UK/HP/HR/PB): {stats['skipped_out_of_region']}",
    )
    return stats


_BLOCKED_SEARCH_HOSTS = SOCIAL_OR_DIRECTORY_DOMAINS | {
    "gov.in",
    "nic.in",
    "cbse.gov.in",
    "cbseacademic.nic.in",
    "saras.cbse.gov.in",
    "youtube.com",
    "play.google.com",
    "apps.apple.com",
    "linkedin.com",
    "quora.com",
    "reddit.com",
    "pinterest.com",
    "yelp.com",
    "tripadvisor.in",
    "tripadvisor.com",
    "mappls.com",
    "openstreetmap.org",
    "bharatibiz.com",
    "idbf.in",
    "icbse.com",
    "targetstudy.com",
    "schools.org.in",
    "entranceindia.com",
    "studyapt.com",
    "liko.in",
    "schoolkhoj.com",
    "eduvidya.com",
    "yellowpages.in",
    "asklaila.com",
    "grotal.com",
    "magicpin.in",
    "zomato.com",
    "swiggy.com",
    "practo.com",
    "lybrate.com",
    "jdmagicbox.com",
    "tradeindia.com",
    "exportersindia.com",
    "schoolsofdehradun.com",
    "ezyadmission.com",
    "boardingedus.com",
    "eduminatti.com",
    "ezyschooling.com",
    "admission24.com",
}


def _is_official_candidate(url: str, lead_name: str, title: str, body: str) -> bool:
    if not url or not url.startswith(("http://", "https://")):
        return False
    low_url = url.lower()
    if any(low_url.endswith(ext) for ext in (".pdf", ".doc", ".docx", ".jpg", ".png", ".xml")):
        return False
    try:
        host = urlparse(url).netloc.lower().split(":")[0]
    except Exception:
        return False
    clean_host = re.sub(r"^www\.", "", host)
    if not clean_host or "." not in clean_host:
        return False
    if clean_host in _BLOCKED_SEARCH_HOSTS or any(clean_host.endswith("." + b) for b in _BLOCKED_SEARCH_HOSTS):
        return False

    # Require reasonable name similarity with domain or result title
    dom_stem = clean_host.split(".")[0]
    title_score = _name_match_score(lead_name, title)
    dom_score = _name_match_score(lead_name, dom_stem)
    # Also allow initials match for famous schools (e.g., "cjm" / "dps" / "kv")
    norm_tokens = [t for t in normalize_name(lead_name).split() if len(t) > 1]
    initials = "".join(t[0] for t in norm_tokens[:4]) if len(norm_tokens) >= 2 else ""
    initials_hit = bool(initials and len(initials) >= 3 and initials in dom_stem)
    token_hits = sum(1 for t in norm_tokens if len(t) >= 4 and (t in clean_host or t in (title or "").lower()))

    return title_score >= 58 or dom_score >= 55 or initials_hit or token_hits >= 2


def discover_missing_websites(
    run_id: int | None = None,
    limit: int = 25,
    track: str = "all",
) -> dict[str, Any]:
    """Use free open-source `ddgs` (no API key!) to discover official websites for leads missing URLs."""
    try:
        from ddgs import DDGS
    except Exception as exc:
        log_agent(run_id, "scout", f"[ddgs] Not available: {exc}", level="warning")
        return {"searched": 0, "found": 0, "errors": 1}

    limit = max(1, min(limit, 60))
    where = [
        "validation_status != 'TRASH'",
        "(website IS NULL OR website = '' OR website_status = 'dead')",
        "(website_discovered_via IS NULL OR website_discovered_via = '')",
    ]
    params: list[Any] = []
    if track in ("school", "business"):
        where.append("track = ?")
        params.append(track)

    conn = get_conn()
    stats = {"searched": 0, "found": 0, "not_found": 0, "errors": 0}
    try:
        rows = conn.execute(
            f"""
            SELECT id, name, city, state, category, track
            FROM leads
            WHERE {' AND '.join(where)}
            ORDER BY (CASE WHEN track='school' THEN 0 ELSE 1 END), (CASE WHEN mobile_valid=1 THEN 0 ELSE 1 END), id ASC
            LIMIT ?
            """,
            (*params, limit),
        ).fetchall()

        if not rows:
            log_agent(run_id, "scout", "[ddgs] No leads missing websites left to discover.")
            return stats

        log_agent(run_id, "scout", f"[ddgs] Auto-discovering official websites for {len(rows)} lead(s) (free, no API key)...")

        with DDGS() as ddgs:
            for r in rows:
                lid = r["id"]
                name = (r["name"] or "").strip()
                city = (r["city"] or "").strip()
                state_name = TARGET_STATES.get(r["state"], {}).get("name", r["state"])
                query = f"{name} {city} {state_name} official website"
                stats["searched"] += 1
                found_url = ""
                try:
                    # Unquoted search avoids DDGSException ("No results found") on typoed OSM names
                    results = list(ddgs.text(query, region="in-en", max_results=6))
                    for item in results:
                        href = (item.get("href") or "").strip()
                        title = (item.get("title") or "").strip()
                        body = (item.get("body") or "").strip()
                        if _is_official_candidate(href, name, title, body):
                            p = urlparse(href)
                            found_url = f"{p.scheme}://{p.netloc}"
                            break
                except Exception as exc:
                    if "no results" not in str(exc).lower():
                        stats["errors"] += 1
                        log_agent(run_id, "scout", f"[ddgs] {name}: {type(exc).__name__}: {str(exc)[:80]}", level="warning")

                now = utc_now()
                if found_url:
                    conn.execute(
                        """
                        UPDATE leads SET website=?, website_discovered_via='ddgs',
                            agent2_done=0, agent3_done=0, updated_at=?
                        WHERE id=?
                        """,
                        (found_url, now, lid),
                    )
                    conn.commit()
                    stats["found"] += 1
                    log_agent(run_id, "scout", f"[ddgs] Found site for {name} ({city}) -> {found_url}")
                else:
                    conn.execute(
                        "UPDATE leads SET website_discovered_via='ddgs_miss', updated_at=? WHERE id=?",
                        (now, lid),
                    )
                    conn.commit()
                    stats["not_found"] += 1
    finally:
        conn.close()

    log_agent(
        run_id,
        "scout",
        f"[ddgs] Discovery complete: searched {stats['searched']} -> found {stats['found']} official site(s), {stats['not_found']} misses, {stats['errors']} errors.",
    )
    return stats
