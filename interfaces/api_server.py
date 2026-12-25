"""K.A.I.R.O. Hybrid Architecture — FastAPI + WebSocket Backend Server.

Powers:
- Standalone desktop app (`interfaces/desktop_window.py` or Electron `ui-ts/electron/`)
- Built React + TypeScript + Vite UI (`ui-ts/dist/`) when available
- Built-in glassmorphic fallback UI (`web/index.html`) out of the box

Includes:
- 4-layer architecture telemetry (Python / TypeScript / Rust / C++)
- Persistent SQLite task & project memory (`data/kairo_tasks.db`)
- 4-specialist Multi-Agent Router (Developer / Research / Computer / Creative)
- Overlay clear & emergency stop (double-Esc + UI button)
"""

from __future__ import annotations

import asyncio
import ctypes
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

# Enable Per-Monitor DPI awareness BEFORE pyautogui/mss/tkinter are imported (fixes 125% scaling mismatch)
if os.name == "nt":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

import psutil
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from config import Settings
from core.multi_agent import (
    build_team_plan,
    format_prompt_with_specialist,
    list_specialists,
    route_request,
    specialist_meta,
)
from core.native_bridge import get_native_bridge
from core.task_store import TaskStore
from main import build_jarvis

logger = logging.getLogger("kairo.api")

BASE_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = BASE_DIR / "web"
UI_DIST_DIR = BASE_DIR / "ui-ts" / "dist"

# Runtime singletons
_settings: Settings | None = None
_agent: Any = None
_memory: Any = None
_approval: Any = None
_browser: Any = None
_scheduler: Any = None
_store = TaskStore()
_started_at = time.time()


class ModeUpdate(BaseModel):
    speed_mode: str | None = None
    mouse_speed: float | None = None
    autonomous_mode: bool | None = None
    teacher_mode: bool | None = None
    emergency_action: str | None = None  # "stop" | "reset"


class SkydiveGuideRequest(BaseModel):
    query: str
    label: str = ""
    monitor: int = 1
    lang: str = "tr"
    duration_seconds: float = 10.0


class SkydiveChecklistRequest(BaseModel):
    items: str
    title: str = "K.A.I.R.O. Planı"
    done_indices: str = ""
    duration_seconds: float = 25.0


class SkydiveDiagramRequest(BaseModel):
    text: str
    title: str = "Canlı Akış Şeması"


class SkydiveUtteranceRequest(BaseModel):
    text: str


class ProjectCreate(BaseModel):
    name: str
    goal: str = ""
    specialist: str = "auto"
    status: str = "active"
    notes: str = ""
    id: str | None = None


class KnowledgeUpsert(BaseModel):
    title: str
    content: str
    category: str = "general"
    tags: str = ""


class OcrRequest(BaseModel):
    query: str | None = None
    click_match: bool = False
    monitor: int = 1
    lang: str = "tr"
    x: int | None = None
    y: int | None = None
    width: int | None = None
    height: int | None = None


class LearnUrlRequest(BaseModel):
    url: str
    goal: str = ""
    category: str = "genel"
    save_directly: bool = True


class LearnTextRequest(BaseModel):
    title: str
    content: str
    steps: str = ""
    commands: str = ""
    category: str = "genel"
    source_url: str = ""


class TeamPlanRequest(BaseModel):
    goal: str


