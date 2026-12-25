"""Self-learning tools: learn skills from YouTube/web, persist reusable workflows, and analyze user activity."""

from __future__ import annotations

import html
import json
import logging
import re
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx

from config import Settings
from core.activity_tracker import ActivityTracker
from core.memory import MemoryStore
from tools.registry import ToolRegistry

logger = logging.getLogger(__name__)

_YT_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{11}$")
_CAPTION_TRACKS_RE = re.compile(r'"captionTracks"\s*:\s*(\[.*?\])', re.DOTALL)
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_XML_TEXT_RE = re.compile(r"<text[^>]*>(.*?)</text>", re.IGNORECASE | re.DOTALL)
_SCRIPT_STYLE_RE = re.compile(r"<(script|style|noscript|svg|header|footer|nav)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def extract_youtube_video_id(url_or_id: str) -> str | None:
    """Extract an 11-character YouTube video ID from common URL formats or a bare ID."""
    raw = url_or_id.strip()
    if _YT_ID_RE.match(raw):
        return raw
    try:
        parsed = urlparse(raw if raw.startswith(("http://", "https://")) else f"https://{raw}")
    except Exception:
        return None
    host = (parsed.netloc or "").lower()
    if "youtu.be" in host:
        vid = parsed.path.lstrip("/").split("/")[0]
        return vid if _YT_ID_RE.match(vid) else None
    if "youtube.com" in host or "youtube-nocookie.com" in host:
        qs = parse_qs(parsed.query)
        if "v" in qs and _YT_ID_RE.match(qs["v"][0]):
            return qs["v"][0]
        parts = [p for p in parsed.path.split("/") if p]
        for prefix in ("shorts", "embed", "live", "v"):
            if prefix in parts:
                idx = parts.index(prefix)
                if idx + 1 < len(parts) and _YT_ID_RE.match(parts[idx + 1]):
                    return parts[idx + 1]
    return None


async def fetch_youtube_content(
    url_or_id: str,
    languages: tuple[str, ...] = ("tr", "en"),
    max_chars: int = 14000,
) -> dict[str, Any]:
    """Fetch YouTube video title and transcript via youtube-transcript-api or direct timedtext fallback."""
    video_id = extract_youtube_video_id(url_or_id)
    if not video_id:
        return {"ok": False, "error": f"Geçerli bir YouTube video linki veya ID bulunamadı: {url_or_id}"}

    watch_url = f"https://www.youtube.com/watch?v={video_id}"
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    title = ""
    transcript_text = ""
    source_engine = ""

    # 1. Fetch watch page HTML for title + caption fallback
    page_html = ""
    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True, headers=headers) as client:
            resp = await client.get(watch_url)
            if resp.status_code == 200:
                page_html = resp.text
                m = _TITLE_RE.search(page_html)
                if m:
                    title = html.unescape(m.group(1)).replace("- YouTube", "").strip()
    except Exception as exc:
        logger.debug("YouTube sayfası alınamadı: %s", exc)

    # 2. Try youtube-transcript-api if installed
    try:
        from youtube_transcript_api import YouTubeTranscriptApi

        api = YouTubeTranscriptApi()
        if hasattr(api, "fetch"):
            fetched = api.fetch(video_id, languages=list(languages))
            transcript_text = " ".join(getattr(seg, "text", "") for seg in fetched)
        else:
            rows = YouTubeTranscriptApi.get_transcript(video_id, languages=list(languages))
            transcript_text = " ".join(r.get("text", "") for r in rows)
        if transcript_text.strip():
            source_engine = "youtube-transcript-api"
    except ImportError:
        pass
    except Exception as exc:
        logger.debug("youtube-transcript-api altyazı alamadı: %s", exc)

    # 3. Zero-dependency fallback via captionTracks XML inside watch page HTML
    if not transcript_text.strip() and page_html:
        match = _CAPTION_TRACKS_RE.search(page_html)
        if match:
            try:
                tracks = json.loads(match.group(1))
                chosen = None
                for lang in languages:
                    chosen = next((t for t in tracks if str(t.get("languageCode", "")).startswith(lang)), None)
                    if chosen:
                        break
                if not chosen and tracks:
                    chosen = tracks[0]
                if chosen and chosen.get("baseUrl"):
                    async with httpx.AsyncClient(timeout=12.0, follow_redirects=True, headers=headers) as client:
                        cap_resp = await client.get(chosen["baseUrl"])
                        if cap_resp.status_code == 200:
                            chunks = [html.unescape(c).replace("\n", " ").strip() for c in _XML_TEXT_RE.findall(cap_resp.text)]
                            transcript_text = " ".join(c for c in chunks if c)
                            if transcript_text.strip():
                                source_engine = f"timedtext ({chosen.get('languageCode', 'auto')})"
            except Exception as exc:
                logger.debug("Altyazı fallback hatası: %s", exc)

    clean_transcript = " ".join(transcript_text.split())[:max_chars]
    if not clean_transcript:
        return {
            "ok": False,
            "video_id": video_id,
            "url": watch_url,
            "title": title,
            "error": (
                "Video altyazısı/transkripti alınamadı (altyazı kapalı olabilir veya `youtube-transcript-api` kurulu değil). "
                "İstersen `pip install youtube-transcript-api` kurabilir veya video özetini doğrudan paylaşabilirsin."
            ),
        }

    return {
        "ok": True,
        "video_id": video_id,
        "url": watch_url,
        "title": title or f"YouTube Video ({video_id})",
        "engine": source_engine,
        "transcript": clean_transcript,
        "char_count": len(clean_transcript),
    }


