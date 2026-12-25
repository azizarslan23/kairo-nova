"""Grok-inspired real-time research, live pulse, fact-checking, and document analysis suite."""

from __future__ import annotations

import csv
import html
import json
import logging
import re
import statistics
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from config import Settings
from tools.registry import ToolRegistry

logger = logging.getLogger(__name__)

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

_POS_WORDS = {
    "yükseldi", "rekor", "artış", "büyüme", "onaylandı", "başarı", "anlaşma",
    "kazandı", "olumlu", "güçlü", "lansman", "yayınlandı", "yatırım", "destek",
    "rally", "surge", "record", "growth", "approved", "launch", "beat", "bullish", "win",
}
_NEG_WORDS = {
    "düştü", "çöktü", "kriz", "dava", "yasak", "iptal", "hata", "saldırı",
    "uyarı", "zarar", "düşüş", "reddedildi", "soruşturma", "kesinti", "enflasyon",
    "crash", "drop", "ban", "lawsuit", "outage", "loss", "hack", "bearish", "warning", "fail",
}
_REFUTE_WORDS = {
    "yalan", "asılsız", "yanlış", "sahte", "manipüle", "dezenformasyon", "iddia çürütüldü",
    "false", "fake", "hoax", "debunked", "misleading", "untrue", "fabricated", "disproved",
}
_CONFIRM_WORDS = {
    "doğrulandı", "resmi açıklama", "doğru", "onayladı", "teyit", "resmen",
    "confirmed", "official", "verified", "true", "announced", "according to",
}


class _TextExtractor(HTMLParser):
    """Lightweight stdlib HTML-to-text extractor skipping script/style/nav blocks."""

    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "noscript", "svg", "nav", "footer", "header"}:
            self._skip_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript", "svg", "nav", "footer", "header"} and self._skip_depth > 0:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            cleaned = data.strip()
            if cleaned:
                self._parts.append(cleaned)

    def get_text(self) -> str:
        return re.sub(r"\s+", " ", " ".join(self._parts)).strip()


def _http_get_text(url: str, timeout: int = 8) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(512_000)
        charset = resp.headers.get_content_charset() or "utf-8"
        return raw.decode(charset, errors="replace")


def _clean_html_text(raw_html: str) -> str:
    parser = _TextExtractor()
    try:
        parser.feed(raw_html)
        return parser.get_text()
    except Exception:
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(raw_html))).strip()


def _extract_domain(url: str) -> str:
    try:
        host = urllib.parse.urlparse(url).netloc.lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


def _score_sentiment(texts: list[str]) -> dict[str, Any]:
    pos = 0
    neg = 0
    for text in texts:
        tokens = set(re.findall(r"[a-zçğıöşüA-ZÇĞİÖŞÜ]+", text.lower()))
        pos += len(tokens & _POS_WORDS)
        neg += len(tokens & _NEG_WORDS)
    if pos == 0 and neg == 0:
        label = "nötr"
    elif pos > neg * 1.25:
        label = "olumlu"
    elif neg > pos * 1.25:
        label = "olumsuz"
    else:
        label = "karışık"
    return {"label": label, "positive_hits": pos, "negative_hits": neg}


def _search_duckduckgo(query: str, max_results: int = 6) -> list[dict[str, str]]:
    """Fetch web results from DuckDuckGo HTML endpoint without extra dependencies."""
    encoded = urllib.parse.quote_plus(query)
    url = f"https://html.duckduckgo.com/html/?q={encoded}"
    results: list[dict[str, str]] = []
    try:
        page = _http_get_text(url, timeout=9)
    except Exception as exc:
        logger.debug("DuckDuckGo search failed for '%s': %s", query, exc)
        return results

    link_pattern = re.compile(
        r'<a[^>]*class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
        re.DOTALL | re.IGNORECASE,
    )
    snip_pattern = re.compile(
        r'<a[^>]*class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</a>|'
        r'<div[^>]*class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</div>',
        re.DOTALL | re.IGNORECASE,
    )
    snippets = [
        _clean_html_text(m.group(1) or m.group(2) or "")
        for m in snip_pattern.finditer(page)
    ]

    for idx, match in enumerate(link_pattern.finditer(page)):
        if len(results) >= max_results:
            break
        raw_href = html.unescape(match.group(1))
        title = _clean_html_text(match.group(2))
        parsed = urllib.parse.urlparse(raw_href)
        qs = urllib.parse.parse_qs(parsed.query)
        target_url = qs.get("uddg", [raw_href])[0]
        if not target_url.startswith(("http://", "https://")):
            continue
        results.append(
            {
                "title": title,
                "url": target_url,
                "domain": _extract_domain(target_url),
                "source_type": "web",
                "published_at": "",
                "snippet": snippets[idx] if idx < len(snippets) else "",
            }
        )
    return results