class VisionAnalyzeRequest(BaseModel):
    image_b64: str = ""
    question: str = ""
    use_vlm: bool = False
    run_yolo: bool = True
    run_mediapipe: bool = True
    camera_index: int = 0


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _settings, _agent, _memory, _approval, _browser, _scheduler, _started_at
    _started_at = time.time()
    _settings = Settings()
    _agent, _memory, _approval, _browser, _scheduler = build_jarvis(_settings)
    _scheduler.start()
    activity = getattr(_agent, "activity_tracker", None)
    if activity is not None:
        activity.start()
    from core.file_watcher import ProactiveFileWatcher

    watcher = ProactiveFileWatcher()
    watcher.start()
    _app.state.file_watcher = watcher
    _app.state.webhook_events = []
    logger.info("K.A.I.R.O. FastAPI sunucusu hazır (%d araç yüklü).", len(_agent.registry.list_names()))
    try:
        yield
    finally:
        watcher.stop()
        get_native_bridge().close()
        vl = getattr(_agent, "vega_live", None)
        if vl is not None:
            try:
                vl.stream.stop()
                vl.overlay.shutdown()
            except Exception:
                pass
        if activity is not None:
            activity.stop()
        if _scheduler is not None:
            _scheduler.shutdown()
        if _browser is not None:
            await _browser.close()


app = FastAPI(title="K.A.I.R.O. API", version="3.0.0", lifespan=lifespan)

# Mount Vite hashed assets when `ui-ts/dist/assets` exists
if (UI_DIST_DIR / "assets").exists():
    app.mount("/ui-assets", StaticFiles(directory=str(UI_DIST_DIR / "assets")), name="ui-assets")


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return Response(status_code=204)


@app.get("/")
async def serve_ui():
    ts_index = UI_DIST_DIR / "index.html"
    if ts_index.exists():
        return FileResponse(ts_index)
    index_file = WEB_DIR / "index.html"
    if not index_file.exists():
        return JSONResponse({"ok": False, "error": "web/index.html bulunamadı."}, status_code=404)
    return FileResponse(index_file)


@app.get("/manifest.json")
async def serve_manifest():
    f = WEB_DIR / "manifest.json"
    if f.exists():
        return FileResponse(f, media_type="application/manifest+json")
    return JSONResponse({"ok": False}, status_code=404)


@app.get("/sw.js")
async def serve_sw():
    f = WEB_DIR / "sw.js"
    if f.exists():
        return FileResponse(f, media_type="application/javascript")
    return JSONResponse({"ok": False}, status_code=404)


@app.get("/icon.svg")
async def serve_icon():
    f = WEB_DIR / "icon.svg"
    if f.exists():
        return FileResponse(f, media_type="image/svg+xml")
    return JSONResponse({"ok": False}, status_code=404)


@app.get("/assets/{filename}")
async def serve_asset(filename: str):
    safe_name = Path(filename).name
    for folder in (UI_DIST_DIR / "assets", BASE_DIR / "assets"):
        target = folder / safe_name
        if target.exists():
            return FileResponse(target)
    return JSONResponse({"ok": False, "error": "Dosya bulunamadı."}, status_code=404)


@app.get("/api/status")
async def api_status():
    cpu = psutil.cpu_percent(interval=None)
    vm = psutil.virtual_memory()
    vl = getattr(_agent, "vega_live", None)
    live_info = vl.status() if vl is not None else {}
    bridge = get_native_bridge()
    db_stats = _store.stats()
    return {
        "ok": True,
        "assistant": _settings.assistant_name if _settings else "K.A.I.R.O.",
        "tagline": _settings.assistant_tagline if _settings else "Kişisel Akıllı İşlem & Rehber Operatörü",
        "model": _settings.active_model if _settings else "",
        "autonomous_mode": bool(_settings.autonomous_mode) if _settings else False,
        "voice_on_startup": False,
        "tools_count": len(_agent.registry.list_names()) if _agent else 0,
        "uptime_seconds": int(time.time() - _started_at),
        "active_window": bridge.get_foreground_window_title(),
        "cpu_pct": cpu,
        "ram_pct": vm.percent,
        "ram_used_gb": round(vm.used / (1024**3), 1),
        "ram_total_gb": round(vm.total / (1024**3), 1),
        "live": live_info,
        "architecture": bridge.runtime_info(),
        "memory_stats": db_stats,
        "knowledge_stats": _memory.get_memory_stats() if (_memory is not None and hasattr(_memory, "get_memory_stats")) else {},
        "specialists": list_specialists(),
    }


