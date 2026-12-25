"""X (Twitter) posting, draft queue, and recurring daily automation manager."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

from config import Settings
from core.memory import MemoryStore
from tools.registry import ToolRegistry

logger = logging.getLogger(__name__)


def _default_posting_times(tweets_per_day: int) -> list[str]:
    """Spread N daily tweets evenly across active daytime hours (09:00–21:00)."""
    count = max(1, min(tweets_per_day, 12))
    presets: dict[int, list[str]] = {
        1: ["12:00"],
        2: ["10:00", "18:00"],
        3: ["09:30", "14:00", "19:30"],
        4: ["09:00", "13:00", "17:00", "21:00"],
        5: ["09:00", "12:00", "15:00", "18:00", "21:00"],
    }
    if count in presets:
        return presets[count]
    step = (21 * 60 - 9 * 60) // max(1, count - 1)
    return [f"{(9 * 60 + i * step) // 60:02d}:{(9 * 60 + i * step) % 60:02d}" for i in range(count)]


class TwitterAutomationStore:
    """SQLite storage for X/Twitter automation rules and tweet queue/history."""

    def __init__(self, memory: MemoryStore, settings: Settings) -> None:
        self.memory = memory
        self.settings = settings
        self._init_schema()

    def _init_schema(self) -> None:
        with self.memory._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS twitter_automations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    topic TEXT NOT NULL,
                    style TEXT DEFAULT 'bilgilendirici ve akıcı',
                    language TEXT DEFAULT 'tr',
                    hashtags TEXT DEFAULT '',
                    tweets_per_day INTEGER NOT NULL DEFAULT 1,
                    posting_times_json TEXT NOT NULL,
                    auto_post INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'active',
                    task_ids_json TEXT DEFAULT '[]',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS tweet_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    automation_id INTEGER,
                    content TEXT NOT NULL,
                    status TEXT NOT NULL, -- 'draft' | 'posted' | 'failed'
                    tweet_id TEXT DEFAULT '',
                    error TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )

    def has_api_credentials(self) -> bool:
        return bool(
            getattr(self.settings, "twitter_api_key", "")
            and getattr(self.settings, "twitter_api_secret", "")
            and getattr(self.settings, "twitter_access_token", "")
            and getattr(self.settings, "twitter_access_token_secret", "")
        )

    def log_tweet(
        self,
        content: str,
        status: str,
        automation_id: int | None = None,
        tweet_id: str = "",
        error: str = "",
    ) -> int:
        with self.memory._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO tweet_log (automation_id, content, status, tweet_id, error, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    automation_id,
                    content.strip(),
                    status,
                    tweet_id,
                    error,
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
            return int(cur.lastrowid)

    def post_live_tweet(self, text: str, automation_id: int | None = None) -> dict[str, Any]:
        """Publish a tweet via X API v2 (tweepy) or save as draft if credentials are absent."""
        clean_text = text.strip()
        if not clean_text:
            return {"ok": False, "error": "Tweet metni boş olamaz."}
        if len(clean_text) > 280:
            clean_text = clean_text[:277] + "..."

        if not self.has_api_credentials():
            draft_id = self.log_tweet(clean_text, status="draft", automation_id=automation_id)
            return {
                "ok": True,
                "mode": "draft",
                "draft_id": draft_id,
                "content": clean_text,
                "message": (
                    "X (Twitter) API anahtarları `.env` dosyasında tanımlı olmadığı için tweet taslak "
                    "kuyruğuna kaydedildi. Canlı paylaşım için TWITTER_API_KEY, TWITTER_API_SECRET, "
                    "TWITTER_ACCESS_TOKEN ve TWITTER_ACCESS_TOKEN_SECRET değerlerini ekleyin."
                ),
            }

        try:
            import tweepy
        except ImportError:
            draft_id = self.log_tweet(clean_text, status="draft", automation_id=automation_id, error="tweepy eksik")
            return {
                "ok": False,
                "mode": "draft",
                "draft_id": draft_id,
                "error": "Canlı tweet atmak için `pip install tweepy` kurulmalıdır. İçerik taslak olarak kaydedildi.",
            }

        try:
            client = tweepy.Client(
                consumer_key=self.settings.twitter_api_key,
                consumer_secret=self.settings.twitter_api_secret,
                access_token=self.settings.twitter_access_token,
                access_token_secret=self.settings.twitter_access_token_secret,
            )
            resp = client.create_tweet(text=clean_text)
            tweet_id = str(resp.data.get("id", "")) if resp and resp.data else ""
            self.log_tweet(clean_text, status="posted", automation_id=automation_id, tweet_id=tweet_id)
            return {
                "ok": True,
                "mode": "live",
                "tweet_id": tweet_id,
                "content": clean_text,
                "url": f"https://x.com/i/web/status/{tweet_id}" if tweet_id else "",
            }
        except Exception as exc:
            self.log_tweet(clean_text, status="failed", automation_id=automation_id, error=str(exc))
            return {"ok": False, "error": f"X API hatası: {exc}"}

    def create_automation(
        self,
        name: str,
        topic: str,
        tweets_per_day: int = 1,
        posting_times: list[str] | None = None,
        style: str = "bilgilendirici ve akıcı",
        language: str = "tr",
        hashtags: str = "",
        auto_post: bool = False,
    ) -> dict[str, Any]:
        times = posting_times or _default_posting_times(tweets_per_day)
        clean_times: list[str] = []
        for t in times:
            parts = t.strip().split(":")
            if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                hh, mm = max(0, min(23, int(parts[0]))), max(0, min(59, int(parts[1])))
                clean_times.append(f"{hh:02d}:{mm:02d}")
        if not clean_times:
            clean_times = _default_posting_times(tweets_per_day)

        with self.memory._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO twitter_automations
                    (name, topic, style, language, hashtags, tweets_per_day, posting_times_json, auto_post, status, task_ids_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', '[]', ?)
                """,
                (
                    name.strip(),
                    topic.strip(),
                    style.strip(),
                    language.strip(),
                    hashtags.strip(),
                    len(clean_times),
                    json.dumps(clean_times),
                    1 if auto_post else 0,
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
            auto_id = int(cur.lastrowid)

        return {
            "id": auto_id,
            "name": name.strip(),
            "topic": topic.strip(),
            "style": style.strip(),
            "language": language.strip(),
            "hashtags": hashtags.strip(),
            "tweets_per_day": len(clean_times),
            "posting_times": clean_times,
            "auto_post": bool(auto_post),
            "status": "active",
            "task_ids": [],
        }

    def set_task_ids(self, automation_id: int, task_ids: list[int]) -> None:
        with self.memory._connect() as conn:
            conn.execute(
                "UPDATE twitter_automations SET task_ids_json = ? WHERE id = ?",
                (json.dumps(task_ids), automation_id),
            )

    def list_automations(self) -> list[dict[str, Any]]:
        with self.memory._connect() as conn:
            rows = conn.execute("SELECT * FROM twitter_automations ORDER BY id DESC").fetchall()
        items: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["posting_times"] = json.loads(d.pop("posting_times_json", "[]") or "[]")
            d["task_ids"] = json.loads(d.pop("task_ids_json", "[]") or "[]")
            d["auto_post"] = bool(d["auto_post"])
            items.append(d)
        return items

    def get_automation(self, automation_id: int) -> dict[str, Any] | None:
        for item in self.list_automations():
            if item["id"] == automation_id:
                return item
        return None

    def delete_automation(self, automation_id: int) -> dict[str, Any] | None:
        existing = self.get_automation(automation_id)
        if not existing:
            return None
        with self.memory._connect() as conn:
            conn.execute("DELETE FROM twitter_automations WHERE id = ?", (automation_id,))
        return existing

    def list_tweet_log(self, limit: int = 20, status: str = "") -> list[dict[str, Any]]:
        query = "SELECT * FROM tweet_log"
        params: list[Any] = []
        if status.strip():
            query += " WHERE status = ?"
            params.append(status.strip())
        query += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, min(limit, 100)))
        with self.memory._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]


