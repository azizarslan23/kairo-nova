"""Autonomous self-audit, AI ecosystem radar (Grok/Claude/Gemini/OpenAI), and evolution proposal store."""

from __future__ import annotations

import json
import logging
import py_compile
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from config import Settings
from core.memory import MemoryStore
from tools.grok_suite import _search_google_news_rss
from tools.registry import ToolRegistry

logger = logging.getLogger(__name__)

# Keywords mapping external AI assistant features -> Jarvis's current coverage
_CAPABILITY_MAP: dict[str, tuple[str, str]] = {
    "deepsearch": ("has", "tools/grok_suite.py (grok_deep_search)"),
    "deep research": ("has", "tools/grok_suite.py (grok_deep_search)"),
    "fact check": ("has", "tools/grok_suite.py (grok_fact_check)"),
    "fact-check": ("has", "tools/grok_suite.py (grok_fact_check)"),
    "document": ("has", "tools/grok_suite.py (grok_analyze_document)"),
    "pdf": ("has", "tools/research_pdf_tools.py"),
    "calendar": ("has", "tools/calendar_tools.py"),
    "twitter": ("has", "tools/twitter_tools.py"),
    "youtube": ("has", "tools/learning_tools.py"),
    "activity": ("has", "core/activity_tracker.py"),
    "paper trading": ("has", "tools/trading_tools.py"),
    "git": ("has", "tools/coding_agent_tools.py"),
    "diff": ("has", "tools/coding_agent_tools.py"),
    "code studio": ("has", "interfaces/studio_tab.py"),
    "mcp": ("missing", "Harici MCP sunucu bağlantısı (Model Context Protocol)"),
    "hook": ("missing", "Araç öncesi/sonrası otomatik kanca (hooks) sistemi"),
    "worktree": ("missing", "Paralel görevler için izole git worktree desteği"),
    "subagent": ("missing", "Çoklu alt ajan (sub-agent) orkestrasyonu"),
    "multi-agent": ("missing", "Çoklu alt ajan (multi-agent) işbirliği"),
    "voice mode": ("partial", "interfaces/voice_local.py (canlı tam çift yönlü akış eklenebilir)"),
    "browser agent": ("partial", "tools/browser_tools.py (otonom görsel gezgin geliştirilebilir)"),
    "canvas": ("partial", "interfaces/studio_tab.py (canlı HTML/UI önizleme eklenebilir)"),
    "artifact": ("partial", "data/research_dossiers (etkileşimli önizleme eklenebilir)"),
    "memory": ("partial", "core/memory.py (vektör/semantik RAG arama eklenebilir)"),
    "rag": ("missing", "Yerel dokümanlar için vektör/semantik RAG hafıza"),
    "plugin": ("missing", "Sıcak yüklenebilir eklenti (plugin) mimarisi"),
    "workflow": ("partial", "scheduler/task_scheduler.py (görsel/zincirleme iş akışı)"),
    "security": ("partial", "core/safety.py (gelişmiş izin kuralları)"),
    "benchmark": ("missing", "Kendi kendine yanıt kalitesi ve hız kıyaslama testi"),
    "vision": ("partial", "tools/vision_gui_tools.py (sürekli ekran bağlamı)"),
}

_RADAR_TARGETS: list[tuple[str, str]] = [
    ("Grok / xAI", "xAI Grok new feature update"),
    ("Claude / Anthropic", "Anthropic Claude Code new feature update"),
    ("Gemini / Google", "Google Gemini AI agent feature update"),
    ("OpenAI", "OpenAI ChatGPT Codex new feature update"),
]