@app.get("/api/architecture")
async def api_architecture():
    bridge = get_native_bridge()
    return {
        "ok": True,
        "layers": bridge.runtime_info(),
        "tools_count": len(_agent.registry.list_names()) if _agent else 0,
        "specialists": list_specialists(),
        "memory_stats": _store.stats(),
        "safety": {
            "double_esc_stop": True,
            "failsafe_corner": True,
            "voice_off_at_startup": True,
            "ram_only_vision": True,
        },
    }


@app.get("/api/specialists")
async def api_specialists():
    return {"ok": True, "items": list_specialists()}


@app.get("/api/history")
async def api_history():
    return {"ok": True, "items": _store.list_tasks(limit=50)}


@app.get("/api/projects")
async def api_list_projects():
    return {"ok": True, "items": _store.list_projects(limit=30)}


@app.post("/api/projects")
async def api_create_project(payload: ProjectCreate):
    name = payload.name.strip()
    if not name:
        return JSONResponse({"ok": False, "error": "Proje adı boş olamaz."}, status_code=400)
    proj = _store.upsert_project(
        name=name,
        goal=payload.goal,
        specialist=payload.specialist,
        status=payload.status,
        notes=payload.notes,
        project_id=payload.id,
    )
    return {"ok": True, "project": proj}


@app.post("/api/team-plan")
async def api_team_plan(payload: TeamPlanRequest):
    goal = payload.goal.strip()
    if not goal:
        return JSONResponse({"ok": False, "error": "Hedef metni boş olamaz."}, status_code=400)
    return {"ok": True, "goal": goal, "plan": build_team_plan(goal)}


@app.get("/api/knowledge")
async def api_list_knowledge(q: str = "", category: str | None = None, limit: int = 50):
    if _memory is None or not hasattr(_memory, "search_knowledge"):
        return {"ok": True, "items": [], "stats": {}}
    if q.strip():
        items = _memory.search_knowledge(q.strip(), category=category or None, limit=limit)
    else:
        items = _memory.list_knowledge(category=category or None, limit=limit)
    return {"ok": True, "items": items, "stats": _memory.get_memory_stats()}


@app.post("/api/knowledge")
async def api_upsert_knowledge(payload: KnowledgeUpsert):
    if _memory is None or not hasattr(_memory, "upsert_knowledge"):
        return JSONResponse({"ok": False, "error": "Hafıza modülü hazır değil."}, status_code=503)
    title = payload.title.strip()
    content = payload.content.strip()
    if not title or not content:
        return JSONResponse({"ok": False, "error": "Başlık ve içerik zorunludur."}, status_code=400)
    item_id = _memory.upsert_knowledge(
        title=title,
        content=content,
        category=payload.category,
        tags=payload.tags,
    )
    return {"ok": True, "id": item_id, "stats": _memory.get_memory_stats()}


@app.delete("/api/knowledge/{item_id}")
async def api_delete_knowledge(item_id: int):
    if _memory is None or not hasattr(_memory, "delete_knowledge"):
        return JSONResponse({"ok": False, "error": "Hafıza modülü hazır değil."}, status_code=503)
    deleted = _memory.delete_knowledge(item_id)
    return {"ok": bool(deleted), "stats": _memory.get_memory_stats()}


@app.post("/api/ocr/read")
async def api_ocr_read(payload: OcrRequest):
    if _agent is None:
        return JSONResponse({"ok": False, "error": "Ajan hazır değil."}, status_code=503)
    args: dict[str, Any] = {"monitor": payload.monitor, "lang": payload.lang}
    if all(v is not None for v in (payload.x, payload.y, payload.width, payload.height)):
        args.update({"x": payload.x, "y": payload.y, "width": payload.width, "height": payload.height})
    res = await _agent.registry.execute("screen_read_text", args)
    return res