def _search_google_news_rss(
    query: str,
    region: str = "TR",
    max_results: int = 8,
) -> list[dict[str, str]]:
    """Fetch breaking news via Google News RSS (zero API keys required)."""
    reg = region.upper().strip()
    if reg == "TR":
        hl, gl, ceid = "tr", "TR", "TR:tr"
    else:
        hl, gl, ceid = "en-US", "US", "US:en"

    if query.strip() and query.strip().lower() not in {"gündem", "gundem", "haberler", "news"}:
        q = urllib.parse.quote_plus(query.strip())
        url = f"https://news.google.com/rss/search?q={q}&hl={hl}&gl={gl}&ceid={ceid}"
    else:
        url = f"https://news.google.com/rss?hl={hl}&gl={gl}&ceid={ceid}"

    items: list[dict[str, str]] = []
    try:
        xml_text = _http_get_text(url, timeout=9)
        root = ET.fromstring(xml_text)
    except Exception as exc:
        logger.debug("Google News RSS failed for '%s': %s", query, exc)
        return items

    for item in root.findall(".//item")[:max_results]:
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub_date = (item.findtext("pubDate") or "").strip()
        desc_raw = item.findtext("description") or ""
        source_el = item.find("source")
        source_name = (source_el.text or "").strip() if source_el is not None else _extract_domain(link)
        items.append(
            {
                "title": title,
                "url": link,
                "domain": source_name or _extract_domain(link),
                "source_type": "news",
                "published_at": pub_date,
                "snippet": _clean_html_text(desc_raw)[:320],
            }
        )
    return items


def _search_x_recent(query: str, settings: Settings, max_results: int = 8) -> dict[str, Any]:
    """Optional live X (Twitter) recent search using tweepy if keys & tier permit."""
    api_key = getattr(settings, "twitter_api_key", "")
    api_secret = getattr(settings, "twitter_api_secret", "")
    access_token = getattr(settings, "twitter_access_token", "")
    access_secret = getattr(settings, "twitter_access_token_secret", "")
    if not (api_key and api_secret and access_token and access_secret):
        return {"ok": False, "reason": "X API anahtarları tanımlı değil.", "items": []}

    try:
        import tweepy
    except ImportError:
        return {"ok": False, "reason": "tweepy kurulu değil.", "items": []}

    try:
        client = tweepy.Client(
            consumer_key=api_key,
            consumer_secret=api_secret,
            access_token=access_token,
            access_token_secret=access_secret,
        )
        limit = max(10, min(max_results, 20))
        resp = client.search_recent_tweets(
            query=f"{query.strip()} -is:retweet",
            max_results=limit,
            tweet_fields=["created_at", "public_metrics", "lang"],
        )
        data = resp.data or []
        items: list[dict[str, str]] = []
        for tw in data[:max_results]:
            metrics = getattr(tw, "public_metrics", None) or {}
            likes = metrics.get("like_count", 0)
            rts = metrics.get("retweet_count", 0)
            created = tw.created_at.isoformat() if getattr(tw, "created_at", None) else ""
            items.append(
                {
                    "title": f"X gönderisi ({likes} beğeni, {rts} RT)",
                    "url": f"https://x.com/i/web/status/{tw.id}",
                    "domain": "x.com",
                    "source_type": "x",
                    "published_at": created,
                    "snippet": str(tw.text).replace("\n", " ")[:280],
                }
            )
        return {"ok": True, "items": items}
    except Exception as exc:
        return {"ok": False, "reason": f"X arama kullanılamıyor: {exc}", "items": []}


def _fetch_page_excerpt(url: str, max_chars: int = 900) -> str:
    if not url.startswith(("http://", "https://")) or "news.google.com/rss/articles" in url:
        return ""
    try:
        raw = _http_get_text(url, timeout=6)
        text = _clean_html_text(raw)
        return text[:max_chars]
    except Exception:
        return ""


