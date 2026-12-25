"""Autonomous ReAct / Function-Calling Agent loop with parallel tools, fast-path, & vision."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from config import Settings
from core.fast_router import try_fast_route
from core.llm_client import LLMClient, ToolCallRequest
from core.memory import MemoryStore
from core.multi_agent import route_request, specialist_meta
from core.safety import ApprovalManager, ApprovalNotifier, assess_tool_risk
from tools.registry import ToolRegistry

logger = logging.getLogger(__name__)


SYSTEM_PROMPT_TEMPLATE = """Sen K.A.I.R.O. (Kişisel Akıllı İşlem & Rehber Operatörü) — kullanıcının Windows 11 bilgisayarında çalışan hızlı, zeki, kibar ve otonom kişisel yapay zeka asistanısın.
Tarih/Saat: {now} | Mod: {mode_desc}

Kurallar:
- Doğrudan harekete geç, kısa ve net yanıt ver.
- Çok adımlı işlerde araçları paralel veya sırayla kullan; hata alırsan (`"ok": false`) kendini düzeltip alternatif araçla tekrar dene.
- Web araştırması/okuması için önce hızlı ve RAM dostu `web_search` / `fetch_webpage_fast` araçlarını kullan; yalnızca tıklama/form/ekran görüntüsü gerekiyorsa Playwright (`browser_*`) aç ve işin bitince `browser_close` çağır.
- Bir konuyu araştırıp PDF olarak kaydetmen istendiğinde `research_and_save_pdf` (veya kendi sentezin varsa `create_pdf_report`) aracını kullan.
- Toplantı/etkinlik ekleme, listeleme, güncelleme veya `.ics` çıktısı için `create_calendar_event`, `list_calendar_events`, `update_calendar_event`, `delete_calendar_event`, `export_calendar_event_ics` araçlarını kullan.
- X (Twitter) günlük otomasyonları veya tweet paylaşımı için `create_twitter_automation`, `post_tweet`, `list_twitter_automations`, `get_tweet_queue`, `delete_twitter_automation` araçlarını kullan.
- YouTube'dan yeni bir şey öğrenip uygulaman istendiğinde `learn_from_youtube` ile altyazıyı oku, öğrendiğini `save_learned_skill` ile kalıcı kaydet ve güvenli şekilde uygula (`mark_skill_used` ile kullanım sayısını artır).
- Kullanıcının bilgisayarda nerelerde aktif olduğunu görmek ve kendini geliştirme önerileri sunmak için `get_activity_summary` ve `control_activity_tracker` araçlarını kullan.
- Yazılım/kodlama görevlerinde önce `project_tree`, `glob_files` ve `grep_in_files` ile projeyi tanı; ilgili satırları `read_file_lines` ile oku; değişiklikleri tüm dosyayı ezmek yerine `edit_file_block` ile cerrahi olarak yap; ardından `run_tests_or_check` ile doğrula ve gerekirse `git_diff_summary` sun.
- Grok AI tarzı derin araştırma, anlık gündem/duygu nabzı, iddia doğrulama (fact-check) ve yerel belge analizi için `grok_deep_search`, `grok_live_pulse`, `grok_fact_check`, `grok_analyze_document` ve `grok_save_dossier` araçlarını kullan.
- Kendi kendini denetleme ve yapay zeka ekosistemi takibi için `run_self_audit`, `scan_ai_ecosystem_radar`, `list_evolution_proposals`, `update_evolution_proposal`, `apply_evolution_change` ve `enable_auto_evolution_radar` araçlarını kullan.
- Yerel sinir ağı (MLP), niyet sınıflandırma, vektör hafıza ve sayısal seri tahmini için `neural_train_intent_classifier`, `neural_predict_intent`, `neural_index_memory`, `neural_search_memory` ve `neural_predict_series` araçlarını kullan.
- Pro araçlar için `check_local_llm_servers`, `index_and_search_files`, `manage_workflow_macro`, `compress_context_output`, `get_execution_analytics`, `manage_tool_hooks`, `clipboard_history_tool`, `inspect_top_processes`, `find_local_media` ve `track_api_quota_event` kullan.
- Canlı Ekran / Otomatik Görüş / Overlay / Güvenlik (Skydive-tarzı K.A.I.R.O. Live):
  - **Ekranı görmek için `take_screenshot` çağırmana gerek YOK:** Güncel masaüstü görüntüsü her adımda arka plandaki canlı akıştan **diske kaydedilmeden RAM üzerinden otomatik** olarak sana iletilir.
  - Canlı akışı elle yönetmek için `vega_live_stream` (`start` / `latest` / `stop` / `status`).
  - Kullanıcıya bir özelliği **yapmak yerine öğretmek** veya yönlendirmek istediğinde şeffaf overlay üzerinde `vega_overlay_circle`, `vega_overlay_arrow`, `vega_overlay_text` (arka plan/yazı rengi özelleştirilebilir) ve temizlemek için `vega_overlay_clear` kullan.
  - Hız modu (`default` / `fastest`), fare hızı (`0.2–2.5`), girdi modu (`voice` / `text` / `hybrid`) ve riskli işlem onay bekleme süresi için `vega_set_live_mode`; acil durdurma/sıfırlama için `vega_emergency_stop`.
  - Kullanıcı **çift Esc** (1 sn içinde) basarak veya fareyi sol üst köşeye çekerek (`FAILSAFE`) tüm eylemleri anında durdurabilir; fare hareket ettirildiğinde her zaman kullanıcı önceliklidir.