@app.post("/api/ocr/find")
async def api_ocr_find(payload: OcrRequest):
    if _agent is None:
        return JSONResponse({"ok": False, "error": "Ajan hazır değil."}, status_code=503)
    q = (payload.query or "").strip()
    if not q:
        return JSONResponse({"ok": False, "error": "Aranacak metin boş olamaz."}, status_code=400)
    res = await _agent.registry.execute(
        "screen_ocr_find_text",
        {
            "query": q,
            "click_match": payload.click_match,
            "monitor": payload.monitor,
            "lang": payload.lang,
        },
    )
    return res


@app.post("/api/overlay/clear")
async def api_overlay_clear():
    vl = getattr(_agent, "vega_live", None)
    if vl is not None:
        try:
            vl.overlay.clear()
            return {"ok": True, "message": "Ekran çizimleri temizlendi."}
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
    return {"ok": True, "message": "Aktif çizim katmanı yok."}


@app.post("/api/mode")
async def api_mode(payload: ModeUpdate):
    vl = getattr(_agent, "vega_live", None)
    if payload.autonomous_mode is not None and _settings is not None:
        _settings.autonomous_mode = bool(payload.autonomous_mode)
    if payload.emergency_action and vl is not None:
        if payload.emergency_action == "stop":
            vl.trigger_emergency_stop("Uygulamadan acil durduruldu")
        elif payload.emergency_action == "reset":
            vl.reset_stop()
    if vl is not None and (
        payload.speed_mode is not None
        or payload.mouse_speed is not None
        or payload.teacher_mode is not None
    ):
        vl.set_mode(
            speed_mode=payload.speed_mode,
            mouse_speed=payload.mouse_speed,
            teacher_mode=payload.teacher_mode,
        )
    return await api_status()


@app.get("/api/skydive/status")
async def api_skydive_status():
    vl = getattr(_agent, "vega_live", None)
    if vl is None:
        return {"ok": False, "error": "Canlı operatör motoru hazır değil."}
    return vl.status()


@app.get("/api/ecosystem/health")
async def api_ecosystem_health():
    if _agent is None or "kairo_health_check" not in _agent.registry.list_names():
        return {"ok": False, "error": "Sağlık kontrolü aracı hazır değil."}
    return await _agent.registry.execute("kairo_health_check", {})


@app.get("/api/ecosystem/timings")
async def api_ecosystem_timings():
    obs = getattr(_agent, "observability", None)
    if obs is None:
        return {"ok": True, "total_steps": 0, "avg_ms": {}, "recent": []}
    return obs.summary()


@app.post("/api/ecosystem/vdm")
async def api_ecosystem_vdm(payload: dict[str, Any]):
    if _agent is None or "windows_virtual_desktop" not in _agent.registry.list_names():
        return JSONResponse({"ok": False, "error": "Sanal masaüstü aracı hazır değil."}, status_code=503)
    action = str(payload.get("action") or "next")
    return await _agent.registry.execute("windows_virtual_desktop", {"action": action})


@app.post("/api/ecosystem/uia-bg")
async def api_ecosystem_uia_bg(payload: dict[str, Any]):
    if _agent is None or "uia_background_invoke" not in _agent.registry.list_names():
        return JSONResponse({"ok": False, "error": "Arka plan UIA aracı hazır değil."}, status_code=503)
    return await _agent.registry.execute(
        "uia_background_invoke",
        {
            "name": str(payload.get("name") or ""),
            "action": str(payload.get("action") or "invoke"),
            "value": str(payload.get("value") or ""),
            "window_title": str(payload.get("window_title") or ""),
        },
    )


@app.post("/api/ecosystem/ground")
async def api_ecosystem_ground(payload: dict[str, Any]):
    if _agent is None or "ground_target_cheapest_first" not in _agent.registry.list_names():
        return JSONResponse({"ok": False, "error": "3 katmanlı hedefleme aracı hazır değil."}, status_code=503)
    return await _agent.registry.execute(
        "ground_target_cheapest_first",
        {
            "target": str(payload.get("target") or ""),
            "window_title": str(payload.get("window_title") or ""),
        },
    )