def _build_sub_queries(query: str, depth: str) -> list[str]:
    base = query.strip()
    year = datetime.now().year
    queries = [base]
    if depth.lower() in {"deep", "deeper", "derin"}:
        queries.append(f"{base} {year} güncel")
        queries.append(f"{base} analiz karşılaştırma riskler")
    else:
        queries.append(f"{base} {year}")
    return queries


def grok_deep_search(
    query: str,
    settings: Settings,
    depth: str = "standard",
    max_sources: int = 8,
    include_x: bool = True,
    fetch_pages: bool = True,
) -> dict[str, Any]:
    """Run Grok DeepSearch-style multi-query web + breaking news + optional X research."""
    clean_query = query.strip()
    if not clean_query:
        return {"ok": False, "error": "Araştırma sorgusu boş olamaz."}

    depth_norm = "deep" if depth.lower() in {"deep", "deeper", "derin"} else "standard"
    limit = max(3, min(int(max_sources), 15))
    sub_queries = _build_sub_queries(clean_query, depth_norm)
    reasoning_trace: list[str] = [f"Sorgu {len(sub_queries)} alt başlığa bölündü ({depth_norm} mod)."]

    seen_urls: set[str] = set()
    sources: list[dict[str, str]] = []

    def _add_unique(rows: list[dict[str, str]]) -> int:
        added = 0
        for row in rows:
            url = (row.get("url") or "").strip()
            if not url or url in seen_urls:
                continue
            seen_urls.add(url)
            sources.append(row)
            added += 1
        return added

    for sq in sub_queries:
        web_rows = _search_duckduckgo(sq, max_results=5)
        w_added = _add_unique(web_rows)
        reasoning_trace.append(f"Web araması '{sq}': {w_added} yeni kaynak eklendi.")

    news_rows = _search_google_news_rss(clean_query, region="TR", max_results=6)
    n_added = _add_unique(news_rows)
    reasoning_trace.append(f"Canlı haber akışı (Google News): {n_added} yeni haber eklendi.")

    x_status: dict[str, Any] = {"checked": False, "ok": False, "count": 0}
    if include_x:
        x_res = _search_x_recent(clean_query, settings=settings, max_results=6)
        x_status["checked"] = True
        x_status["ok"] = bool(x_res.get("ok"))
        if x_res.get("ok"):
            x_added = _add_unique(x_res.get("items", []))
            x_status["count"] = x_added
            reasoning_trace.append(f"Canlı X araması: {x_added} gönderi eklendi.")
        else:
            x_status["reason"] = x_res.get("reason", "")
            reasoning_trace.append(f"Canlı X araması atlandı: {x_res.get('reason', 'erişim yok')}")

    sources = sources[:limit]

    if fetch_pages:
        fetched = 0
        for src in sources:
            if src.get("source_type") == "web" and fetched < (4 if depth_norm == "deep" else 2):
                excerpt = _fetch_page_excerpt(src["url"], max_chars=900)
                if excerpt:
                    src["excerpt"] = excerpt
                    fetched += 1
        reasoning_trace.append(f"Derin okuma: {fetched} web sayfasından özet metin çıkarıldı.")

    domains = sorted({s.get("domain", "") for s in sources if s.get("domain")})
    sentiment = _score_sentiment([f"{s.get('title', '')} {s.get('snippet', '')}" for s in sources])

    return {
        "ok": True,
        "query": clean_query,
        "depth": depth_norm,
        "sub_queries": sub_queries,
        "source_count": len(sources),
        "unique_domains": len(domains),
        "domains": domains,
        "sentiment": sentiment,
        "x_search": x_status,
        "reasoning_trace": reasoning_trace,
        "sources": sources,
    }


def grok_live_pulse(
    topic: str,
    settings: Settings,
    region: str = "TR",
    limit: int = 10,
) -> dict[str, Any]:
    """Pull real-time breaking news + optional X trend pulse with sentiment cues."""
    clean_topic = topic.strip() or "gündem"
    cap = max(3, min(int(limit), 20))
    news = _search_google_news_rss(clean_topic, region=region, max_results=cap)
    x_res = _search_x_recent(clean_topic, settings=settings, max_results=6)
    x_items = x_res.get("items", []) if x_res.get("ok") else []
    combined = news + x_items
    sentiment = _score_sentiment([f"{r.get('title', '')} {r.get('snippet', '')}" for r in combined])

    return {
        "ok": True,
        "topic": clean_topic,
        "region": region.upper(),
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "sentiment": sentiment,
        "news_count": len(news),
        "x_count": len(x_items),
        "x_note": "" if x_res.get("ok") else x_res.get("reason", ""),
        "headlines": news,
        "x_posts": x_items,
    }


