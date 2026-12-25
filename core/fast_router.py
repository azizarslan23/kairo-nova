"""Ultra-fast deterministic local command router (<50ms, 0 API latency) for obvious shortcuts."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from config import Settings
from tools.registry import ToolRegistry


@dataclass
class FastRouteResult:
    matched: bool
    reply: str = ""
    attachments: list[Path] = field(default_factory=list)


_EXACT_MEDIA_MAP: dict[str, tuple[str, dict[str, Any], str]] = {
    "sesi aç": ("media_and_volume", {"action": "volume_up", "steps": 4}, "Ses seviyesi artırıldı, efendim."),
    "ses aç": ("media_and_volume", {"action": "volume_up", "steps": 4}, "Ses seviyesi artırıldı, efendim."),
    "sesi artır": ("media_and_volume", {"action": "volume_up", "steps": 4}, "Ses seviyesi artırıldı, efendim."),
    "sesi kıs": ("media_and_volume", {"action": "volume_down", "steps": 4}, "Ses seviyesi düşürüldü, efendim."),
    "ses kıs": ("media_and_volume", {"action": "volume_down", "steps": 4}, "Ses seviyesi düşürüldü, efendim."),
    "sesi azalt": ("media_and_volume", {"action": "volume_down", "steps": 4}, "Ses seviyesi düşürüldü, efendim."),
    "sesi kapat": ("media_and_volume", {"action": "mute"}, "Ses susturuldu / açıldı, efendim."),
    "sesi sustur": ("media_and_volume", {"action": "mute"}, "Ses susturuldu / açıldı, efendim."),
    "sessize al": ("media_and_volume", {"action": "mute"}, "Ses susturuldu / açıldı, efendim."),
    "müziği durdur": ("media_and_volume", {"action": "play_pause"}, "Medya oynatma durumu değiştirildi, efendim."),
    "müziği duraklat": ("media_and_volume", {"action": "play_pause"}, "Medya oynatma durumu değiştirildi, efendim."),
    "müziği başlat": ("media_and_volume", {"action": "play_pause"}, "Medya oynatma durumu değiştirildi, efendim."),
    "devam et": ("media_and_volume", {"action": "play_pause"}, "Medya oynatma durumu değiştirildi, efendim."),
    "sonraki şarkı": ("media_and_volume", {"action": "next_track"}, "Sonraki parçaya geçildi, efendim."),
    "önceki şarkı": ("media_and_volume", {"action": "prev_track"}, "Önceki parçaya geçildi, efendim."),
    "tarayıcıyı kapat": ("browser_close", {}, "Tarayıcı oturumu kapatıldı ve RAM serbest bırakıldı, efendim."),
}

# Zero-LLM quick navigation/scroll/virtual-desktop commands (Computer-Use-Agent / Opensky / Windows-Use)
_QUICK_HOTKEY_MAP: dict[str, tuple[tuple[str, ...], str]] = {
    "yeni sekme": (("ctrl", "t"), "Yeni sekme açıldı."),
    "new tab": (("ctrl", "t"), "Yeni sekme açıldı."),
    "sekmeyi kapat": (("ctrl", "w"), "Aktif sekme kapatıldı."),
    "geri git": (("alt", "left"), "Önceki sayfaya dönüldü."),
    "go back": (("alt", "left"), "Önceki sayfaya dönüldü."),
    "ileri git": (("alt", "right"), "Sonraki sayfaya geçildi."),
    "go forward": (("alt", "right"), "Sonraki sayfaya geçildi."),
    "sayfayı yenile": (("ctrl", "r"), "Sayfa yenilendi."),
    "yenile": (("ctrl", "r"), "Sayfa yenilendi."),
    "reload page": (("ctrl", "r"), "Sayfa yenilendi."),
    "sayfa aşağı": (("pagedown",), "Sayfa aşağı kaydırıldı."),
    "page down": (("pagedown",), "Sayfa aşağı kaydırıldı."),
    "sayfa yukarı": (("pageup",), "Sayfa yukarı kaydırıldı."),
    "page up": (("pageup",), "Sayfa yukarı kaydırıldı."),
    "yeni masaüstü": (("win", "ctrl", "d"), "Yeni sanal masaüstü oluşturuldu."),
    "sonraki masaüstü": (("win", "ctrl", "right"), "Sonraki sanal masaüstüne geçildi."),
    "önceki masaüstü": (("win", "ctrl", "left"), "Önceki sanal masaüstüne geçildi."),
}


async def try_fast_route(text: str, registry: ToolRegistry, settings: Settings) -> FastRouteResult:
    """Handle unmistakable short hardware/shortcut commands without waiting for an LLM round-trip."""
    cleaned = " ".join(text.strip().lower().strip(".!?,").split())
    if not cleaned or len(cleaned.split()) > 5:
        return FastRouteResult(False)

    # Local-first instant stop (Opensky / Stormrider style)
    if cleaned in {"dur", "stop", "iptal", "acil dur"}:
        if "vega_emergency_stop" in registry.list_names():
            await registry.execute("vega_emergency_stop", {"action": "stop", "reason": "Sesli/metin dur komutu"})
        return FastRouteResult(True, reply="Tüm aktif işlemler durduruldu, efendim.")

    # Zero-LLM quick scroll/browser/virtual-desktop hotkeys (Computer-Use-Agent / Windows-Use)
    if cleaned in _QUICK_HOTKEY_MAP:
        keys, reply = _QUICK_HOTKEY_MAP[cleaned]
        try:
            import pyautogui

            pyautogui.hotkey(*keys)
            return FastRouteResult(True, reply=reply)
        except Exception:
            pass

    if cleaned in {"aşağı kaydır", "scroll down"}:
        try:
            import pyautogui

            pyautogui.scroll(-520)
            return FastRouteResult(True, reply="Aşağı kaydırıldı.")
        except Exception:
            pass

    if cleaned in {"yukarı kaydır", "scroll up"}:
        try:
            import pyautogui

            pyautogui.scroll(520)
            return FastRouteResult(True, reply="Yukarı kaydırıldı.")
        except Exception:
            pass

    if cleaned in {"sağlık kontrolü", "sistem sağlığı", "health check"}:
        if "kairo_health_check" in registry.list_names():
            h = await registry.execute("kairo_health_check", {})
            ok_pkgs = sum(1 for v in (h.get("packages") or {}).values() if v)
            tot_pkgs = len(h.get("packages") or {})
            return FastRouteResult(
                True,
                reply=(
                    f"K.A.I.R.O. Sağlık Kontrolü:\n"
                    f"- Python: {h.get('python')} | Araç Sayısı: {h.get('tool_count')}\n"
                    f"- Paketler: {ok_pkgs}/{tot_pkgs} hazır | Chrome CDP (9222): {'Açık' if h.get('chrome_cdp_9222') else 'Kapalı'}"
                ),
            )

    if cleaned in _EXACT_MEDIA_MAP:
        tool_name, args, reply = _EXACT_MEDIA_MAP[cleaned]
        res = await registry.execute(tool_name, args)
        if res.get("ok"):
            return FastRouteResult(True, reply=reply)

    if cleaned in {"ekran görüntüsü al", "ekran görüntüsü", "ss al", "screenshot al"}:
        res = await registry.execute("take_screenshot", {})
        img = res.get("image_path")
        attachments = [Path(img)] if img and Path(img).exists() else []
        return FastRouteResult(True, reply="Ekran görüntüsü alındı, efendim.", attachments=attachments)

    if cleaned in {"otonom modu aç", "otonom mod aç", "otonom moda geç"}:
        settings.autonomous_mode = True
        return FastRouteResult(True, reply="Otonom mod açıldı, efendim. Kritik işlemler onay beklemeden yürütülecek.")

    if cleaned in {"otonom modu kapat", "güvenli moda geç", "güvenli modu aç"}:
        settings.autonomous_mode = False
        return FastRouteResult(True, reply="Güvenli onay modu aktif edildi, efendim.")

    if cleaned in {"toplantılarım", "toplantıları göster", "takvimi göster", "bugünkü toplantılar"}:
        res = await registry.execute("list_calendar_events", {})
        events = res.get("events", [])
        if not events:
            return FastRouteResult(True, reply="Yaklaşan kayıtlı bir toplantınız bulunmuyor, efendim.")
        lines = [f"- #{e['id']} | {e['start_at']} — {e['title']}" + (f" ({e['location']})" if e.get("location") else "") for e in events[:10]]
        return FastRouteResult(True, reply="Yaklaşan toplantılarınız:\n" + "\n".join(lines))

    if cleaned in {"twitter otomasyonları", "otomasyonları listele", "tweet otomasyonları"}:
        res = await registry.execute("list_twitter_automations", {})
        autos = res.get("automations", [])
        if not autos:
            return FastRouteResult(True, reply="Kayıtlı aktif Twitter otomasyonu bulunmuyor, efendim.")
        lines = [f"- #{a['id']} | {a['name']} — günde {a['tweets_per_day']} tweet ({', '.join(a['posting_times'])})" for a in autos]
        return FastRouteResult(True, reply="Twitter otomasyonlarınız:\n" + "\n".join(lines))

    if cleaned in {"öğrendiklerim", "yeteneklerim", "öğrenilen yetenekler"}:
        res = await registry.execute("list_learned_skills", {"limit": 10})
        skills = res.get("skills", [])
        if not skills:
            return FastRouteResult(True, reply="Henüz kayıtlı öğrenilmiş bir yeteneğim yok, efendim. Bir YouTube linki paylaşarak öğretebilirsiniz.")
        lines = [f"- #{s['id']} | {s['title']} ({s['category']}, {s['source_type']})" for s in skills]
        return FastRouteResult(True, reply="Öğrendiğim yetenekler:\n" + "\n".join(lines))

    if cleaned in {"aktivite özeti", "nerelerde aktiftim", "aktivite raporu"}:
        res = await registry.execute("get_activity_summary", {"hours": 24})
        cats = res.get("categories", [])
        if not cats:
            return FastRouteResult(True, reply="Son 24 saatte kayıtlı aktivite verisi henüz oluşmadı, efendim.")
        lines = [f"- {c['category']}: {c['minutes']} dk (%{c['share_percent']})" for c in cats[:5]]
        tip = res.get("suggestions", [""])[0]
        return FastRouteResult(True, reply=f"Son 24 saat ({res.get('total_minutes', 0)} dk):\n" + "\n".join(lines) + (f"\n\nÖneri: {tip}" if tip else ""))

    if cleaned in {"takibi duraklat", "aktivite takibini durdur"}:
        await registry.execute("control_activity_tracker", {"action": "pause"})
        return FastRouteResult(True, reply="Arka plan aktivite takibi duraklatıldı, efendim.")

    if cleaned in {"takibi başlat", "takibe devam et", "aktivite takibini aç"}:
        await registry.execute("control_activity_tracker", {"action": "resume"})
        return FastRouteResult(True, reply="Arka plan aktivite takibi yeniden başlatıldı, efendim.")

    if cleaned in {"günlük brifing", "brifing ver", "brifing", "durum raporu"}:
        res = await registry.execute("get_daily_briefing", {})
        sys_info = res.get("system", {})
        w = res.get("weather", {})
        w_line = f"{w.get('city', 'İstanbul')}: {w.get('temp_c')}°C ({w.get('condition', '')})" if w.get("ok") else "Hava durumu alınamadı"
        brain = res.get("ai_brain", {})
        return FastRouteResult(
            True,
            reply=(
                f"Günlük J.A.R.V.I.S. Brifingi ({res.get('timestamp', '')}):\n"
                f"- Hava: {w_line}\n"
                f"- Sistem: CPU %{sys_info.get('cpu_percent')} | RAM {sys_info.get('ram_used_gb')}/{sys_info.get('ram_total_gb')} GB | Boş Disk {sys_info.get('disk_free_gb')} GB\n"
                f"- Yaklaşan Toplantı: {len(res.get('upcoming_events', []))} | Açık Görev: {len(res.get('open_todos', []))}\n"
                f"- Aktif Otomasyon: {res.get('twitter_automations', 0)} | Öğrenilen Yetenek: {res.get('learned_skills', 0)}\n"
                f"- AI Beyin: {brain.get('primary_model')} (Derin: {brain.get('deep_model')})"
            ),
        )

    if cleaned in {"hava durumu", "bugün hava nasıl", "hava nasıl"}:
        w = await registry.execute("get_weather", {"city": "Istanbul"})
        if not w.get("ok"):
            return FastRouteResult(True, reply="Hava durumu verisi şu an alınamadı, efendim.")
        return FastRouteResult(
            True,
            reply=f"{w['city']}: {w['temp_c']}°C (hissedilen {w['feels_like_c']}°C), nem %{w['humidity']}, rüzgar {w['wind_kmph']} km/s — {w['condition']}.",
        )

    if cleaned in {"döviz kurları", "kurlar", "dolar kaç", "piyasalar"}:
        m = await registry.execute("get_market_rates", {})
        fx = m.get("fx_try", {})
        cr = m.get("crypto", {})
        parts = [f"{k}: {v}" for k, v in fx.items()]
        if "bitcoin" in cr:
            parts.append(f"BTC: ${cr['bitcoin'].get('usd')}")
        if "ethereum" in cr:
            parts.append(f"ETH: ${cr['ethereum'].get('usd')}")
        return FastRouteResult(True, reply="Güncel Piyasalar:\n" + ("\n".join(f"- {p}" for p in parts) if parts else "Veri alınamadı."))

    if cleaned in {"sistem teşhisi", "teşhis", "sistem kontrolü"}:
        d = await registry.execute("run_system_diagnostics", {})
        warns = "\n".join(f"- ⚠️ {w}" for w in d.get("warnings", [])) or "- Tüm sistemler nominal durumda."
        return FastRouteResult(
            True,
            reply=(
                f"Sistem Teşhisi:\n"
                f"- İnternet: {'Bağlı' if d.get('internet_connected') else 'Sorunlu'}\n"
                f"- CPU: %{d.get('cpu_percent')} | RAM: %{d.get('ram_percent')} ({d.get('ram_used_gb')} GB)\n"
                f"- Boş Disk: {d.get('disk_free_gb')} GB | Yüklü Araç: {d.get('tools_loaded')}\n"
                f"{warns}"
            ),
        )

    if cleaned in {"notlarım", "notları göster"}:
        res = await registry.execute("list_notes", {"limit": 10})
        notes = res.get("notes", [])
        if not notes:
            return FastRouteResult(True, reply="Henüz kayıtlı bir notunuz yok, efendim.")
        return FastRouteResult(True, reply="Kayıtlı Notlarınız:\n" + "\n".join(f"- #{n['id']} | {n['title']}" for n in notes))

    if cleaned in {"yapılacaklar", "görevlerim", "todo"}:
        res = await registry.execute("list_todos", {})
        todos = res.get("todos", [])
        if not todos:
            return FastRouteResult(True, reply="Açık yapılacak göreviniz bulunmuyor, efendim.")
        return FastRouteResult(True, reply="Açık Görevleriniz:\n" + "\n".join(f"- #{t['id']} [{t['priority']}] {t['title']}" for t in todos))

    return FastRouteResult(False)
