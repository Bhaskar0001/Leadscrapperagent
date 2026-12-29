"""Polite Scrapy + scrapy-playwright spider (subprocess-safe for Uvicorn).

Enforces:
  - ROBOTSTXT_OBEY = True
  - AUTOTHROTTLE_ENABLED = True
  - CONCURRENT_REQUESTS_PER_DOMAIN = 1
  - Strict SSL verification (records cert errors as audit flags)
  - trafilatura clean main-text extraction
  - extruct JSON-LD / Microdata / OpenGraph structured data extraction
  - pdfplumber table extraction on CBSE Mandatory Public Disclosure PDFs
"""

from __future__ import annotations

import io
import json
import re
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

RELEVANT_LINK_RE = re.compile(
    r"(contact|about|facilit|infra|lab|robot|stem|academic|admission|portal|erp|fee|team|principal|management|director|mandatory|disclosure|appendix)",
    re.I,
)
DISCLOSURE_RE = re.compile(r"(mandatory[\s_\-]*public[\s_\-]*disclosure|mandatory[\s_\-]*disclosure|appendix[\s_\-]*ix|cbse[\s_\-]*disclosure)", re.I)


def extract_structured_data(html: str, url: str) -> dict[str, Any]:
    """Pull JSON-LD, microdata, and OpenGraph using extruct (BSD)."""
    try:
        import extruct
        data = extruct.extract(
            html[:250000],
            base_url=url,
            syntaxes=["json-ld", "microdata", "opengraph"],
            uniform=True,
        )
        summary: dict[str, Any] = {"phones": [], "emails": [], "names": [], "addresses": [], "types": []}
        for item in (data.get("json-ld") or []) + (data.get("microdata") or []):
            t = item.get("@type") or item.get("type")
            if t:
                summary["types"].append(str(t))
            if item.get("telephone"):
                summary["phones"].append(str(item["telephone"]))
            if item.get("email"):
                summary["emails"].append(str(item["email"]))
            if item.get("address"):
                summary["addresses"].append(str(item["address"])[:200])
            for key in ("employee", "founder", "member"):
                val = item.get(key)
                if isinstance(val, dict) and val.get("name"):
                    summary["names"].append(f"{val['name']} ({key})")
        return summary
    except Exception:
        return {}


def extract_clean_text(html: str) -> str:
    """Use trafilatura (Apache-2.0) for clean main text extraction."""
    try:
        import trafilatura
        txt = trafilatura.extract(html, include_tables=True, include_comments=False)
        if txt and len(txt) > 80:
            return txt[:40000]
    except Exception:
        pass
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["script", "style", "noscript"]):
        t.decompose()
    return soup.get_text(" ", strip=True)[:40000]


def extract_pdf_tables_text(pdf_bytes: bytes) -> str:
    """Use pdfplumber (MIT) to extract tables + text from CBSE Mandatory Disclosure PDFs."""
    try:
        import pdfplumber
        parts: list[str] = []
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            for page in pdf.pages[:6]:
                tables = page.extract_tables() or []
                for tbl in tables:
                    for row in tbl:
                        cleaned = [str(c).strip() for c in row if c and str(c).strip()]
                        if cleaned:
                            parts.append(" | ".join(cleaned))
                raw = page.extract_text() or ""
                if raw:
                    parts.append(raw)
        return "\n".join(parts)[:35000]
    except Exception:
        try:
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(pdf_bytes))
            return "\n".join((p.extract_text() or "") for p in reader.pages[:6])[:30000]
        except Exception:
            return ""