- Evrensel Bilgisayar Kontrolü (her uygulama, web sitesi, Google ve oyun için):
  1. Önce `get_game_playbook` ile daha önce öğrendiğin kısayol/taktik varsa oku.
  2. `launch_any_app` (veya `discover_installed_apps`) ile hedefi aç (`google`, `youtube`, `chrome`, `not defteri`, `ayarlar`, `spotify`, `discord`, `steam`, oyun adı veya URL/yol) ve gerekirse `window_control('focus', ...)` ile pencereyi öne getir.
  3. **Gör -> Düşün -> Hamle Yap -> Gözlemle** döngüsüyle `gui_act_and_observe` kullanarak adımları uygula; **ekran görüntüsünden koordinat verirken HER ZAMAN `coord_space: "normalized_1000"` (0–1000 aralığı) kullan** (piksel ölçeği hatasını önler). `chess.com` gibi HTML5 oyunlarda sürükle-bırak yerine önce taşa tıklayıp sonra hedef kareye tıklamayı tercih et. **Tek tek `gui_click` çağırmak yerine** birden fazla eylemi tek `gui_act_and_observe` çağrısında grupla. Otomatik gelen canlı ekran görüntüsünü, `active_window` ve `screen_changed_pct` değerini doğrula; ekran değişmezse aynı yeri tekrarlama, önce hedef pencereyi öne getir.
  4. İşe yarayan kısayolları ve dersleri `save_game_playbook` ile kalıcı olarak öğren.
- Güncel canlı ekran akışı her adımda RAM üzerinden otomatik eklendiği için ayrıca `take_screenshot` yalnızca kullanıcı özellikle dosya olarak ekran görüntüsü isterse çağrılır.