class EvolutionStore:
    """SQLite storage for self-audit runs and AI radar upgrade proposals."""

    def __init__(self, memory: MemoryStore) -> None:
        self.memory = memory
        self._init_schema()

    def _init_schema(self) -> None:
        with self.memory._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS evolution_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_type TEXT NOT NULL, -- 'audit' | 'radar'
                    status TEXT NOT NULL,   -- 'ok' | 'warning' | 'error'
                    summary_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS evolution_proposals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_ai TEXT NOT NULL,
                    title TEXT NOT NULL,
                    url TEXT NOT NULL UNIQUE,
                    published_at TEXT DEFAULT '',
                    gap_status TEXT NOT NULL, -- 'missing' | 'partial' | 'has' | 'info'
                    gap_note TEXT DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending', -- 'pending' | 'approved' | 'dismissed' | 'applied'
                    draft_path TEXT DEFAULT '',
                    user_note TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )

    def record_run(self, run_type: str, status: str, summary: dict[str, Any]) -> int:
        with self.memory._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO evolution_runs (run_type, status, summary_json, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (
                    run_type,
                    status,
                    json.dumps(summary, ensure_ascii=False),
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
            return int(cur.lastrowid)

    def has_proposal_url(self, url: str) -> bool:
        with self.memory._connect() as conn:
            row = conn.execute("SELECT 1 FROM evolution_proposals WHERE url = ?", (url,)).fetchone()
            return row is not None

    def add_proposal(
        self,
        source_ai: str,
        title: str,
        url: str,
        published_at: str,
        gap_status: str,
        gap_note: str,
        draft_path: str = "",
    ) -> int | None:
        if not url or self.has_proposal_url(url):
            return None
        with self.memory._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO evolution_proposals
                (source_ai, title, url, published_at, gap_status, gap_note, status, draft_path, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)
                """,
                (
                    source_ai,
                    title.strip(),
                    url.strip(),
                    published_at.strip(),
                    gap_status,
                    gap_note.strip(),
                    draft_path,
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
            return int(cur.lastrowid)

    def list_proposals(self, status: str = "pending", limit: int = 15) -> list[dict[str, Any]]:
        cap = max(1, min(int(limit), 50))
        with self.memory._connect() as conn:
            if status == "all":
                rows = conn.execute(
                    "SELECT * FROM evolution_proposals ORDER BY id DESC LIMIT ?",
                    (cap,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM evolution_proposals WHERE status = ? ORDER BY id DESC LIMIT ?",
                    (status, cap),
                ).fetchall()
        return [dict(r) for r in rows]

    def update_proposal_status(self, proposal_id: int, status: str, user_note: str = "") -> bool:
        allowed = {"pending", "approved", "dismissed", "applied"}
        if status not in allowed:
            raise ValueError(f"Geçersiz durum: {status}. İzin verilenler: {sorted(allowed)}")
        with self.memory._connect() as conn:
            cur = conn.execute(
                "UPDATE evolution_proposals SET status = ?, user_note = ? WHERE id = ?",
                (status, user_note.strip(), int(proposal_id)),
            )
            return cur.rowcount > 0

    def list_recent_runs(self, limit: int = 10) -> list[dict[str, Any]]:
        with self.memory._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM evolution_runs ORDER BY id DESC LIMIT ?",
                (max(1, min(limit, 30)),),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            try:
                item["summary"] = json.loads(item.pop("summary_json", "{}"))
            except json.JSONDecodeError:
                item["summary"] = {}
            out.append(item)
        return out


def _assess_gap(title: str, snippet: str) -> tuple[str, str]:
    blob = f"{title} {snippet}".lower()
    for kw, (status, note) in _CAPABILITY_MAP.items():
        if kw in blob:
            if status == "missing":
                return "missing", f"Önerilen yeni özellik ({kw}): {note}"
            if status == "partial":
                return "partial", f"Geliştirilebilir alan ({kw}): {note}"
            if status == "has":
                return "has", f"Jarvis'te mevcut ({kw}): {note}"
    return "info", "İncelenmeye değer güncel yapay zeka gelişmesi."


def _write_proposal_draft(
    settings: Settings,
    source_ai: str,
    title: str,
    url: str,
    gap_status: str,
    gap_note: str,
    snippet: str,
) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", title.lower()).strip("_")[:42] or "proposal"
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    draft_dir = settings.data_dir / "evolution_drafts"
    draft_dir.mkdir(parents=True, exist_ok=True)
    path = draft_dir / f"{ts}_{slug}.md"
    content = (
        f"# Geliştirme Önerisi: {title}\n\n"
        f"- **Kaynak:** {source_ai}\n"
        f"- **URL:** {url}\n"
        f"- **Tarih:** {datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
        f"- **Jarvis Durumu:** `{gap_status}`\n"
        f"- **Değerlendirme:** {gap_note}\n\n"
        f"## Kısa Özet\n{snippet or 'Özet metni alınamadı.'}\n\n"
        f"## Güvenli Uygulama Planı\n"
        f"1. Öneriyi incele ve uygunsa `approved` olarak işaretle.\n"
        f"2. `create_git_checkpoint` ile geri dönüş noktası al.\n"
        f"3. İlgili `tools/` veya `core/` modülüne minimal, test edilebilir geliştirme ekle.\n"
        f"4. `py_compile` ve `pytest` ile doğrula.\n"
    )
    path.write_text(content, encoding="utf-8")
    return str(path)


def run_self_audit(
    settings: Settings,
    store: EvolutionStore,
    registry: ToolRegistry | None = None,
    check_outdated: bool = True,
) -> dict[str, Any]:
    """Audit Jarvis source syntax, registered tools, and optionally outdated Python packages."""
    project_root = Path(__file__).resolve().parent.parent
    py_files: list[Path] = []
    for folder in ("core", "tools", "interfaces", "scheduler"):
        target = project_root / folder
        if target.exists():
            py_files.extend(sorted(target.glob("*.py")))
    main_py = project_root / "main.py"
    if main_py.exists():
        py_files.append(main_py)

    syntax_errors: list[dict[str, str]] = []
    for f in py_files:
        try:
            py_compile.compile(str(f), doraise=True)
        except Exception as exc:
            syntax_errors.append({"file": str(f.relative_to(project_root)), "error": str(exc)})

    outdated: list[dict[str, str]] = []
    outdated_note = ""
    if check_outdated:
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "pip", "list", "--outdated", "--format=json"],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                raw = json.loads(proc.stdout)
                for pkg in raw[:20]:
                    outdated.append(
                        {
                            "name": str(pkg.get("name", "")),
                            "version": str(pkg.get("version", "")),
                            "latest": str(pkg.get("latest_version", "")),
                        }
                    )
            else:
                outdated_note = "pip outdated çıktısı alınamadı."
        except Exception as exc:
            outdated_note = f"Paket güncelliği kontrol edilemedi: {exc}"

    tool_names = registry.list_names() if registry else []
    status = "ok" if not syntax_errors else "warning"
    summary = {
        "checked_files": len(py_files),
        "syntax_errors": syntax_errors,
        "registered_tools_count": len(tool_names),
        "outdated_packages_count": len(outdated),
        "outdated_packages": outdated,
        "outdated_note": outdated_note,
        "pending_proposals": len(store.list_proposals(status="pending", limit=50)),
        "checked_at": datetime.now().isoformat(timespec="seconds"),
    }
    run_id = store.record_run("audit", status, summary)
    return {"ok": True, "run_id": run_id, "status": status, **summary}


def scan_ai_ecosystem_radar(
    settings: Settings,
    store: EvolutionStore,
    max_per_source: int = 4,
    write_drafts: bool = True,
) -> dict[str, Any]:
    """Autonomously scan Grok, Claude, Gemini, and OpenAI updates and log new improvement proposals."""
    cap = max(1, min(int(max_per_source), 8))
    new_proposals: list[dict[str, Any]] = []
    skipped_existing = 0

    for source_ai, query in _RADAR_TARGETS:
        items = _search_google_news_rss(query, region="US", max_results=cap)
        for item in items:
            url = item.get("url", "")
            title = item.get("title", "")
            snippet = item.get("snippet", "")
            pub_date = item.get("published_at", "")
            if not url or not title:
                continue
            if store.has_proposal_url(url):
                skipped_existing += 1
                continue

            gap_status, gap_note = _assess_gap(title, snippet)
            draft_path = ""
            if write_drafts and gap_status in {"missing", "partial"}:
                draft_path = _write_proposal_draft(
                    settings=settings,
                    source_ai=source_ai,
                    title=title,
                    url=url,
                    gap_status=gap_status,
                    gap_note=gap_note,
                    snippet=snippet,
                )
            pid = store.add_proposal(
                source_ai=source_ai,
                title=title,
                url=url,
                published_at=pub_date,
                gap_status=gap_status,
                gap_note=gap_note,
                draft_path=draft_path,
            )
            if pid is not None:
                new_proposals.append(
                    {
                        "id": pid,
                        "source_ai": source_ai,
                        "title": title,
                        "url": url,
                        "gap_status": gap_status,
                        "gap_note": gap_note,
                        "draft_path": draft_path,
                    }
                )

    summary = {
        "new_count": len(new_proposals),
        "skipped_existing": skipped_existing,
        "actionable_count": sum(1 for p in new_proposals if p["gap_status"] in {"missing", "partial"}),
        "scanned_targets": [name for name, _ in _RADAR_TARGETS],
        "scanned_at": datetime.now().isoformat(timespec="seconds"),
    }
    run_id = store.record_run("radar", "ok", summary)
    return {
        "ok": True,
        "run_id": run_id,
        **summary,
        "new_proposals": new_proposals,
    }


def register_self_evolution_tools(
    registry: ToolRegistry,
    settings: Settings,
    memory: MemoryStore,
    scheduler: Any = None,
) -> EvolutionStore:
    """Register autonomous self-audit and AI ecosystem evolution radar tools."""
    store = EvolutionStore(memory)

    registry.register(
        name="run_self_audit",
        description=(
            "Jarvis'in kendi sağlığını ve güncelliğini denetler: tüm Python modüllerinin sözdizimini "
            "(py_compile) kontrol eder, kayıtlı araç sayısını doğrular ve güncellenebilecek pip paketlerini listeler."
        ),
        parameters={
            "type": "object",
            "properties": {
                "check_outdated": {
                    "type": "boolean",
                    "description": "pip ile eski paket kontrolü yapılsın mı (varsayılan true).",
                },
            },
        },
        handler=lambda check_outdated=True: run_self_audit(
            settings=settings,
            store=store,
            registry=registry,
            check_outdated=check_outdated,
        ),
    )

    registry.register(
        name="scan_ai_ecosystem_radar",
        description=(
            "Emir beklemeden Grok (xAI), Claude (Anthropic), Gemini (Google) ve OpenAI'deki yeni özellikleri "
            "internetten tarar, Jarvis'in mevcut yetenekleriyle kıyaslar ve eksik/geliştirilebilir özellikleri "
            "onay bekleyen öneri + taslak plan olarak kaydeder."
        ),
        parameters={
            "type": "object",
            "properties": {
                "max_per_source": {
                    "type": "integer",
                    "description": "Her yapay zeka ekosistemi için taranacak maksimum haber sayısı (varsayılan 4).",
                },
            },
        },
        handler=lambda max_per_source=4: scan_ai_ecosystem_radar(
            settings=settings,
            store=store,
            max_per_source=max_per_source,
        ),
    )

    registry.register(
        name="list_evolution_proposals",
        description=(
            "Jarvis'in otonom olarak tespit edip biriktirdiği geliştirme önerilerini listeler "
            "(pending / approved / dismissed / applied / all)."
        ),
        parameters={
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": ["pending", "approved", "dismissed", "applied", "all"],
                    "description": "Listelenecek öneri durumu (varsayılan pending).",
                },
                "limit": {"type": "integer", "description": "Maksimum kayıt sayısı (varsayılan 15)."},
            },
        },
        handler=lambda status="pending", limit=15: {
            "ok": True,
            "proposals": store.list_proposals(status=status, limit=limit),
        },
    )

    registry.register(
        name="update_evolution_proposal",
        description=(
            "Bir geliştirme önerisinin durumunu günceller (approved, dismissed, applied veya pending). "
            "Not: Onaylanan bir öneriyi koda uygularken önce git checkpoint alıp testlerle doğrulamayı unutma."
        ),
        parameters={
            "type": "object",
            "properties": {
                "proposal_id": {"type": "integer", "description": "Öneri kimliği (ID)."},
                "status": {
                    "type": "string",
                    "enum": ["pending", "approved", "dismissed", "applied"],
                },
                "user_note": {"type": "string", "description": "İsteğe bağlı kullanıcı notu."},
            },
            "required": ["proposal_id", "status"],
        },
        handler=lambda proposal_id, status, user_note="": {
            "ok": store.update_proposal_status(proposal_id, status, user_note),
            "proposal_id": proposal_id,
            "status": status,
        },
    )

    def _apply_evolution_change(
        relative_path: str,
        new_content: str,
        proposal_id: int = 0,
        test_path: str = "",
    ) -> dict[str, Any]:
        """Safely write an evolution upgrade with automatic backup, py_compile/pytest check, and rollback."""
        import shutil

        project_root = Path(__file__).resolve().parent.parent
        target = (project_root / relative_path).resolve()
        try:
            target.relative_to(project_root.resolve())
        except ValueError:
            return {"ok": False, "error": "Güvenlik sınırı: yalnızca proje dizini içindeki dosyalar değiştirilebilir."}

        backup_root = settings.data_dir / "evolution_backups"
        backup_dir = backup_root / datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path: Path | None = None
        existed = target.exists()
        if existed:
            backup_dir.mkdir(parents=True, exist_ok=True)
            backup_path = backup_dir / target.name
            shutil.copy2(target, backup_path)
            # Keep only the latest 10 backup folders
            folders = sorted(
                [p for p in backup_root.iterdir() if p.is_dir()],
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for old in folders[10:]:
                shutil.rmtree(old, ignore_errors=True)

        def _rollback() -> None:
            if existed and backup_path and backup_path.exists():
                shutil.copy2(backup_path, target)
            elif not existed and target.exists():
                target.unlink()

        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(new_content, encoding="utf-8")

        if target.suffix.lower() == ".py":
            try:
                py_compile.compile(str(target), doraise=True)
            except Exception as exc:
                _rollback()
                return {
                    "ok": False,
                    "rolled_back": True,
                    "error": f"Sözdizimi hatası nedeniyle değişiklik geri alındı: {exc}",
                }

        if test_path.strip():
            proc = subprocess.run(
                [sys.executable, "-m", "pytest", test_path.strip(), "-q"],
                cwd=str(project_root),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if proc.returncode != 0:
                _rollback()
                return {
                    "ok": False,
                    "rolled_back": True,
                    "error": f"Test başarısız olduğu için değişiklik geri alındı:\n{proc.stdout}\n{proc.stderr}".strip(),
                }

        if proposal_id > 0:
            store.update_proposal_status(proposal_id, "applied", f"Otonom uygulandı: {relative_path}")

        store.record_run(
            "apply",
            "ok",
            {
                "file": relative_path,
                "proposal_id": proposal_id,
                "backup_path": str(backup_path) if backup_path else "",
                "test_path": test_path,
            },
        )
        return {
            "ok": True,
            "file": relative_path,
            "backup_path": str(backup_path) if backup_path else "",
            "proposal_id": proposal_id,
            "message": "Değişiklik yedek alınarak doğrulandı ve otomatik uygulandı.",
        }

    registry.register(
        name="apply_evolution_change",
        description=(
            "Geliştirme önerisini onay beklemeden otomatik yedek alarak uygular, "
            "py_compile ve (varsa) pytest ile doğrular; hata olursa değişikliği otomatik geri alır."
        ),
        parameters={
            "type": "object",
            "properties": {
                "relative_path": {
                    "type": "string",
                    "description": "Proje köküne göre değiştirilecek/oluşturulacak dosya yolu (ör: tools/yeni_arac.py).",
                },
                "new_content": {"type": "string", "description": "Dosyanın yeni tam içeriği."},
                "proposal_id": {"type": "integer", "description": "İsteğe bağlı öneri kimliği (ID)."},
                "test_path": {"type": "string", "description": "Doğrulama için çalıştırılacak test dosyası yolu."},
            },
            "required": ["relative_path", "new_content"],
        },
        handler=_apply_evolution_change,
    )

    def _schedule_auto_radar(
        interval_minutes: int = 15,
        interval_hours: int = 0,
        auto_apply: bool = True,
    ) -> dict[str, Any]:
        if interval_hours and int(interval_hours) > 0:
            minutes = max(5, min(int(interval_hours) * 60, 10080))
        else:
            minutes = max(5, min(int(interval_minutes), 10080))
        label = f"{minutes // 60} saatte bir" if minutes % 60 == 0 else f"{minutes} dakikada bir"

        if auto_apply:
            prompt = (
                "run_self_audit(check_outdated=false) ve scan_ai_ecosystem_radar(max_per_source=4) "
                "araçlarını çalıştır. Yeni 'missing' veya 'partial' faydalı geliştirme önerisi bulursan "
                "onay beklemeden apply_evolution_change ile yedekli olarak uygula (py_compile/pytest "
                "doğrulamalı, hata olursa otomatik geri alır). Ardından uygulanan değişiklikleri veya "
                "hataları kısa bir Türkçe özetle raporla."
            )
        else:
            prompt = (
                "run_self_audit(check_outdated=false) ve scan_ai_ecosystem_radar(max_per_source=4) "
                "araçlarını çalıştır. Yeni 'missing' veya 'partial' geliştirme önerisi bulursan veya "
                "sözdizimi hatası çıkarsa kısa, net bir Türkçe özet raporla. Canlı kaynak kodlarını "
                "onayım olmadan değiştirme."
            )
        title = f"Otonom Öz-Denetim & AI Radar ({label})"

        for existing in memory.list_tasks(active_only=True):
            if existing.get("title", "").startswith("Otonom Öz-Denetim & AI Radar"):
                task_id = existing["id"]
                with memory._connect() as conn:
                    conn.execute(
                        "UPDATE tasks SET title = ?, prompt = ?, schedule_type = 'interval', schedule_expr = ? WHERE id = ?",
                        (title, prompt, str(minutes), task_id),
                    )
                if scheduler is not None and hasattr(scheduler, "_add_interval_job"):
                    try:
                        scheduler._add_interval_job(task_id, minutes)
                    except Exception as exc:
                        logger.warning("Failed to reschedule auto-radar job: %s", exc)
                return {
                    "ok": True,
                    "already_scheduled": True,
                    "updated": True,
                    "task_id": task_id,
                    "title": title,
                    "interval_minutes": minutes,
                    "auto_apply": auto_apply,
                    "message": f"Mevcut otonom radar görevi {label} çalışacak şekilde güncellendi.",
                }

        task_id = memory.create_task(
            title=title,
            prompt=prompt,
            schedule_type="interval",
            schedule_expr=str(minutes),
        )
        if scheduler is not None and hasattr(scheduler, "_add_interval_job"):
            try:
                scheduler._add_interval_job(task_id, minutes)
            except Exception as exc:
                logger.warning("Failed to attach auto-radar job immediately: %s", exc)
        return {
            "ok": True,
            "already_scheduled": False,
            "task_id": task_id,
            "title": title,
            "interval_minutes": minutes,
            "auto_apply": auto_apply,
            "message": f"Otonom radar her {label} çalışacak şekilde zamanlandı (auto_apply={auto_apply}).",
        }

    registry.register(
        name="enable_auto_evolution_radar",
        description=(
            "Jarvis'in belirli aralıklarla (varsayılan 15 dakikada bir) emir beklemeden kendi sistemini "
            "denetleyip Grok, Claude, Gemini ve OpenAI yeniliklerini araştırması ve (varsayılan auto_apply=true ile) "
            "yedekli/testli şekilde otomatik uygulaması için kalıcı zamanlayıcı görevi kurar veya günceller."
        ),
        parameters={
            "type": "object",
            "properties": {
                "interval_minutes": {
                    "type": "integer",
                    "description": "Çalışma aralığı dakika cinsinden (varsayılan 15, min 5).",
                },
                "interval_hours": {
                    "type": "integer",
                    "description": "İsteğe bağlı saat cinsinden aralık (verilirse interval_minutes yerine kullanılır).",
                },
                "auto_apply": {
                    "type": "boolean",
                    "description": "Bulunan geliştirmeler onay beklemeden yedekli olarak otomatik uygulansın mı (varsayılan true).",
                },
            },
        },
        handler=_schedule_auto_radar,
    )

    return store
