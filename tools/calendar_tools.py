"""Local SQLite calendar, .ics exporter, Google Calendar link helper, and meeting reminders."""

from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

from config import Settings
from core.memory import MemoryStore
from tools.registry import ToolRegistry

logger = logging.getLogger(__name__)


def _parse_datetime(raw: str) -> datetime:
    """Parse flexible date/time formats like '2026-12-20 14:30', '2026-12-20T14:30', '20.12.2026 14:30'."""
    text = raw.strip()
    formats = [
        "%Y-%m-%d %H:%M",
        "%Y-%m-%dT%H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S",
        "%d.%m.%Y %H:%M",
        "%d/%m/%Y %H:%M",
        "%Y-%m-%d",
        "%d.%m.%Y",
    ]
    for fmt in formats:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError(
        f"Tarih/saat formatı anlaşılamadı: '{raw}'. Örnek: '2026-12-20 14:30' veya '20.12.2026 14:30'."
    )


def _ics_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _build_ics_content(event: dict[str, Any]) -> str:
    start_dt = _parse_datetime(event["start_at"])
    end_dt = _parse_datetime(event["end_at"])
    now_stamp = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    uid = f"{event.get('uid') or uuid.uuid4().hex}@jarvis.local"
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//J.A.R.V.I.S.//Personal Assistant//TR",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{now_stamp}",
        f"DTSTART:{start_dt.strftime('%Y%m%dT%H%M%S')}",
        f"DTEND:{end_dt.strftime('%Y%m%dT%H%M%S')}",
        f"SUMMARY:{_ics_escape(event['title'])}",
    ]
    if event.get("location"):
        lines.append(f"LOCATION:{_ics_escape(event['location'])}")
    if event.get("notes"):
        lines.append(f"DESCRIPTION:{_ics_escape(event['notes'])}")
    if event.get("attendees"):
        for person in [p.strip() for p in str(event["attendees"]).split(",") if p.strip()]:
            if "@" in person:
                lines.append(f"ATTENDEE;CN={_ics_escape(person)}:mailto:{person}")
    reminder = int(event.get("reminder_minutes") or 0)
    if reminder > 0:
        lines.extend(
            [
                "BEGIN:VALARM",
                f"TRIGGER:-PT{reminder}M",
                "ACTION:DISPLAY",
                f"DESCRIPTION:{_ics_escape(event['title'])} hatırlatması",
                "END:VALARM",
            ]
        )
    lines.extend(["END:VEVENT", "END:VCALENDAR", ""])
    return "\r\n".join(lines)


def _google_calendar_quick_link(event: dict[str, Any]) -> str:
    start_dt = _parse_datetime(event["start_at"])
    end_dt = _parse_datetime(event["end_at"])
    dates = f"{start_dt.strftime('%Y%m%dT%H%M%S')}/{end_dt.strftime('%Y%m%dT%H%M%S')}"
    params = (
        f"action=TEMPLATE"
        f"&text={quote(event['title'])}"
        f"&dates={dates}"
        f"&details={quote(event.get('notes', ''))}"
        f"&location={quote(event.get('location', ''))}"
    )
    return f"https://calendar.google.com/calendar/render?{params}"