@app.post("/api/skydive/guide")
async def api_skydive_guide(payload: SkydiveGuideRequest):
    if _agent is None or "vega_guide_to_text" not in _agent.registry.list_names():
        return JSONResponse({"ok": False, "error": "Bana Göster aracı hazır değil."}, status_code=503)
    return await _agent.registry.execute(
        "vega_guide_to_text",
        {
            "query": payload.query.strip(),
            "label": payload.label.strip(),
            "monitor": payload.monitor,
            "lang": payload.lang,
            "duration_seconds": payload.duration_seconds,
        },
    )


@app.post("/api/skydive/checklist")
async def api_skydive_checklist(payload: SkydiveChecklistRequest):
    if _agent is None or "vega_overlay_checklist" not in _agent.registry.list_names():
        return JSONResponse({"ok": False, "error": "Checklist aracı hazır değil."}, status_code=503)
    return await _agent.registry.execute(
        "vega_overlay_checklist",
        {
            "items": payload.items,
            "title": payload.title,
            "done_indices": payload.done_indices,
            "duration_seconds": payload.duration_seconds,
        },
    )


@app.post("/api/skydive/diagram")
async def api_skydive_diagram(payload: SkydiveDiagramRequest):
    vl = getattr(_agent, "vega_live", None)
    if vl is None or not hasattr(vl, "build_live_diagram"):
        return JSONResponse({"ok": False, "error": "Canlı şema aracı hazır değil."}, status_code=503)
    return vl.build_live_diagram(text=payload.text, title=payload.title)


@app.post("/api/skydive/classify")
async def api_skydive_classify(payload: SkydiveUtteranceRequest):
    vl = getattr(_agent, "vega_live", None)
    if vl is None or not hasattr(vl, "classify_utterance_intent"):
        return JSONResponse({"ok": False, "error": "Konuşma ayırıcı hazır değil."}, status_code=503)
    return {"ok": True, **vl.classify_utterance_intent(payload.text)}


@app.get("/api/watcher")
async def api_watcher_status():
    watcher = getattr(app.state, "file_watcher", None)
    if watcher is None:
        return {"ok": False, "error": "Dosya izleyici aktif değil."}
    return watcher.status()


@app.get("/api/macros")
async def api_list_macros():
    engine = getattr(_agent, "macro_engine", None)
    if engine is None:
        return {"ok": True, "count": 0, "macros": []}
    return engine.list_macros()


@app.post("/api/macros/{name}/run")
async def api_run_macro(name: str):
    engine = getattr(_agent, "macro_engine", None)
    if engine is None:
        return JSONResponse({"ok": False, "error": "Makro motoru hazır değil."}, status_code=503)
    return await engine.run(name)


@app.post("/api/webhook/{name}")
async def api_receive_webhook(name: str, payload: dict[str, Any]):
    events: list[dict[str, Any]] = getattr(app.state, "webhook_events", [])
    evt = {
        "id": f"wh-{int(time.time() * 1000)}",
        "name": name,
        "ts": time.time(),
        "payload": payload,
    }
    events.insert(0, evt)
    app.state.webhook_events = events[:50]
    _store.add_task(
        task_id=evt["id"],
        prompt=f"[Webhook:{name}] {json.dumps(payload, ensure_ascii=False)[:240]}",
        specialist="automation",
        status="received",
    )
    return {"ok": True, "event_id": evt["id"], "name": name}


@app.get("/api/webhooks")
async def api_list_webhooks():
    events = getattr(app.state, "webhook_events", [])
    return {"ok": True, "count": len(events), "events": events[:25]}


@app.get("/api/learn/skills")
async def api_list_learned_skills(q: str = "", category: str = "", limit: int = 40):
    if _agent is None or "list_learned_skills" not in _agent.registry.list_names():
        return {"ok": True, "skills": [], "count": 0}
    return await _agent.registry.execute(
        "list_learned_skills",
        {"query": q.strip(), "category": category.strip(), "limit": max(1, min(limit, 100))},
    )