async def fetch_web_article(url: str, max_chars: int = 12000) -> dict[str, Any]:
    """Fetch a web page's title and readable plain text without heavy external dependencies."""
    raw = (url or "").strip()
    if not raw:
        return {"ok": False, "error": "Geçerli bir web bağlantısı girilmedi."}
    if not raw.startswith(("http://", "https://")):
        raw = f"https://{raw}"
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return {"ok": False, "error": f"Geçersiz URL: {url}"}

    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True, headers=headers) as client:
            resp = await client.get(raw)
            if resp.status_code >= 400:
                return {"ok": False, "url": raw, "error": f"Sayfa okunamadı (HTTP {resp.status_code})."}
            ctype = (resp.headers.get("content-type") or "").lower()
            body = resp.text
    except Exception as exc:
        return {"ok": False, "url": raw, "error": f"Bağlantı hatası: {exc}"}

    title = ""
    if "html" in ctype or "<html" in body[:500].lower():
        m = _TITLE_RE.search(body)
        if m:
            title = " ".join(html.unescape(m.group(1)).split())[:160]
        cleaned = _SCRIPT_STYLE_RE.sub(" ", body)
        cleaned = _HTML_TAG_RE.sub(" ", cleaned)
        text = html.unescape(cleaned)
    else:
        text = body

    clean_text = " ".join(text.split())[:max_chars]
    if not clean_text:
        return {"ok": False, "url": raw, "title": title, "error": "Sayfadan okunabilir metin çıkarılamadı."}

    return {
        "ok": True,
        "source_type": "web",
        "url": raw,
        "title": title or parsed.netloc,
        "engine": "httpx-html-reader",
        "transcript": clean_text,
        "char_count": len(clean_text),
    }


def _build_self_improvement_suggestions(
    category_minutes: list[dict[str, Any]],
    top_apps: list[dict[str, Any]],
) -> list[str]:
    """Generate actionable Turkish improvement suggestions based on observed usage."""
    suggestions: list[str] = []
    if not category_minutes:
        return ["Henüz yeterli aktivite verisi toplanmadı. Jarvis arka planda çalıştıkça alışkanlıklarını özetleyeceğim."]

    top_cat = category_minutes[0]["category"]
    mapping = {
        "kodlama": "En çok kodlama üzerinde vakit harcıyorsun. Tek komutla test/build çalıştırma ve hata analiz otomasyonları ekleyebiliriz.",
        "terminal": "Terminal kullanımı yüksek. Sık çalıştırdığın komutları kayıtlı Jarvis yeteneği (`save_learned_skill`) olarak tanımlayıp sesle çalıştırabiliriz.",
        "arastirma": "Araştırma ve içerik tüketimi önde. İzlediğin YouTube videolarını otomatik özetleyip PDF rapora çeviren günlük bir rutin kurabiliriz.",
        "ofis": "Ofis/belge ağırlıklı çalışıyorsun. Toplantı notlarını otomatik takvim etkinliğine ve PDF özete dönüştürme akışı işini hızlandırır.",
        "iletisim": "İletişim uygulamalarında aktifsin. Önemli mesaj/e-posta özetleri ve günlük ajanda hatırlatmaları kurabiliriz.",
        "tasarim_medya": "Tasarım ve medya ağırlıklı çalışıyorsun. Proje dosyalarını otomatik yedekleme ve klasör düzenleme görevleri ekleyebiliriz.",
        "oyun": "Oyun oturumları öne çıkıyor. Oyun öncesi RAM temizleme (`optimize_ram_and_temp`) kısayolu performansı artırabilir.",
    }
    if top_cat in mapping:
        suggestions.append(mapping[top_cat])

    if len(top_apps) >= 2:
        app_names = ", ".join(a["app_name"] for a in top_apps[:3])
        suggestions.append(f"En sık kullandığın uygulamalar: {app_names}. Bu uygulamalarla ilgili kısayol/otomasyon oluşturmamı isteyebilirsin.")
    return suggestions