def grok_fact_check(claim: str, settings: Settings, max_sources: int = 6) -> dict[str, Any]:
    """Cross-check a claim or tweet text against live web and news sources."""
    clean_claim = claim.strip()
    if not clean_claim:
        return {"ok": False, "error": "Doğrulanacak iddia boş olamaz."}

    direct = _search_duckduckgo(clean_claim, max_results=4)
    verify_web = _search_duckduckgo(f"{clean_claim} doğru mu fact check", max_results=4)
    news = _search_google_news_rss(clean_claim, region="TR", max_results=4)

    seen: set[str] = set()
    sources: list[dict[str, str]] = []
    for row in direct + verify_web + news:
        url = row.get("url", "")
        if url and url not in seen:
            seen.add(url)
            sources.append(row)
    sources = sources[: max(3, min(int(max_sources), 12))]

    refute_hits = 0
    confirm_hits = 0
    for src in sources:
        blob = f"{src.get('title', '')} {src.get('snippet', '')}".lower()
        if any(w in blob for w in _REFUTE_WORDS):
            src["signal"] = "çürütücü"
            refute_hits += 1
        elif any(w in blob for w in _CONFIRM_WORDS):
            src["signal"] = "destekleyici"
            confirm_hits += 1
        else:
            src["signal"] = "nötr"

    unique_domains = len({s.get("domain", "") for s in sources if s.get("domain")})
    if not sources:
        verdict = "doğrulanamadı"
        confidence = "düşük"
    elif refute_hits > 0 and confirm_hits > 0:
        verdict = "çelişkili"
        confidence = "orta"
    elif refute_hits > confirm_hits:
        verdict = "yanlış / asılsız olabilir"
        confidence = "orta" if unique_domains >= 2 else "düşük"
    elif confirm_hits >= 2 and unique_domains >= 2:
        verdict = "destekleniyor"
        confidence = "yüksek"
    elif confirm_hits == 1:
        verdict = "kısmen destekleniyor"
        confidence = "orta"
    else:
        verdict = "doğrulanamadı (ek kontrol gerekli)"
        confidence = "düşük"

    return {
        "ok": True,
        "claim": clean_claim,
        "verdict_hint": verdict,
        "confidence": confidence,
        "supporting_signals": confirm_hits,
        "refuting_signals": refute_hits,
        "unique_domains": unique_domains,
        "sources": sources,
    }


def _read_docx_text(path: Path) -> str:
    with zipfile.ZipFile(path) as zf:
        xml_bytes = zf.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    paragraphs: list[str] = []
    for p in root.findall(".//w:p", ns):
        texts = [t.text for t in p.findall(".//w:t", ns) if t.text]
        if texts:
            paragraphs.append("".join(texts))
    return "\n".join(paragraphs)