@app.post("/api/learn/url")
async def api_learn_from_url(payload: LearnUrlRequest):
    if _agent is None:
        return JSONResponse({"ok": False, "error": "Ajan hazır değil."}, status_code=503)
    url = payload.url.strip()
    if not url:
        return JSONResponse({"ok": False, "error": "Geçerli bir YouTube veya web bağlantısı girin."}, status_code=400)
    tool_name = "learn_from_url" if "learn_from_url" in _agent.registry.list_names() else "learn_from_youtube"
    info = await _agent.registry.execute(tool_name, {"url": url, "goal": payload.goal.strip(), "max_chars": 12000})
    if not info.get("ok"):
        return JSONResponse(info, status_code=400)
    saved_skill = None
    if payload.save_directly and "save_learned_skill" in _agent.registry.list_names():
        transcript = (info.get("transcript") or "").strip()
        summary = (payload.goal.strip() + " — " if payload.goal.strip() else "") + transcript[:900]
        save_res = await _agent.registry.execute(
            "save_learned_skill",
            {
                "title": str(info.get("title") or url)[:140],
                "summary": summary[:1200],
                "steps": "",
                "commands": "",
                "source_type": str(info.get("source_type") or "youtube"),
                "source_url": str(info.get("url") or url),
                "category": payload.category.strip() or "genel",
            },
        )
        saved_skill = save_res.get("skill") if save_res.get("ok") else None
    return {"ok": True, "info": info, "skill": saved_skill}


@app.post("/api/learn/text")
async def api_learn_from_text(payload: LearnTextRequest):
    if _agent is None or "save_learned_skill" not in _agent.registry.list_names():
        return JSONResponse({"ok": False, "error": "Öğrenme aracı hazır değil."}, status_code=503)
    title = payload.title.strip()
    content = payload.content.strip()
    if not title or not content:
        return JSONResponse({"ok": False, "error": "Başlık ve içerik zorunludur."}, status_code=400)
    return await _agent.registry.execute(
        "save_learned_skill",
        {
            "title": title[:140],
            "summary": content[:2000],
            "steps": payload.steps.strip(),
            "commands": payload.commands.strip(),
            "source_type": "manual",
            "source_url": payload.source_url.strip(),
            "category": payload.category.strip() or "genel",
        },
    )


@app.delete("/api/learn/skills/{skill_id}")
async def api_delete_learned_skill(skill_id: int):
    if _agent is None or "delete_learned_skill" not in _agent.registry.list_names():
        return JSONResponse({"ok": False, "error": "Öğrenme aracı hazır değil."}, status_code=503)
    return await _agent.registry.execute("delete_learned_skill", {"skill_id": skill_id})


@app.get("/api/vision/status")
async def api_vision_status():
    from tools.live_vision_engine import check_vision_dependencies
    out: dict[str, Any] = {"ok": True, **check_vision_dependencies()}
    lv = getattr(_agent, "live_vision", None) if _agent is not None else None
    if lv is not None:
        out["recent_memory"] = lv.get_recent_memory(limit=5)
        out["watch_targets"] = lv.get_watch_targets()
    return out


@app.post("/api/tts")
async def api_tts(payload: dict[str, Any]):
    """Synthesize natural Turkish neural speech via edge-tts into RAM (MP3)."""
    from fastapi.responses import Response
    from interfaces.voice_local import clean_text_for_speech

    text = clean_text_for_speech(str(payload.get("text", "")), max_chars=900)
    if not text:
        return JSONResponse({"ok": False, "error": "Okunacak metin boş."}, status_code=400)

    voice = str(payload.get("voice", "tr-TR-AhmetNeural") or "tr-TR-AhmetNeural").strip()
    if voice not in {"tr-TR-AhmetNeural", "tr-TR-EmelNeural"}:
        voice = "tr-TR-AhmetNeural"
    rate = str(payload.get("rate", "+4%") or "+4%").strip()
    if not (rate.endswith("%") and (rate.startswith("+") or rate.startswith("-"))):
        rate = "+4%"

    try:
        import edge_tts

        comm = edge_tts.Communicate(text, voice, rate=rate, pitch="+0Hz")
        chunks: list[bytes] = []
        async for chunk in comm.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                chunks.append(chunk["data"])
        audio_bytes = b"".join(chunks)
        if not audio_bytes:
            return JSONResponse({"ok": False, "error": "Ses verisi üretilemedi."}, status_code=502)
        return Response(content=audio_bytes, media_type="audio/mpeg")
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"Edge TTS hatası: {exc}"}, status_code=502)


