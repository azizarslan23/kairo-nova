"""Unit tests for tools/jarvis_pro_suite.py (offline-safe)."""

from __future__ import annotations

from pathlib import Path

from config import Settings
from core.memory import MemoryStore
from tools.jarvis_pro_suite import (
    JarvisProStore,
    clipboard_history_tool,
    compress_context_output,
    find_local_media,
    get_execution_analytics,
    index_and_search_files,
    manage_tool_hooks,
    manage_workflow_macro,
    register_jarvis_pro_tools,
    track_api_quota_event,
)
from tools.registry import ToolRegistry


def test_register_all_10_pro_tools(tmp_path: Path) -> None:
    registry = ToolRegistry()
    settings = Settings()
    memory = MemoryStore(tmp_path / "pro.db")
    register_jarvis_pro_tools(registry, settings, memory)
    names = set(registry.list_names())
    expected = {
        "check_local_llm_servers",
        "index_and_search_files",
        "manage_workflow_macro",
        "compress_context_output",
        "get_execution_analytics",
        "manage_tool_hooks",
        "clipboard_history_tool",
        "inspect_top_processes",
        "find_local_media",
        "track_api_quota_event",
    }
    assert expected.issubset(names)


def test_file_index_and_media_search(tmp_path: Path) -> None:
    memory = MemoryStore(tmp_path / "idx.db")
    store = JarvisProStore(memory)
    doc = tmp_path / "notlar.md"
    doc.write_text("Jarvis otonom proje plani ve notlari", encoding="utf-8")
    song = tmp_path / "test_track.mp3"
    song.write_bytes(b"fake")

    idx_res = index_and_search_files(store, action="index", directory=str(tmp_path))
    assert idx_res["ok"] is True and idx_res["indexed_count"] >= 2

    srch = index_and_search_files(store, action="search", query="otonom")
    assert len(srch["results"]) == 1
    assert srch["results"][0]["name"] == "notlar.md"

    media = find_local_media(query="track", directory=str(tmp_path))
    assert media["ok"] is True and media["count"] == 1


def test_macros_hooks_clipboard_analytics_quota_compress(tmp_path: Path) -> None:
    memory = MemoryStore(tmp_path / "ops.db")
    store = JarvisProStore(memory)

    m_create = manage_workflow_macro(store, action="create", name="sabah", description="Sabah rutini", steps=["brifing", "piyasa"])
    assert m_create["ok"] is True
    assert len(manage_workflow_macro(store, action="list")["macros"]) == 1

    h_add = manage_tool_hooks(store, action="add", tool_pattern="run_*", phase="pre", hook_action="log")
    assert h_add["ok"] is True
    assert len(manage_tool_hooks(store, action="list")["hooks"]) == 1

    c_save = clipboard_history_tool(store, action="save", content="mail: test@jarvis.local", tag="email")
    assert c_save["ok"] is True
    c_tr = clipboard_history_tool(store, action="transform", content="iletisim test@jarvis.local", transform="emails")
    assert c_tr["result"] == ["test@jarvis.local"]

    get_execution_analytics(store, action="log", tool_name="grok_deep_search", status="ok", duration_ms=120)
    get_execution_analytics(store, action="log", tool_name="post_tweet", status="error", duration_ms=80)
    stats = get_execution_analytics(store, action="summary")
    assert stats["total_calls"] == 2
    assert stats["success_rate_pct"] == 50.0

    track_api_quota_event(store, action="record", provider="gemini", status_code=429, detail="rate limit")
    q_stats = track_api_quota_event(store, action="summary")
    assert q_stats["providers"]["gemini"]["errors_last_hour"] == 1

    bulky = "\n".join([f"log line {i}" for i in range(60)] + ["ERROR: connection timeout"] + [f"tail {i}" for i in range(15)])
    comp = compress_context_output(bulky, max_chars=450)
    assert comp["compressed"] is True
    assert "ERROR: connection timeout" in comp["text"]