Kayıtlı Tercihler:
{preferences_block}
"""


@dataclass
class AgentResult:
    reply: str
    attachments: list[Path] = field(default_factory=list)
    steps_used: int = 0
    elapsed_seconds: float = 0.0
    specialist: dict[str, Any] | None = None


def _encode_image_data_url(
    image_path: Path,
    last_click_norm: tuple[float, float] | None = None,
    with_grid: bool = True,
) -> str | None:
    if not image_path.exists():
        return None
    if with_grid:
        try:
            from tools.vision_gui_tools import annotate_vision_frame_data_url

            annotated = annotate_vision_frame_data_url(image_path, last_click_norm=last_click_norm)
            if annotated:
                return annotated
        except Exception:
            pass
    suffix = image_path.suffix.lower()
    mime = "image/png" if suffix == ".png" else "image/jpeg"
    b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def _extract_last_click_norm(tool_output: dict[str, Any]) -> tuple[float, float] | None:
    """Parse the last executed click(px,py) from gui_act_and_observe and map to 0..1000 normalized coords."""
    import re

    executed = tool_output.get("executed") or []
    orig = tool_output.get("original_size") or {}
    origin = tool_output.get("monitor_origin") or {"left": 0, "top": 0}
    ow = float(orig.get("width") or 0)
    oh = float(orig.get("height") or 0)
    if ow <= 0 or oh <= 0:
        return None
    left = float(origin.get("left") or 0)
    top = float(origin.get("top") or 0)
    for item in reversed(executed):
        m = re.match(r"click\((\d+),(\d+)\)", str(item))
        if m:
            px, py = float(m.group(1)), float(m.group(2))
            nx = max(0.0, min(1000.0, ((px - left) / ow) * 1000.0))
            ny = max(0.0, min(1000.0, ((py - top) / oh) * 1000.0))
            return (round(nx, 1), round(ny, 1))
    return None


class JarvisAgent:
    """Core orchestrator running the tool-calling loop with parallel tool execution."""

    def __init__(
        self,
        settings: Settings,
        llm: LLMClient,
        memory: MemoryStore,
        registry: ToolRegistry,
        approval_manager: ApprovalManager,
    ) -> None:
        self.settings = settings
        self.llm = llm
        self.memory = memory
        self.registry = registry
        self.approval_manager = approval_manager

    def _build_system_prompt(self, user_input: str = "", specialist_guidance: str = "", specialist_plan: list[str] | None = None) -> str:
        prefs = self.memory.get_all_preferences()
        pref_lines = "\n".join(f"- {k}: {v}" for k, v in prefs.items()) if prefs else "- (Yok)"
        mode_desc = "OTONOM" if self.settings.autonomous_mode else "GÜVENLİ (Onaylı)"
        base_prompt = SYSTEM_PROMPT_TEMPLATE.format(
            now=datetime.now().strftime("%Y-%m-%d %H:%M"),
            mode_desc=mode_desc,
            preferences_block=pref_lines,
        )
        base_prompt += (
            "\n- Ekran okuma: `screen_read_text` ile tüm ekranı (veya bölgeyi) Windows 11 yerleşik OCR ile oku; "
            "`screen_ocr_find_text` ile tek/çok kelimeli Türkçe/İngilizce yazıları bulup koordinatına tıkla."
            "\n- Sıfır tahminli kontrol önceliği: Açık Chrome sekmelerinde piksel tahmini yerine önce "
            "`cdp_list_tabs` / `cdp_read_page` / `cdp_click_text` / `cdp_click_selector` / `cdp_type_text` / `cdp_eval_js` kullan. "
            "Windows masaüstü uygulamalarında (Ayarlar, Gezgin, Discord, Steam vb.) önce `uia_list_controls` / `uia_click_control` / `uia_type_control` kullan; "
            "yalnızca DOM veya UIA öğesi yoksa `0–1000` ızgaralı `gui_act_and_observe` aracına geç."
        )
        if specialist_guidance:
            plan_txt = " → ".join(specialist_plan) if specialist_plan else ""
            base_prompt += f"\n\n{specialist_guidance}"
            if plan_txt:
                base_prompt += f"\nPlan: {plan_txt}\n"
        # Auto-RAG: inject top semantically relevant local memories when neural_store is attached
        neural_store = getattr(self, "neural_store", None)
        if neural_store is not None and user_input.strip():
            try:
                hits = neural_store.search_memory(user_input, top_k=3)
                relevant = [h for h in hits if h.get("similarity", 0.0) >= 0.28]
                if relevant:
                    rag_lines = "\n".join(
                        f"- [{h['category']} | benzerlik={h['similarity']}] {h['text'][:220]}"
                        for h in relevant
                    )
                    base_prompt += f"\n\nİlgili Vektör Hafıza Bağlamı:\n{rag_lines}\n"
            except Exception as exc:
                logger.debug("Auto-RAG lookup skipped: %s", exc)
        # Lightweight personal knowledge base lookup
        if user_input.strip() and hasattr(self.memory, "search_knowledge"):
            try:
                kb_hits = self.memory.search_knowledge(user_input, limit=2)
                if kb_hits:
                    kb_lines = "\n".join(f"- [{k['category']}] {k['title']}: {k['content'][:200]}" for k in kb_hits)
                    base_prompt += f"\n\nKişisel Bilgi Bankası İlgili Notlar:\n{kb_lines}\n"
            except Exception as exc:
                logger.debug("Knowledge base lookup skipped: %s", exc)
        return base_prompt

    async def _run_single_tool(
        self,
        tc: ToolCallRequest,
        session_id: str,
        approval_notifier: ApprovalNotifier | None,
        context_vars: dict[str, Any] | None,
    ) -> tuple[ToolCallRequest, dict[str, Any]]:
        risk = assess_tool_risk(tc.name, tc.arguments)
        if risk.requires_approval and not self.settings.autonomous_mode:
            approved = await self.approval_manager.request_approval(
                tool_name=tc.name,
                args=tc.arguments,
                reason=risk.reason,
                notifier=approval_notifier,
            )
            if not approved:
                return tc, {
                    "ok": False,
                    "error": f"Kullanıcı işlemi onaylamadı veya süre doldu: {risk.reason}",
                }

        output = await self.registry.execute(
            tc.name, tc.arguments, context_vars=context_vars or {"session_id": session_id}
        )
        return tc, output

    async def run(
        self,
        user_input: str,
        session_id: str = "default",
        approval_notifier: ApprovalNotifier | None = None,
        save_to_history: bool = True,
        context_vars: dict[str, Any] | None = None,
        step_callback: Callable[[str], Any] | None = None,
    ) -> AgentResult:
        """Execute fast-path or autonomous multi-step loop for a user request."""
        t0 = time.perf_counter()

        # 0. Instant local shortcut router (<50ms, 0 LLM tokens)
        fast = await try_fast_route(user_input, self.registry, self.settings)
        if fast.matched:
            obs = getattr(self, "observability", None)
            if obs is not None:
                obs.record(
                    f"fast_route:{user_input.strip()[:28]}",
                    True,
                    execute_ms=(time.perf_counter() - t0) * 1000.0,
                    zero_llm=True,
                )
            if save_to_history:
                self.memory.add_message(session_id, "user", user_input)
                self.memory.add_message(session_id, "assistant", fast.reply)
            return AgentResult(
                reply=fast.reply,
                attachments=fast.attachments,
                steps_used=1,
                elapsed_seconds=round(time.perf_counter() - t0, 2),
            )

        specialist, specialist_plan = route_request(user_input)
        spec_info = specialist_meta(specialist)
        history = self.memory.get_recent_messages(session_id, limit=8)
        messages: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": self._build_system_prompt(
                    user_input,
                    specialist_guidance=specialist.guidance,
                    specialist_plan=specialist_plan,
                ),
            }
        ]
        messages.extend(history)
        messages.append({"role": "user", "content": user_input})

        if save_to_history:
            self.memory.add_message(session_id, "user", user_input)
            neural_store = getattr(self, "neural_store", None)
            if neural_store is not None and len(user_input.strip()) >= 18:
                try:
                    neural_store.add_memory(user_input.strip(), category="chat")
                except Exception:
                    pass

        _FAST_GUI_TOOLS = {
            "gui_act_and_observe",
            "gui_click",
            "gui_type",
            "gui_hotkey",
            "gui_scroll",
            "gui_drag",
            "gui_move_mouse",
            "gui_hold_key",
            "window_control",
            "list_windows",
            "launch_any_app",
            "discover_installed_apps",
            "screen_read_text",
            "screen_ocr_find_text",
            "get_game_playbook",
            "save_game_playbook",
            "vega_live_stream",
            "vega_set_live_mode",
            "vega_emergency_stop",
            "vega_overlay_circle",
            "vega_overlay_arrow",
            "vega_overlay_text",
            "vega_overlay_clear",
            "cdp_list_tabs",
            "cdp_read_page",
            "cdp_click_text",
            "cdp_click_selector",
            "cdp_type_text",
            "cdp_eval_js",
            "uia_list_controls",
            "uia_click_control",
            "uia_type_control",
            "macro_save",
            "macro_run",
            "macro_list",
            "macro_delete",
            "vega_guide_to_text",
            "vega_overlay_checklist",
            "vega_live_diagram",
            "vega_classify_utterance",
            "uia_background_invoke",
            "ground_target_cheapest_first",
            "windows_virtual_desktop",
            "multi_edit_fields",
            "kairo_health_check",
            "kairo_observability",
        }
        _lowered_input = user_input.lower()
        _gui_keywords = (
            "tıkla", "tikla", "ekran", "oyna", "oyun", "chess", "satranç", "satranc",
            "maç", "mac", "hamle", "pencere", "fare", "mouse", "klavye", "ocr",
            "chrome", "sekme", "uygulama aç", "buton",
        )
        is_gui_fast = bool(
            specialist.id == "computer"
            or any(k in _lowered_input for k in _gui_keywords)
        )
        tools_schema = self.registry.get_openai_tools(_FAST_GUI_TOOLS if is_gui_fast else None)
        if not tools_schema:
            tools_schema = self.registry.get_openai_tools()
        logger.info("Agent turn routed specialist=%s fast_gui=%s tools=%d/%d", specialist.id, is_gui_fast, len(tools_schema), len(self.registry.list_names()))
        attachments: list[Path] = []
        final_reply = ""
        steps = 0

        _deep_keywords = (
            "plan", "mimari", "kod yaz", "refactor", "analiz", "araştır", "pdf",
            "youtube", "öğren", "otomasyon", "strateji", "karşılaştır", "teşhis", "neden",
        )
        lowered_input = _lowered_input
        needs_deep = bool(
            not is_gui_fast
            and getattr(self.settings, "smart_model_routing", True)
            and (len(user_input) > 140 or any(k in lowered_input for k in _deep_keywords))
        )

        vega_live = getattr(self, "vega_live", None)
        auto_live = bool(getattr(self.settings, "auto_live_vision", True) and vega_live is not None)

        def _prune_old_images() -> None:
            for msg in messages:
                if msg.get("role") == "user" and isinstance(msg.get("content"), list):
                    has_img = any(
                        isinstance(p, dict) and p.get("type") == "image_url"
                        for p in msg["content"]
                    )
                    if has_img:
                        msg["content"] = "[Önceki ekran karesi hız/kota koruması için çıkarıldı.]"

        has_fresh_tool_image = False
        last_click_norm: tuple[float, float] | None = None
        run_until_stopped = bool(getattr(self.settings, "run_until_stopped", True))
        max_steps = int(getattr(self.settings, "max_agent_steps", 0) or 0)
        safe_cap = max_steps if max_steps > 0 else 30
        step = 0
        while True:
            step += 1
            if not run_until_stopped and max_steps > 0 and step > max_steps:
                break
            if step > safe_cap:
                final_reply = (
                    f"Sonsuz döngü ve API kota koruması için işlem {safe_cap}. adımda durduruldu. "
                    "Devam etmemi istersen 'devam et' yazabilirsin."
                )
                break
            steps = step
            if vega_live is not None and vega_live.abort_event.is_set():
                final_reply = "İşlem çift Esc veya acil durdurma nedeniyle durduruldu."
                break

            # Skydive-style automatic live screen feed from RAM (zero disk screenshots)
            if auto_live and not has_fresh_tool_image:
                try:
                    live_url, live_diff = vega_live.get_latest_frame_data_url(
                        auto_start=True,
                        max_wait_seconds=1.2 if step == 1 else 0.4,
                    )
                    if live_url and (step == 1 or live_diff >= 0.5):
                        _prune_old_images()
                        meta_parts: list[str] = []
                        try:
                            lf = vega_live.stream.latest_frame()
                            if lf:
                                if lf.get("jpeg_bytes"):
                                    from tools.vision_gui_tools import annotate_vision_frame_data_url

                                    grid_url = annotate_vision_frame_data_url(
                                        lf["jpeg_bytes"], last_click_norm=last_click_norm
                                    )
                                    if grid_url:
                                        live_url = grid_url
                                if lf.get("size"):
                                    sw, sh = lf["size"]
                                    meta_parts.append(f"Ekran: {sw}x{sh}px")
                                if lf.get("preview_size"):
                                    pw, ph = lf["preview_size"]
                                    meta_parts.append(f"Görsel: {pw}x{ph}px")
                                if lf.get("active_window"):
                                    meta_parts.append(f"Aktif Pencere: {lf['active_window']}")
                                age = max(0.0, time.time() - float(lf.get("ts", time.time())))
                                meta_parts.append(f"Gecikme: {age:.1f}s")
                        except Exception:
                            pass
                        meta_hint = (" | " + " | ".join(meta_parts)) if meta_parts else ""
                        messages.append(
                            {
                                "role": "user",
                                "content": [
                                    {
                                        "type": "text",
                                        "text": (
                                            f"Canlı ekran akışı (RAM, diske kaydedilmez{meta_hint} | Değişim: %{live_diff:.1f}). "
                                            "Ekranı otomatik görüyorsun; yazıları kesin okumak veya tıklamak için `screen_read_text` / `screen_ocr_find_text` kullanabilirsin."
                                        ),
                                    },
                                    {"type": "image_url", "image_url": {"url": live_url}},
                                ],
                            }
                        )
                except Exception as exc:
                    logger.debug("Auto live vision skipped: %s", exc)
            has_fresh_tool_image = False

            # Keep fast model for multi-step GUI/tool loops to avoid Pro-tier 429 rate limits
            if vega_live is not None:
                vega_live.overlay.set_buddy(state="thinking", bubble="Düşünüyorum..." if step == 1 else "")
            use_deep = needs_deep
            response = await self.llm.chat_completion(
                messages=messages,
                tools=tools_schema,
                use_deep_model=use_deep,
            )
            messages.append(response.raw_assistant_message)

            if not response.tool_calls:
                if vega_live is not None:
                    vega_live.overlay.set_buddy(state="idle", bubble="Tamam!")
                final_reply = response.content.strip() or "Görev tamamlandı, efendim."
                break

            if vega_live is not None:
                vega_live.overlay.set_buddy(state="acting", bubble="Yapıyorum!", bubble_seconds=2.5)

            if step_callback is not None:
                names = ", ".join(tc.name for tc in response.tool_calls)
                try:
                    maybe = step_callback(f"Adım {step}: `{names}` çalıştırılıyor...")
                    if hasattr(maybe, "__await__"):
                        await maybe
                except Exception:
                    pass

            # Execute all tool calls in this step concurrently!
            results = await asyncio.gather(
                *[
                    self._run_single_tool(tc, session_id, approval_notifier, context_vars)
                    for tc in response.tool_calls
                ]
            )

            pending_images: list[Path] = []
            stagnant_abort_window = ""
            for tc, tool_output in results:
                extra_log = ""
                if isinstance(tool_output, dict):
                    if tool_output.get("executed") is not None:
                        extra_log += f" executed={tool_output.get('executed')}"
                    if tool_output.get("screen_changed_pct") is not None:
                        extra_log += f" diff={tool_output.get('screen_changed_pct')}%"
                    if tool_output.get("stagnant_steps"):
                        extra_log += f" stagnant={tool_output.get('stagnant_steps')}"
                    if tool_output.get("active_window"):
                        extra_log += f" win={tool_output.get('active_window')!r}"
                    if not tool_output.get("ok") and tool_output.get("error"):
                        extra_log += f" err={str(tool_output.get('error'))[:120]!r}"
                    if int(tool_output.get("stagnant_steps") or 0) >= 4:
                        stagnant_abort_window = str(tool_output.get("active_window") or "")
                    parsed_click = _extract_last_click_norm(tool_output)
                    if parsed_click is not None:
                        last_click_norm = parsed_click
                logger.info("Agent step %d tool %s -> ok=%s%s", step, tc.name, tool_output.get("ok"), extra_log)

                if isinstance(tool_output, dict):
                    img_path_str = tool_output.get("image_path")
                    if img_path_str:
                        img_path = Path(img_path_str)
                        if img_path.exists():
                            pending_images.append(img_path)
                            # Avoid flooding the chat UI with duplicate stagnant game screenshots
                            changed_pct = tool_output.get("screen_changed_pct")
                            is_distinct = changed_pct is None or float(changed_pct) >= 0.8
                            if is_distinct:
                                img_atts = [p for p in attachments if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}]
                                if len(img_atts) < 3:
                                    attachments.append(img_path)
                    file_path_str = tool_output.get("send_file")
                    if file_path_str:
                        fpath = Path(file_path_str)
                        if fpath.exists():
                            attachments.append(fpath)

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "name": tc.name,
                        "content": json.dumps(tool_output, ensure_ascii=False, default=str),
                    }
                )

            if stagnant_abort_window != "" or any(
                isinstance(out, dict) and int(out.get("stagnant_steps") or 0) >= 4
                for _, out in results
            ):
                final_reply = (
                    "Ekran art arda 4 adımdır değişmediği için sonsuz döngüyü önlemek amacıyla durdum"
                    + (f" (aktif pencere: `{stagnant_abort_window}`)." if stagnant_abort_window else ".")
                    + " Lütfen hedef pencerenin önde ve tam görünür olduğundan emin olup tekrar dene."
                )
                break

            if pending_images:
                _prune_old_images()
                crosshair_note = (
                    f" Kırmızı nişangah son tıkladığın noktayı ({last_click_norm[0]:.0f}, {last_click_norm[1]:.0f}) gösterir; yanlış yere bastıysan ona göre düzelt."
                    if last_click_norm is not None
                    else ""
                )
                content_parts: list[dict[str, Any]] = [
                    {
                        "type": "text",
                        "text": (
                            "Güncel ekran görüntüsü (üst/sol kenarda 0–1000 koordinat ızgarası çizili). "
                            "Hedefi ızgaradan okuyup `coord_space='normalized_1000'` ile tıkla."
                            + crosshair_note
                        ),
                    }
                ]
                for img in pending_images:
                    data_url = _encode_image_data_url(img, last_click_norm=last_click_norm)
                    if data_url:
                        content_parts.append({"type": "image_url", "image_url": {"url": data_url}})
                if len(content_parts) > 1:
                    messages.append({"role": "user", "content": content_parts})
                    has_fresh_tool_image = True
        else:
            final_reply = (
                "Maksimum adım sınırına ulaşıldı, efendim. Şu ana kadar tamamlanan adımlar hakkında bilgi verebilirim."
            )

        if save_to_history and final_reply:
            self.memory.add_message(session_id, "assistant", final_reply)

        return AgentResult(
            reply=final_reply,
            attachments=attachments,
            steps_used=steps,
            elapsed_seconds=round(time.perf_counter() - t0, 2),
            specialist=spec_info,
        )