@app.post("/api/vision/watch")
async def api_vision_watch(payload: dict[str, Any]):
    lv = getattr(_agent, "live_vision", None) if _agent is not None else None
    if lv is None:
        return JSONResponse({"ok": False, "error": "Canlı görme motoru yüklü değil."}, status_code=503)
    raw = str(payload.get("targets", "") or "").strip()
    targets = [t.strip() for t in raw.split(",") if t.strip()]
    lv.set_watch_targets(targets)
    return {"ok": True, "watch_targets": lv.get_watch_targets()}


@app.post("/api/vision/analyze")
async def api_vision_analyze(payload: VisionAnalyzeRequest):
    if _agent is None:
        return JSONResponse({"ok": False, "error": "Ajan hazır değil."}, status_code=503)
    lv = getattr(_agent, "live_vision", None)
    if lv is None:
        return JSONResponse({"ok": False, "error": "Canlı görme motoru yüklü değil."}, status_code=503)

    img_bytes: bytes | None = None
    raw_b64 = (payload.image_b64 or "").strip()
    if raw_b64:
        try:
            import base64 as _b64
            if "," in raw_b64:
                raw_b64 = raw_b64.split(",", 1)[1]
            img_bytes = _b64.b64decode(raw_b64)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": f"Görüntü verisi çözülemedi: {exc}"}, status_code=400)
    else:
        if os.name != "nt":
            return JSONResponse(
                {
                    "ok": False,
                    "error": "Bulut sunucuda fiziksel kamera yok. Önce 'Kamerayı Aç' ile telefon kamerasını başlat.",
                },
                status_code=400,
            )
        img_bytes, err = lv.capture_webcam_frame(camera_index=payload.camera_index)
        if err or not img_bytes:
            return JSONResponse({"ok": False, "error": err or "Kameradan kare alınamadı."}, status_code=400)

    cv_res = lv.analyze_frame_cv(
        img_bytes,
        run_yolo=payload.run_yolo,
        run_mediapipe=payload.run_mediapipe,
        draw_overlay=True,
    )
    out: dict[str, Any] = {**cv_res}
    if payload.use_vlm:
        vlm_res = await lv.ask_vlm(
            img_bytes,
            question=payload.question.strip() or "Bu kamera görüntüsünde ne görüyorsun? Kısa, net Türkçe ile anlat.",
            cv_result=cv_res if cv_res.get("ok") else None,
        )
        out["vlm_ok"] = bool(vlm_res.get("ok"))
        out["vlm_answer"] = vlm_res.get("answer")
        out["vlm_model"] = vlm_res.get("model")
        if not vlm_res.get("ok"):
            out["vlm_error"] = vlm_res.get("error")
        if out["vlm_ok"] and not out.get("ok"):
            out["ok"] = True
            out.setdefault("summary", "CV analizi atlandı; Multimodal VLM yanıtı üretildi.")
            out.setdefault("elapsed_ms", 0)
    out["recent_memory"] = lv.get_recent_memory(limit=5)
    return out