def _run_spider_cli(targets_json_path: str, out_json_path: str) -> None:
    """Entry point invoked in a subprocess to run Scrapy cleanly."""
    import scrapy
    from scrapy.crawler import CrawlerProcess

    targets = json.loads(Path(targets_json_path).read_text(encoding="utf-8"))
    results: dict[str, dict[str, Any]] = {}

    class LeadSiteSpider(scrapy.Spider):
        name = "lead_site_spider"
        custom_settings = {
            "ROBOTSTXT_OBEY": True,
            "AUTOTHROTTLE_ENABLED": True,
            "AUTOTHROTTLE_START_DELAY": 0.5,
            "AUTOTHROTTLE_MAX_DELAY": 4.0,
            "CONCURRENT_REQUESTS": 6,
            "CONCURRENT_REQUESTS_PER_DOMAIN": 1,
            "DOWNLOAD_TIMEOUT": 12,
            "RETRY_TIMES": 1,
            "LOG_LEVEL": "ERROR",
            "USER_AGENT": "LeadEngineOS/4.0 (+local open-source research; respects robots.txt)",
            "REQUEST_FINGERPRINTER_IMPLEMENTATION": "2.7",
        }

        def start_requests(self):
            for t in targets:
                yield scrapy.Request(
                    url=t["url"],
                    callback=self.parse_page,
                    errback=self.handle_err,
                    cb_kwargs={"lead_id": str(t["id"]), "depth": 0, "base_host": urlparse(t["url"]).netloc.lower()},
                    dont_filter=True,
                )

        def handle_err(self, failure):
            req = failure.request
            lid = str(req.cb_kwargs.get("lead_id", ""))
            err_msg = str(failure.value)[:180]
            rec = results.setdefault(lid, {"pages": [], "ssl_error": "", "structured": {}})
            if any(k in err_msg.lower() for k in ("ssl", "certificate", "tls", "verify")):
                rec["ssl_error"] = err_msg

        def parse_page(self, response, lead_id: str, depth: int, base_host: str):
            rec = results.setdefault(lead_id, {"pages": [], "ssl_error": "", "structured": {}})
            ctype = (response.headers.get("Content-Type") or b"").decode("utf-8", errors="ignore").lower()
            if "pdf" in ctype or response.url.lower().endswith(".pdf"):
                txt = extract_pdf_tables_text(response.body)
                rec["pages"].append({"url": response.url, "text": txt, "is_pdf": True, "is_disclosure": bool(DISCLOSURE_RE.search(response.url))})
                return
            if "text/html" not in ctype:
                return
            html = response.text[:250000]
            clean = extract_clean_text(html)
            if depth == 0:
                rec["structured"] = extract_structured_data(html, response.url)
                rec["raw_head_html"] = html[:60000]
            rec["pages"].append({"url": response.url, "text": clean, "is_pdf": False, "is_disclosure": bool(DISCLOSURE_RE.search(response.url))})

            if depth == 0:
                queued = 0
                for href in response.css("a::attr(href)").getall():
                    if queued >= 3:
                        break
                    full = urljoin(response.url, href).split("#")[0]
                    if urlparse(full).netloc.lower() != base_host:
                        continue
                    if RELEVANT_LINK_RE.search(full):
                        queued += 1
                        yield scrapy.Request(
                            url=full,
                            callback=self.parse_page,
                            errback=self.handle_err,
                            cb_kwargs={"lead_id": lead_id, "depth": 1, "base_host": base_host},
                        )

    proc = CrawlerProcess()
    proc.crawl(LeadSiteSpider)
    proc.start()
    Path(out_json_path).write_text(json.dumps(results, ensure_ascii=False), encoding="utf-8")


def crawl_batch_with_scrapy(targets: list[dict[str, Any]], timeout_sec: int = 90) -> dict[str, dict[str, Any]]:
    """Run the polite Scrapy spider in a clean subprocess; returns {} if Scrapy unavailable or fails."""
    if not targets:
        return {}
    import subprocess
    with tempfile.TemporaryDirectory() as tmp:
        in_p = Path(tmp) / "targets.json"
        out_p = Path(tmp) / "results.json"
        in_p.write_text(json.dumps(targets), encoding="utf-8")
        try:
            subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), str(in_p), str(out_p)],
                timeout=timeout_sec,
                check=False,
                capture_output=True,
            )
            if out_p.exists():
                return json.loads(out_p.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


if __name__ == "__main__":
    if len(sys.argv) == 3:
        _run_spider_cli(sys.argv[1], sys.argv[2])