class LearningStore:
    """SQLite store for Jarvis's learned skills and local background activity history."""

    def __init__(self, memory: MemoryStore) -> None:
        self.memory = memory
        self._init_schema()

    def _init_schema(self) -> None:
        with self.memory._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS learned_skills (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    source_type TEXT NOT NULL DEFAULT 'manual', -- 'youtube' | 'web' | 'activity' | 'manual'
                    source_url TEXT DEFAULT '',
                    category TEXT DEFAULT 'genel',
                    summary TEXT NOT NULL,
                    steps_json TEXT DEFAULT '[]',
                    commands_json TEXT DEFAULT '[]',
                    times_used INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS activity_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    app_name TEXT NOT NULL,
                    window_title TEXT DEFAULT '',
                    category TEXT DEFAULT 'diger',
                    duration_seconds INTEGER NOT NULL DEFAULT 15,
                    recorded_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_activity_recorded ON activity_log(recorded_at);
                """
            )

    def save_skill(
        self,
        title: str,
        summary: str,
        steps: list[str] | str = "",
        commands: list[str] | str = "",
        source_type: str = "manual",
        source_url: str = "",
        category: str = "genel",
        sync_knowledge: bool = True,
    ) -> dict[str, Any]:
        if isinstance(steps, str):
            steps_list = [line.strip("-• \t") for line in steps.splitlines() if line.strip()]
        else:
            steps_list = [str(s).strip() for s in steps if str(s).strip()]

        if isinstance(commands, str):
            cmds_list = [line.strip() for line in commands.splitlines() if line.strip()]
        else:
            cmds_list = [str(c).strip() for c in commands if str(c).strip()]

        now = datetime.now().isoformat(timespec="seconds")
        with self.memory._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO learned_skills
                    (title, source_type, source_url, category, summary, steps_json, commands_json, times_used, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (
                    title.strip(),
                    source_type.strip() or "manual",
                    source_url.strip(),
                    category.strip() or "genel",
                    summary.strip(),
                    json.dumps(steps_list, ensure_ascii=False),
                    json.dumps(cmds_list, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            skill_id = int(cur.lastrowid)

        if sync_knowledge and hasattr(self.memory, "upsert_knowledge"):
            try:
                kb_parts = [summary.strip()]
                if steps_list:
                    kb_parts.append("Adımlar: " + " | ".join(steps_list[:6]))
                if cmds_list:
                    kb_parts.append("Komutlar: " + " ; ".join(cmds_list[:6]))
                if source_url.strip():
                    kb_parts.append(f"Kaynak: {source_url.strip()}")
                self.memory.upsert_knowledge(
                    title=title.strip()[:140],
                    content="\n".join(p for p in kb_parts if p)[:1800],
                    category=category.strip() or "learned",
                    tags=f"learned,{source_type.strip() or 'manual'}",
                )
            except Exception as exc:
                logger.debug("Bilgi bankası senkronizasyonu atlandı: %s", exc)

        return self.get_skill(skill_id) or {"id": skill_id, "title": title}

    @staticmethod
    def _row_to_skill(row: Any) -> dict[str, Any]:
        d = dict(row)
        d["steps"] = json.loads(d.pop("steps_json", "[]") or "[]")
        d["commands"] = json.loads(d.pop("commands_json", "[]") or "[]")
        return d

    def get_skill(self, skill_id: int) -> dict[str, Any] | None:
        with self.memory._connect() as conn:
            row = conn.execute("SELECT * FROM learned_skills WHERE id = ?", (skill_id,)).fetchone()
        return self._row_to_skill(row) if row else None

    def list_skills(self, category: str = "", query: str = "", limit: int = 25) -> list[dict[str, Any]]:
        sql = "SELECT * FROM learned_skills WHERE 1=1"
        params: list[Any] = []
        if category.strip():
            sql += " AND lower(category) = lower(?)"
            params.append(category.strip())
        if query.strip():
            pat = f"%{query.strip()}%"
            sql += " AND (title LIKE ? OR summary LIKE ? OR steps_json LIKE ?)"
            params.extend([pat, pat, pat])
        sql += " ORDER BY times_used DESC, id DESC LIMIT ?"
        params.append(max(1, min(limit, 100)))
        with self.memory._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_skill(r) for r in rows]

    def mark_skill_used(self, skill_id: int) -> bool:
        with self.memory._connect() as conn:
            cur = conn.execute(
                "UPDATE learned_skills SET times_used = times_used + 1, updated_at = ? WHERE id = ?",
                (datetime.now().isoformat(timespec="seconds"), skill_id),
            )
            return cur.rowcount > 0

    def delete_skill(self, skill_id: int) -> bool:
        with self.memory._connect() as conn:
            cur = conn.execute("DELETE FROM learned_skills WHERE id = ?", (skill_id,))
            return cur.rowcount > 0

    def record_activity(
        self,
        app_name: str,
        window_title: str,
        category: str,
        duration_seconds: int = 15,
    ) -> int:
        with self.memory._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO activity_log (app_name, window_title, category, duration_seconds, recorded_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    app_name.strip(),
                    window_title.strip()[:240],
                    category.strip(),
                    max(1, int(duration_seconds)),
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
            return int(cur.lastrowid)

    def summarize_activity(self, hours: int = 24) -> dict[str, Any]:
        since = (datetime.now() - timedelta(hours=max(1, hours))).isoformat(timespec="seconds")
        with self.memory._connect() as conn:
            total_row = conn.execute(
                "SELECT COALESCE(SUM(duration_seconds), 0) AS total_sec, COUNT(*) AS samples FROM activity_log WHERE recorded_at >= ?",
                (since,),
            ).fetchone()
            cat_rows = conn.execute(
                """
                SELECT category, SUM(duration_seconds) AS total_sec
                FROM activity_log WHERE recorded_at >= ?
                GROUP BY category ORDER BY total_sec DESC LIMIT 10
                """,
                (since,),
            ).fetchall()
            app_rows = conn.execute(
                """
                SELECT app_name, SUM(duration_seconds) AS total_sec
                FROM activity_log WHERE recorded_at >= ?
                GROUP BY app_name ORDER BY total_sec DESC LIMIT 10
                """,
                (since,),
            ).fetchall()
            title_rows = conn.execute(
                """
                SELECT app_name, window_title, SUM(duration_seconds) AS total_sec
                FROM activity_log WHERE recorded_at >= ? AND window_title != ''
                GROUP BY app_name, window_title ORDER BY total_sec DESC LIMIT 8
                """,
                (since,),
            ).fetchall()

        total_sec = int(total_row["total_sec"] or 0)
        samples = int(total_row["samples"] or 0)
        category_minutes = [
            {
                "category": r["category"],
                "minutes": round(int(r["total_sec"]) / 60.0, 1),
                "share_percent": round((int(r["total_sec"]) / total_sec) * 100, 1) if total_sec else 0.0,
            }
            for r in cat_rows
        ]
        top_apps = [
            {"app_name": r["app_name"], "minutes": round(int(r["total_sec"]) / 60.0, 1)}
            for r in app_rows
        ]
        top_windows = [
            {"app_name": r["app_name"], "window_title": r["window_title"], "minutes": round(int(r["total_sec"]) / 60.0, 1)}
            for r in title_rows
        ]
        return {
            "hours": hours,
            "samples": samples,
            "total_minutes": round(total_sec / 60.0, 1),
            "categories": category_minutes,
            "top_apps": top_apps,
            "top_windows": top_windows,
            "suggestions": _build_self_improvement_suggestions(category_minutes, top_apps),
        }

    def clear_activity(self) -> int:
        with self.memory._connect() as conn:
            cur = conn.execute("DELETE FROM activity_log")
            return cur.rowcount


def register_learning_tools(
    registry: ToolRegistry,
    settings: Settings,
    memory: MemoryStore,
    tracker: ActivityTracker | None = None,
) -> tuple[LearningStore, ActivityTracker]:
    """Register YouTube learning, reusable skill memory, and background activity insight tools."""
    store = LearningStore(memory=memory)
    active_tracker = tracker or ActivityTracker(
        learning_store=store,
        poll_seconds=getattr(settings, "activity_poll_seconds", 15),
        enabled=getattr(settings, "enable_activity_tracker", True),
    )

    async def learn_from_youtube(url: str, goal: str = "", max_chars: int = 12000) -> dict[str, Any]:
        info = await fetch_youtube_content(url, max_chars=max_chars)
        if not info.get("ok"):
            return info
        info["source_type"] = "youtube"
        info["goal"] = goal.strip() or "Videodaki önemli adımları ve uygulanabilir bilgileri öğren."
        info["next_step"] = (
            "Transkripti analiz et; öğrenilen bilgiyi kalıcı hale getirmek için `save_learned_skill` "
            "aracını çağır (yetenek otomatik olarak Bilgi Bankasına da işlenir). Kullanıcı bilgisayarda "
            "uygulamanı istediyse `run_command`, `write_file` veya `macro_save` ile güvenli şekilde uygula."
        )
        return info

    async def learn_from_url(url: str, goal: str = "", max_chars: int = 12000) -> dict[str, Any]:
        if extract_youtube_video_id(url):
            return await learn_from_youtube(url, goal=goal, max_chars=max_chars)
        info = await fetch_web_article(url, max_chars=max_chars)
        if not info.get("ok"):
            return info
        info["goal"] = goal.strip() or "Sayfadaki önemli bilgileri ve uygulanabilir adımları öğren."
        info["next_step"] = (
            "İçeriği analiz et ve kalıcı hale getirmek için `save_learned_skill` aracını çağır "
            "(source_type='web'). Kullanıcı uygula derse güvenli şekilde uygula."
        )
        return info

    def save_learned_skill(
        title: str,
        summary: str,
        steps: str = "",
        commands: str = "",
        source_type: str = "manual",
        source_url: str = "",
        category: str = "genel",
    ) -> dict[str, Any]:
        skill = store.save_skill(
            title=title,
            summary=summary,
            steps=steps,
            commands=commands,
            source_type=source_type,
            source_url=source_url,
            category=category,
        )
        return {"ok": True, "skill": skill}

    def list_learned_skills(category: str = "", query: str = "", limit: int = 20) -> dict[str, Any]:
        skills = store.list_skills(category=category, query=query, limit=limit)
        return {"ok": True, "skills": skills, "count": len(skills)}

    def mark_skill_used(skill_id: int) -> dict[str, Any]:
        updated = store.mark_skill_used(skill_id)
        return {"ok": updated, "skill_id": skill_id}

    def delete_learned_skill(skill_id: int) -> dict[str, Any]:
        deleted = store.delete_skill(skill_id)
        return {"ok": deleted, "skill_id": skill_id}

    def get_activity_summary(hours: int = 24) -> dict[str, Any]:
        summary = store.summarize_activity(hours=hours)
        summary["ok"] = True
        summary["tracker_status"] = active_tracker.status()
        return summary

    def control_activity_tracker(action: str = "status") -> dict[str, Any]:
        act = action.strip().lower()
        if act == "pause":
            active_tracker.pause()
            return {"ok": True, "action": "pause", "status": active_tracker.status()}
        if act == "resume":
            active_tracker.resume()
            return {"ok": True, "action": "resume", "status": active_tracker.status()}
        if act == "start":
            active_tracker.enabled = True
            active_tracker.start()
            return {"ok": True, "action": "start", "status": active_tracker.status()}
        if act == "stop":
            active_tracker.stop()
            return {"ok": True, "action": "stop", "status": active_tracker.status()}
        if act == "clear":
            deleted = store.clear_activity()
            return {"ok": True, "action": "clear", "deleted_rows": deleted}
        return {"ok": True, "action": "status", "status": active_tracker.status()}

    registry.register(
        name="learn_from_youtube",
        description="Bir YouTube videosunun başlığını ve altyazı/transkriptini okur; ardından öğrendiklerini `save_learned_skill` ile kalıcı hafızaya kaydedip bilgisayarda uygulamak için kullan.",
        parameters={
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "YouTube video bağlantısı veya 11 karakterlik video ID"},
                "goal": {"type": "string", "default": "", "description": "Videodan özellikle ne öğrenilip uygulanacak"},
                "max_chars": {"type": "integer", "default": 12000},
            },
            "required": ["url"],
        },
        handler=learn_from_youtube,
    )

    registry.register(
        name="learn_from_url",
        description="Bir YouTube videosu veya herhangi bir web sayfası/makale bağlantısını okuyup içerik çıkarır; ardından `save_learned_skill` ile kalıcı hafızaya kaydedilir.",
        parameters={
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "YouTube linki veya web sayfası URL"},
                "goal": {"type": "string", "default": "", "description": "Özellikle ne öğrenilecek veya uygulanacak"},
                "max_chars": {"type": "integer", "default": 12000},
            },
            "required": ["url"],
        },
        handler=learn_from_url,
    )

    registry.register(
        name="save_learned_skill",
        description="Öğrenilen bir bilgiyi, YouTube eğitimini veya tekrarlayan iş akışını Jarvis'in kalıcı yetenek kütüphanesine (SQLite) kaydeder.",
        parameters={
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Yetenek/konu başlığı"},
                "summary": {"type": "string", "description": "Kısa ve net öğrenim özeti"},
                "steps": {"type": "string", "default": "", "description": "Satır satır uygulama adımları"},
                "commands": {"type": "string", "default": "", "description": "Varsa satır satır terminal/PowerShell komutları"},
                "source_type": {"type": "string", "enum": ["youtube", "web", "activity", "manual"], "default": "manual"},
                "source_url": {"type": "string", "default": ""},
                "category": {"type": "string", "default": "genel", "description": "Ör: kodlama, otomasyon, arastirma, tasarim"},
            },
            "required": ["title", "summary"],
        },
        handler=save_learned_skill,
    )

    registry.register(
        name="list_learned_skills",
        description="Jarvis'in daha önce öğrendiği ve kaydettiği yetenekleri listeler veya anahtar kelimeyle arar.",
        parameters={
            "type": "object",
            "properties": {
                "category": {"type": "string", "default": ""},
                "query": {"type": "string", "default": ""},
                "limit": {"type": "integer", "default": 20},
            },
        },
        handler=list_learned_skills,
    )

    registry.register(
        name="mark_skill_used",
        description="Kayıtlı bir öğrenilmiş yetenek bilgisayarda uygulandığında kullanım sayacını artırır.",
        parameters={
            "type": "object",
            "properties": {"skill_id": {"type": "integer"}},
            "required": ["skill_id"],
        },
        handler=mark_skill_used,
    )

    registry.register(
        name="delete_learned_skill",
        description="Kayıtlı bir öğrenilmiş yeteneği siler (onay gerektirir).",
        parameters={
            "type": "object",
            "properties": {"skill_id": {"type": "integer"}},
            "required": ["skill_id"],
        },
        handler=delete_learned_skill,
    )

    registry.register(
        name="get_activity_summary",
        description="Kullanıcının son X saatte bilgisayarda hangi uygulama, kategori ve pencerelerde aktif olduğunu özetler ve kendini geliştirme önerileri üretir.",
        parameters={
            "type": "object",
            "properties": {
                "hours": {"type": "integer", "default": 24, "description": "Geriye dönük saat sayısı"},
            },
        },
        handler=get_activity_summary,
    )

    registry.register(
        name="control_activity_tracker",
        description="Arka plan aktivite takibini kontrol eder: status, pause, resume, start, stop veya clear.",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["status", "pause", "resume", "start", "stop", "clear"], "default": "status"},
            },
        },
        handler=control_activity_tracker,
    )

    return store, active_tracker