@app.websocket("/ws")
async def websocket_chat(ws: WebSocket):
    await ws.accept()
    active_task: asyncio.Task[None] | None = None

    async def _send(data: dict[str, Any]) -> None:
        try:
            await ws.send_text(json.dumps(data, ensure_ascii=False, default=str))
        except Exception:
            pass

    await _send({
        "type": "ready",
        "message": "K.A.I.R.O. / NOVA çevrimiçi. Kalıcı bilgi bankası, Windows 11 OCR ve 8 uzman ajan hazır.",
    })

    try:
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue

            kind = msg.get("type", "chat")
            if kind == "stop":
                vl = getattr(_agent, "vega_live", None)
                if vl is not None:
                    vl.trigger_emergency_stop("Kullanıcı durdurdu")
                if active_task and not active_task.done():
                    active_task.cancel()
                await _send({"type": "stopped", "message": "İşlem durduruldu."})
                continue

            prompt = str(msg.get("text", "")).strip()
            if not prompt:
                continue

            override = msg.get("specialist")
            if override == "auto":
                override = None
            project_id = msg.get("project_id") or None

            vl = getattr(_agent, "vega_live", None)
            if vl is not None:
                vl.reset_stop()

            profile, plan = route_request(prompt, override=override)

            async def _run_turn(user_text: str) -> None:
                task_id = f"task-{int(time.time() * 1000)}"
                _store.add_task(
                    task_id=task_id,
                    prompt=user_text,
                    specialist=profile.id,
                    project_id=project_id,
                    status="running",
                )
                steps_seen = 0
                from interfaces.top_island import get_top_island
                _island = get_top_island()
                await _send({
                    "type": "routed",
                    "specialist": specialist_meta(profile),
                    "plan": plan,
                })
                await _send({"type": "thinking", "text": f"{profile.name} görevi analiz ediyor..."})
                _island.show_state("running", f"{profile.name} çalışıyor")

                async def _on_step(note: str) -> None:
                    nonlocal steps_seen
                    steps_seen += 1
                    _store.update_task(task_id, steps=steps_seen)
                    await _send({"type": "step", "text": note})
                    _island.update_text(f"{profile.name} · adım {steps_seen}")

                try:
                    enriched_input = format_prompt_with_specialist(user_text, profile)
                    res = await _agent.run(
                        user_input=enriched_input,
                        session_id="desktop",
                        step_callback=_on_step,
                    )
                    _store.update_task(
                        task_id,
                        status="done",
                        steps=res.steps_used,
                        elapsed=float(res.elapsed_seconds),
                        reply=res.reply,
                    )
                    await _send({
                        "type": "reply",
                        "text": res.reply,
                        "specialist": profile.name,
                        "steps": res.steps_used,
                        "elapsed": res.elapsed_seconds,
                    })
                    _island.show_state(
                        "done",
                        f"✓ Tamamlandı · {float(res.elapsed_seconds):.1f}s",
                        auto_hide_seconds=3.5,
                    )
                except asyncio.CancelledError:
                    _store.update_task(task_id, status="stopped", steps=steps_seen, reply="Görev iptal edildi.")
                    await _send({"type": "stopped", "message": "Görev iptal edildi."})
                    _island.show_state("stopped", "■ Durduruldu", auto_hide_seconds=2.5)
                except Exception as exc:
                    _store.update_task(task_id, status="error", steps=steps_seen, reply=str(exc))
                    await _send({"type": "error", "text": str(exc)})
                    _island.show_state("error", f"! Hata: {str(exc)[:22]}", auto_hide_seconds=4.0)

            if active_task is not None and not active_task.done():
                active_task.cancel()
                try:
                    await asyncio.wait_for(active_task, timeout=1.0)
                except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                    pass
            active_task = asyncio.create_task(_run_turn(prompt))
    except WebSocketDisconnect:
        if active_task and not active_task.done():
            active_task.cancel()


def run_server(host: str | None = None, port: int | None = None) -> None:
    import uvicorn

    bind_host = host or os.getenv("KAIRO_HOST", "localhost")
    bind_port = int(port or os.getenv("KAIRO_PORT", "8765"))
    uvicorn.run(app, host=bind_host, port=bind_port, log_level="info")


if __name__ == "__main__":
    run_server()