def register_twitter_tools(
    registry: ToolRegistry,
    settings: Settings,
    memory: MemoryStore,
    scheduler: Any = None,
) -> TwitterAutomationStore:
    """Register X/Twitter posting, draft queue, and recurring daily automation tools."""
    store = TwitterAutomationStore(memory=memory, settings=settings)

    def post_tweet(text: str, automation_id: int | None = None) -> dict[str, Any]:
        return store.post_live_tweet(text=text, automation_id=automation_id)

    def create_twitter_automation(
        name: str,
        topic: str,
        tweets_per_day: int = 1,
        posting_times: list[str] | None = None,
        style: str = "bilgilendirici ve akıcı",
        language: str = "tr",
        hashtags: str = "",
        auto_post: bool = False,
        _context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        auto = store.create_automation(
            name=name,
            topic=topic,
            tweets_per_day=tweets_per_day,
            posting_times=posting_times,
            style=style,
            language=language,
            hashtags=hashtags,
            auto_post=auto_post,
        )
        task_ids: list[int] = []
        chat_id = (_context or {}).get("chat_id")
        if scheduler is not None:
            for hhmm in auto["posting_times"]:
                hh, mm = hhmm.split(":")
                cron_expr = f"{int(mm)} {int(hh)} * * *"
                prompt = (
                    f"[TWITTER OTOMASYON #{auto['id']} - {auto['name']}]\n"
                    f"Konu: {auto['topic']}\n"
                    f"Üslup: {auto['style']} | Dil: {auto['language']}\n"
                    f"Hashtag: {auto['hashtags'] or '(uygun 1-2 etiket)'}\n"
                    f"280 karakteri geçmeyen, özgün ve kaliteli bir tweet hazırla ve "
                    f"`post_tweet(text=..., automation_id={auto['id']})` aracını çağır. "
                    f"{'API anahtarları hazırsa doğrudan paylaş.' if auto_post else 'Taslak olarak kuyruğa kaydet.'}"
                )
                task_id = memory.create_task(
                    title=f"Tweet: {auto['name']} ({hhmm})",
                    prompt=prompt,
                    schedule_type="cron",
                    schedule_expr=cron_expr,
                    chat_id=chat_id or getattr(scheduler, "default_chat_id", None),
                    status="pending",
                )
                scheduler._add_cron_job(task_id, cron_expr)
                task_ids.append(task_id)
            store.set_task_ids(auto["id"], task_ids)
            auto["task_ids"] = task_ids

        return {
            "ok": True,
            "automation": auto,
            "live_api_configured": store.has_api_credentials(),
            "message": (
                f"'{auto['name']}' otomasyonu oluşturuldu: günde {auto['tweets_per_day']} kez "
                f"({', '.join(auto['posting_times'])}) çalışacak."
            ),
        }

    def list_twitter_automations() -> dict[str, Any]:
        items = store.list_automations()
        return {
            "ok": True,
            "automations": items,
            "count": len(items),
            "live_api_configured": store.has_api_credentials(),
        }

    def delete_twitter_automation(automation_id: int) -> dict[str, Any]:
        removed = store.delete_automation(automation_id)
        if not removed:
            return {"ok": False, "error": f"Otomasyon bulunamadı: #{automation_id}"}
        if scheduler is not None:
            for tid in removed.get("task_ids", []):
                job_id = f"jarvis_task_{tid}"
                if scheduler.scheduler.get_job(job_id):
                    scheduler.scheduler.remove_job(job_id)
                memory.delete_task(tid)
        return {"ok": True, "deleted_id": automation_id, "removed_tasks": removed.get("task_ids", [])}

    def get_tweet_queue(limit: int = 20, status: str = "") -> dict[str, Any]:
        logs = store.list_tweet_log(limit=limit, status=status)
        return {"ok": True, "tweets": logs, "count": len(logs)}

    registry.register(
        name="post_tweet",
        description="X (Twitter) üzerinde tweet paylaşır; API anahtarları tanımlı değilse taslak kuyruğuna kaydeder.",
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Tweet metni (maks. 280 karakter)"},
                "automation_id": {"type": "integer", "description": "Varsa bağlı otomasyon kimliği"},
            },
            "required": ["text"],
        },
        handler=post_tweet,
    )

    registry.register(
        name="create_twitter_automation",
        description="Günlük belirli sayıda ve saatte otomatik tweet üretip paylaşan (veya taslağa ekleyen) tekrarlayan X/Twitter otomasyonu oluşturur.",
        parameters={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Otomasyon adı (ör. 'Yapay Zeka Haberleri')"},
                "topic": {"type": "string", "description": "Tweetlerin odaklanacağı konu"},
                "tweets_per_day": {"type": "integer", "default": 1, "description": "Günde kaç tweet atılsın"},
                "posting_times": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Opsiyonel saat listesi (ör. ['09:30', '14:00', '19:30'])",
                },
                "style": {"type": "string", "default": "bilgilendirici ve akıcı"},
                "language": {"type": "string", "default": "tr"},
                "hashtags": {"type": "string", "default": ""},
                "auto_post": {
                    "type": "boolean",
                    "default": False,
                    "description": "True ise API anahtarıyla doğrudan paylaş, False ise taslak kuyruğuna ekle",
                },
            },
            "required": ["name", "topic"],
        },
        handler=create_twitter_automation,
        accepts_context=True,
    )

    registry.register(
        name="list_twitter_automations",
        description="Kayıtlı tüm X (Twitter) günlük otomasyonlarını listeler.",
        parameters={"type": "object", "properties": {}},
        handler=list_twitter_automations,
    )

    registry.register(
        name="delete_twitter_automation",
        description="Verilen automation_id'ye sahip Twitter otomasyonunu ve bağlı zamanlanmış görevleri siler (onay gerektirir).",
        parameters={
            "type": "object",
            "properties": {
                "automation_id": {"type": "integer"},
            },
            "required": ["automation_id"],
        },
        handler=delete_twitter_automation,
    )

    registry.register(
        name="get_tweet_queue",
        description="Taslak, paylaşılan veya başarısız tweet kayıtlarını listeler.",
        parameters={
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "default": 20},
                "status": {"type": "string", "default": "", "description": "Filtre: draft | posted | failed"},
            },
        },
        handler=get_tweet_queue,
    )

    def create_tweet_thread(text: str, max_tweets: int = 8) -> dict[str, Any]:
        """Split a long post into clean numbered <=280-char tweets and check similarity against recent logs."""
        words = text.strip().split()
        if not words:
            return {"ok": False, "error": "Metin boş olamaz."}
        chunks: list[str] = []
        current = ""
        for w in words:
            candidate = f"{current} {w}".strip()
            if len(candidate) <= 268:
                current = candidate
            else:
                chunks.append(current)
                current = w
        if current:
            chunks.append(current)
        chunks = chunks[: max(1, min(int(max_tweets), 15))]
        total = len(chunks)
        thread = [f"{i + 1}/{total} {c}" if total > 1 else c for i, c in enumerate(chunks)]

        # Duplicate similarity check against recent tweets
        new_tokens = set(text.lower().split())
        similar_warning = False
        best_sim = 0.0
        with store.memory._connect() as conn:
            rows = conn.execute("SELECT content FROM tweet_log ORDER BY id DESC LIMIT 20").fetchall()
        for r in rows:
            old_tokens = set(str(r["content"]).lower().split())
            if new_tokens and old_tokens:
                sim = len(new_tokens & old_tokens) / max(1, len(new_tokens | old_tokens))
                best_sim = max(best_sim, sim)
                if sim >= 0.72:
                    similar_warning = True

        saved_ids = [store.log_tweet(t, status="draft") for t in thread]
        return {
            "ok": True,
            "tweet_count": total,
            "thread": thread,
            "draft_ids": saved_ids,
            "duplicate_warning": similar_warning,
            "max_similarity": round(best_sim, 3),
        }

    registry.register(
        name="create_tweet_thread",
        description=(
            "Uzun bir metni 280 karakter sınırına uygun numaralı X (Twitter) zincir tweet (thread) "
            "taslağına böler, son tweetlerle benzerlik/tekrar kontrolü yapıp taslak kuyruğuna kaydeder."
        ),
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Zincire bölünecek uzun içerik."},
                "max_tweets": {"type": "integer", "default": 8},
            },
            "required": ["text"],
        },
        handler=create_tweet_thread,
    )

    return store