class CalendarStore:
    """SQLite-backed local calendar persisted inside Jarvis's existing MemoryStore DB."""

    def __init__(self, memory: MemoryStore, calendar_dir: Path) -> None:
        self.memory = memory
        self.calendar_dir = calendar_dir
        self.calendar_dir.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _init_schema(self) -> None:
        with self.memory._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS calendar_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    uid TEXT NOT NULL,
                    title TEXT NOT NULL,
                    start_at TEXT NOT NULL,
                    end_at TEXT NOT NULL,
                    location TEXT DEFAULT '',
                    attendees TEXT DEFAULT '',
                    notes TEXT DEFAULT '',
                    reminder_minutes INTEGER DEFAULT 15,
                    ics_path TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_calendar_start ON calendar_events(start_at);
                """
            )

    def create_event(
        self,
        title: str,
        start_at: str,
        duration_minutes: int = 60,
        end_at: str = "",
        location: str = "",
        attendees: str = "",
        notes: str = "",
        reminder_minutes: int = 15,
        export_ics: bool = True,
        ics_output_path: str = "",
    ) -> dict[str, Any]:
        start_dt = _parse_datetime(start_at)
        end_dt = _parse_datetime(end_at) if end_at.strip() else (start_dt + timedelta(minutes=max(5, duration_minutes)))
        if end_dt <= start_dt:
            end_dt = start_dt + timedelta(minutes=max(15, duration_minutes))

        uid = uuid.uuid4().hex
        event: dict[str, Any] = {
            "uid": uid,
            "title": title.strip(),
            "start_at": start_dt.strftime("%Y-%m-%d %H:%M"),
            "end_at": end_dt.strftime("%Y-%m-%d %H:%M"),
            "location": location.strip(),
            "attendees": attendees.strip(),
            "notes": notes.strip(),
            "reminder_minutes": max(0, int(reminder_minutes)),
        }

        ics_path_str = ""
        if export_ics:
            ics_path = self.export_ics(event, output_path=ics_output_path)
            ics_path_str = str(ics_path)

        with self.memory._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO calendar_events
                    (uid, title, start_at, end_at, location, attendees, notes, reminder_minutes, ics_path, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    uid,
                    event["title"],
                    event["start_at"],
                    event["end_at"],
                    event["location"],
                    event["attendees"],
                    event["notes"],
                    event["reminder_minutes"],
                    ics_path_str,
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
            event["id"] = int(cur.lastrowid)

        event["ics_path"] = ics_path_str
        event["google_calendar_url"] = _google_calendar_quick_link(event)
        return event

    def export_ics(self, event: dict[str, Any], output_path: str = "") -> Path:
        slug = re.sub(r"[^a-zA-Z0-9çğıöşüÇĞIÖŞÜ_\-]+", "_", event["title"]).strip("_")[:40] or "toplanti"
        start_tag = _parse_datetime(event["start_at"]).strftime("%Y%m%d_%H%M")
        filename = f"{slug}_{start_tag}.ics"
        if output_path.strip():
            raw = Path(output_path.strip()).expanduser()
            target = (raw / filename) if (raw.exists() and raw.is_dir()) else raw
            if target.suffix.lower() != ".ics":
                target = target.with_suffix(".ics")
        else:
            target = self.calendar_dir / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_build_ics_content(event), encoding="utf-8")
        return target.resolve()

    def list_events(self, date_from: str = "", date_to: str = "", limit: int = 30) -> list[dict[str, Any]]:
        query = "SELECT * FROM calendar_events WHERE 1=1"
        params: list[Any] = []
        if date_from.strip():
            dt_from = _parse_datetime(date_from).strftime("%Y-%m-%d %H:%M")
            query += " AND start_at >= ?"
            params.append(dt_from)
        if date_to.strip():
            raw_to = date_to.strip()
            if len(raw_to) <= 10:
                dt_to = _parse_datetime(raw_to).strftime("%Y-%m-%d") + " 23:59"
            else:
                dt_to = _parse_datetime(raw_to).strftime("%Y-%m-%d %H:%M")
            query += " AND start_at <= ?"
            params.append(dt_to)
        query += " ORDER BY start_at ASC LIMIT ?"
        params.append(max(1, min(limit, 100)))

        with self.memory._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]

    def get_event(self, event_id: int) -> dict[str, Any] | None:
        with self.memory._connect() as conn:
            row = conn.execute("SELECT * FROM calendar_events WHERE id = ?", (event_id,)).fetchone()
        return dict(row) if row else None

    def update_event(self, event_id: int, **fields: Any) -> dict[str, Any] | None:
        current = self.get_event(event_id)
        if not current:
            return None
        allowed = {"title", "start_at", "end_at", "location", "attendees", "notes", "reminder_minutes"}
        updates: dict[str, Any] = {}
        for k, v in fields.items():
            if k in allowed and v is not None and (v != "" or k in {"location", "attendees", "notes"}):
                if k in {"start_at", "end_at"}:
                    updates[k] = _parse_datetime(str(v)).strftime("%Y-%m-%d %H:%M")
                else:
                    updates[k] = v
        if not updates:
            return current

        set_clause = ", ".join(f"{k} = ?" for k in updates)
        with self.memory._connect() as conn:
            conn.execute(
                f"UPDATE calendar_events SET {set_clause} WHERE id = ?",
                [*updates.values(), event_id],
            )
        return self.get_event(event_id)

    def delete_event(self, event_id: int) -> bool:
        with self.memory._connect() as conn:
            cur = conn.execute("DELETE FROM calendar_events WHERE id = ?", (event_id,))
            return cur.rowcount > 0


def register_calendar_tools(
    registry: ToolRegistry,
    settings: Settings,
    memory: MemoryStore,
    scheduler: Any = None,
) -> CalendarStore:
    """Register meeting/calendar tools backed by SQLite + .ics export + optional reminders."""
    cal_dir = settings.data_dir / "calendar"
    store = CalendarStore(memory=memory, calendar_dir=cal_dir)

    def _schedule_reminder(event: dict[str, Any]) -> bool:
        if scheduler is None:
            return False
        reminder_min = int(event.get("reminder_minutes") or 0)
        if reminder_min <= 0:
            return False
        try:
            start_dt = _parse_datetime(event["start_at"])
            remind_at = start_dt - timedelta(minutes=reminder_min)
            delay_min = int((remind_at - datetime.now()).total_seconds() // 60)
            if delay_min < 1:
                return False
            scheduler.spawn_delayed_reminder(
                title=f"Toplantı Hatırlatması: {event['title']}",
                prompt=(
                    f"Kullanıcıya şu toplantıyı kısa ve net hatırlat: '{event['title']}' "
                    f"Tarih/Saat: {event['start_at']} | Konum/Link: {event.get('location') or 'Belirtilmedi'} | "
                    f"Notlar: {event.get('notes') or '-'}"
                ),
                delay_minutes=delay_min,
            )
            return True
        except Exception as exc:
            logger.debug("Toplantı hatırlatıcısı ayarlanamadı: %s", exc)
            return False

    def create_calendar_event(
        title: str,
        start_at: str,
        duration_minutes: int = 60,
        end_at: str = "",
        location: str = "",
        attendees: str = "",
        notes: str = "",
        reminder_minutes: int | None = None,
        ics_output_path: str = "",
    ) -> dict[str, Any]:
        eff_reminder = (
            reminder_minutes if reminder_minutes is not None else getattr(settings, "calendar_reminder_minutes", 15)
        )
        event = store.create_event(
            title=title,
            start_at=start_at,
            duration_minutes=duration_minutes,
            end_at=end_at,
            location=location,
            attendees=attendees,
            notes=notes,
            reminder_minutes=eff_reminder,
            export_ics=True,
            ics_output_path=ics_output_path,
        )
        reminder_set = _schedule_reminder(event)
        event["reminder_scheduled"] = reminder_set
        return {"ok": True, "event": event, "send_file": event.get("ics_path", "")}

    def list_calendar_events(date_from: str = "", date_to: str = "", limit: int = 20) -> dict[str, Any]:
        if not date_from.strip() and not date_to.strip():
            date_from = datetime.now().strftime("%Y-%m-%d 00:00")
        events = store.list_events(date_from=date_from, date_to=date_to, limit=limit)
        return {"ok": True, "events": events, "count": len(events)}

    def update_calendar_event(
        event_id: int,
        title: str = "",
        start_at: str = "",
        end_at: str = "",
        location: str = "",
        attendees: str = "",
        notes: str = "",
    ) -> dict[str, Any]:
        kwargs: dict[str, Any] = {}
        if title:
            kwargs["title"] = title
        if start_at:
            kwargs["start_at"] = start_at
        if end_at:
            kwargs["end_at"] = end_at
        if location:
            kwargs["location"] = location
        if attendees:
            kwargs["attendees"] = attendees
        if notes:
            kwargs["notes"] = notes
        updated = store.update_event(event_id, **kwargs)
        if not updated:
            return {"ok": False, "error": f"Toplantı bulunamadı: #{event_id}"}
        return {"ok": True, "event": updated}

    def delete_calendar_event(event_id: int) -> dict[str, Any]:
        deleted = store.delete_event(event_id)
        return {"ok": deleted, "event_id": event_id}

    def export_calendar_event_ics(event_id: int, output_path: str = "") -> dict[str, Any]:
        event = store.get_event(event_id)
        if not event:
            return {"ok": False, "error": f"Toplantı bulunamadı: #{event_id}"}
        path = store.export_ics(event, output_path=output_path)
        return {"ok": True, "ics_path": str(path), "send_file": str(path)}

    registry.register(
        name="create_calendar_event",
        description="Takvime yeni toplantı/etkinlik ekler, .ics takvim dosyası üretir, Google Takvim hızlı ekleme linki verir ve otomatik hatırlatıcı kurar.",
        parameters={
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Toplantı veya etkinlik başlığı"},
                "start_at": {"type": "string", "description": "Başlangıç tarih ve saati (ör. '2026-12-20 14:30')"},
                "duration_minutes": {"type": "integer", "default": 60, "description": "Süre (dakika)"},
                "end_at": {"type": "string", "default": "", "description": "Opsiyonel bitiş tarih/saati"},
                "location": {"type": "string", "default": "", "description": "Yer veya toplantı linki"},
                "attendees": {"type": "string", "default": "", "description": "Virgülle ayrılmış katılımcı ad/e-postaları"},
                "notes": {"type": "string", "default": "", "description": "Toplantı gündemi / notlar"},
                "reminder_minutes": {"type": "integer", "description": "Toplantıdan kaç dk önce hatırlatılsın"},
                "ics_output_path": {"type": "string", "default": "", "description": "İsteğe bağlı .ics kayıt yolu"},
            },
            "required": ["title", "start_at"],
        },
        handler=create_calendar_event,
    )

    registry.register(
        name="list_calendar_events",
        description="Takvimdeki yaklaşan veya belirtilen tarih aralığındaki toplantı/etkinlikleri listeler.",
        parameters={
            "type": "object",
            "properties": {
                "date_from": {"type": "string", "default": "", "description": "Başlangıç tarihi (ör. '2026-12-18')"},
                "date_to": {"type": "string", "default": "", "description": "Bitiş tarihi (ör. '2026-12-25')"},
                "limit": {"type": "integer", "default": 20},
            },
        },
        handler=list_calendar_events,
    )

    registry.register(
        name="update_calendar_event",
        description="Var olan bir toplantının tarihini, saatini, başlığını, konumunu veya notlarını günceller.",
        parameters={
            "type": "object",
            "properties": {
                "event_id": {"type": "integer"},
                "title": {"type": "string", "default": ""},
                "start_at": {"type": "string", "default": ""},
                "end_at": {"type": "string", "default": ""},
                "location": {"type": "string", "default": ""},
                "attendees": {"type": "string", "default": ""},
                "notes": {"type": "string", "default": ""},
            },
            "required": ["event_id"],
        },
        handler=update_calendar_event,
    )

    registry.register(
        name="delete_calendar_event",
        description="Belirtilen event_id'ye sahip toplantıyı takvimden siler (onay gerektirir).",
        parameters={
            "type": "object",
            "properties": {
                "event_id": {"type": "integer"},
            },
            "required": ["event_id"],
        },
        handler=delete_calendar_event,
    )

    registry.register(
        name="export_calendar_event_ics",
        description="Kayıtlı bir toplantıyı Outlook / Google Takvim / Apple Takvim ile açılabilir .ics dosyası olarak kaydeder.",
        parameters={
            "type": "object",
            "properties": {
                "event_id": {"type": "integer"},
                "output_path": {"type": "string", "default": ""},
            },
            "required": ["event_id"],
        },
        handler=export_calendar_event_ics,
    )

    return store