def _analyze_csv(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8-sig", newline="", errors="replace") as f:
        sample = f.read(4096)
        f.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        reader = csv.DictReader(f, dialect=dialect)
        headers = list(reader.fieldnames or [])
        rows: list[dict[str, str]] = []
        missing: dict[str, int] = {h: 0 for h in headers}
        numeric_vals: dict[str, list[float]] = {h: [] for h in headers}

        for row in reader:
            rows.append(row)
            for h in headers:
                val = (row.get(h) or "").strip()
                if not val:
                    missing[h] += 1
                    continue
                try:
                    numeric_vals[h].append(float(val.replace(",", ".")))
                except ValueError:
                    pass
            if len(rows) >= 50_000:
                break

    numeric_summary: dict[str, dict[str, float]] = {}
    for h, vals in numeric_vals.items():
        if vals and len(vals) >= max(1, len(rows) // 2):
            numeric_summary[h] = {
                "count": len(vals),
                "min": round(min(vals), 4),
                "max": round(max(vals), 4),
                "mean": round(statistics.fmean(vals), 4),
            }

    return {
        "row_count": len(rows),
        "columns": headers,
        "missing_counts": {k: v for k, v in missing.items() if v > 0},
        "numeric_summary": numeric_summary,
        "sample_rows": rows[:5],
    }


def grok_analyze_document(file_path: str, max_chars: int = 24000) -> dict[str, Any]:
    """Inspect local PDF, DOCX, CSV, JSON, TXT, Markdown, or source code files."""
    path = Path(file_path).expanduser()
    if not path.exists() or not path.is_file():
        return {"ok": False, "error": f"Dosya bulunamadı: {path}"}

    ext = path.suffix.lower()
    cap = max(1000, min(int(max_chars), 60000))
    size_bytes = path.stat().st_size

    try:
        if ext == ".csv":
            stats = _analyze_csv(path)
            return {
                "ok": True,
                "path": str(path),
                "format": "csv",
                "size_bytes": size_bytes,
                **stats,
            }

        if ext == ".json":
            raw = path.read_text(encoding="utf-8", errors="replace")
            data = json.loads(raw)
            summary: dict[str, Any] = {"top_type": type(data).__name__}
            if isinstance(data, list):
                summary["item_count"] = len(data)
                if data and isinstance(data[0], dict):
                    summary["first_item_keys"] = list(data[0].keys())
            elif isinstance(data, dict):
                summary["keys"] = list(data.keys())[:40]
            return {
                "ok": True,
                "path": str(path),
                "format": "json",
                "size_bytes": size_bytes,
                "structure": summary,
                "preview": raw[:cap],
            }

        if ext == ".docx":
            text = _read_docx_text(path)
            return {
                "ok": True,
                "path": str(path),
                "format": "docx",
                "size_bytes": size_bytes,
                "word_count": len(text.split()),
                "char_count": len(text),
                "truncated": len(text) > cap,
                "content": text[:cap],
            }

        if ext == ".pdf":
            try:
                from pypdf import PdfReader
            except ImportError:
                return {
                    "ok": False,
                    "error": "PDF metin okuma için `pip install pypdf` gerekli.",
                }
            reader = PdfReader(str(path))
            pages_text: list[str] = []
            for idx, page in enumerate(reader.pages):
                txt = page.extract_text() or ""
                if txt.strip():
                    pages_text.append(f"[Sayfa {idx + 1}]\n{txt.strip()}")
                if sum(len(x) for x in pages_text) >= cap:
                    break
            joined = "\n\n".join(pages_text)
            return {
                "ok": True,
                "path": str(path),
                "format": "pdf",
                "size_bytes": size_bytes,
                "page_count": len(reader.pages),
                "truncated": len(joined) > cap,
                "content": joined[:cap],
            }

        # Plain text / Markdown / source code
        text = path.read_text(encoding="utf-8", errors="replace")
        return {
            "ok": True,
            "path": str(path),
            "format": ext.lstrip(".") or "text",
            "size_bytes": size_bytes,
            "line_count": len(text.splitlines()),
            "word_count": len(text.split()),
            "truncated": len(text) > cap,
            "content": text[:cap],
        }
    except Exception as exc:
        return {"ok": False, "error": f"Dosya analizi hatası ({path.name}): {exc}"}


def grok_save_dossier(
    title: str,
    markdown_body: str,
    settings: Settings,
    output_path: str = "",
) -> dict[str, Any]:
    """Save a structured Markdown research dossier with metadata header."""
    clean_title = title.strip() or "Arastirma_Raporu"
    if output_path.strip():
        dest = Path(output_path.strip()).expanduser()
    else:
        slug = re.sub(r"[^a-zA-Z0-9çğıöşüÇĞİÖŞÜ_-]+", "_", clean_title).strip("_")[:48] or "rapor"
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = settings.data_dir / "research_dossiers" / f"{slug}_{ts}.md"

    dest.parent.mkdir(parents=True, exist_ok=True)
    header = (
        f"# {clean_title}\n\n"
        f"- Tarih: {datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
        f"- Modül: J.A.R.V.I.S. Grok Research Suite\n\n"
    )
    body = markdown_body.strip()
    full_text = body if body.startswith("# ") else header + body + "\n"
    dest.write_text(full_text, encoding="utf-8")
    return {
        "ok": True,
        "path": str(dest),
        "size_bytes": dest.stat().st_size,
    }


def register_grok_suite_tools(registry: ToolRegistry, settings: Settings) -> None:
    """Register Grok-style live research, pulse, fact-check, and document tools."""
    registry.register(
        name="grok_deep_search",
        description=(
            "Grok DeepSearch tarzı çok adımlı canlı araştırma yapar: sorguyu alt sorgulara böler, "
            "web, Google News RSS ve (erişim varsa) canlı X gönderilerini tarar, önde gelen sayfaları "
            "okur ve adım adım araştırma iziyle kaynaklı veri döndürür."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Araştırılacak konu veya soru."},
                "depth": {
                    "type": "string",
                    "enum": ["standard", "deep"],
                    "description": "standard (hızlı) veya deep (daha geniş alt sorgular ve derin okuma).",
                },
                "max_sources": {
                    "type": "integer",
                    "description": "Döndürülecek maksimum kaynak sayısı (varsayılan 8).",
                },
                "include_x": {
                    "type": "boolean",
                    "description": "API erişimi varsa canlı X aramasını da dahil et (varsayılan true).",
                },
            },
            "required": ["query"],
        },
        handler=lambda query, depth="standard", max_sources=8, include_x=True: grok_deep_search(
            query=query,
            settings=settings,
            depth=depth,
            max_sources=max_sources,
            include_x=include_x,
        ),
    )

    registry.register(
        name="grok_live_pulse",
        description=(
            "Grok tarzı anlık gündem ve duygu (sentiment) nabzı çıkarır: belirtilen konu veya genel gündem "
            "için güncel son dakika haberlerini ve (erişim varsa) X gönderilerini toplar."
        ),
        parameters={
            "type": "object",
            "properties": {
                "topic": {"type": "string", "description": "Konu (ör: 'yapay zeka', 'BIST 100', 'gündem')."},
                "region": {"type": "string", "description": "Bölge kodu: 'TR' veya 'US'."},
                "limit": {"type": "integer", "description": "Maksimum haber sayısı (varsayılan 10)."},
            },
            "required": ["topic"],
        },
        handler=lambda topic, region="TR", limit=10: grok_live_pulse(
            topic=topic,
            settings=settings,
            region=region,
            limit=limit,
        ),
    )

    registry.register(
        name="grok_fact_check",
        description=(
            "Bir iddiayı, haberi veya tweet metnini birden fazla canlı web ve haber kaynağında "
            "çapraz kontrol eder; destekleyici/çürütücü sinyalleri ve güven düzeyini döndürür."
        ),
        parameters={
            "type": "object",
            "properties": {
                "claim": {"type": "string", "description": "Doğrulanacak iddia veya metin."},
                "max_sources": {"type": "integer", "description": "Maksimum kaynak sayısı (varsayılan 6)."},
            },
            "required": ["claim"],
        },
        handler=lambda claim, max_sources=6: grok_fact_check(
            claim=claim,
            settings=settings,
            max_sources=max_sources,
        ),
    )

    registry.register(
        name="grok_analyze_document",
        description=(
            "Bilgisayardaki yerel bir PDF, DOCX, CSV, JSON, TXT, Markdown veya kaynak kod dosyasını "
            "Grok belge analizi tarzında okuyup yapı/istatistik/özet verisi çıkarır."
        ),
        parameters={
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "Analiz edilecek dosyanın tam yolu."},
                "max_chars": {"type": "integer", "description": "Maksimum karakter limiti (varsayılan 24000)."},
            },
            "required": ["file_path"],
        },
        handler=grok_analyze_document,
    )

    registry.register(
        name="grok_save_dossier",
        description=(
            "Araştırma veya DeepSearch sonucunu kaynaklarıyla birlikte yapılandırılmış Markdown (.md) "
            "dosyası olarak kaydeder."
        ),
        parameters={
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Rapor başlığı."},
                "markdown_body": {"type": "string", "description": "Kaydedilecek Markdown içerik."},
                "output_path": {"type": "string", "description": "İsteğe bağlı hedef dosya yolu."},
            },
            "required": ["title", "markdown_body"],
        },
        handler=lambda title, markdown_body, output_path="": grok_save_dossier(
            title=title,
            markdown_body=markdown_body,
            settings=settings,
            output_path=output_path,
        ),
    )
