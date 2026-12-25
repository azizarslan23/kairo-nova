"""Unit tests for K.A.I.R.O. Live Operator Engine (tools/skydive_engine.py)."""

from config import Settings
from tools.registry import ToolRegistry
from tools.skydive_engine import VegaLiveController, register_skydive_tools


def test_vega_live_controller_modes_and_safety():
    settings = Settings()
    ctrl = VegaLiveController(settings)

    st = ctrl.status()
    assert st["ok"] is True
    assert st["assistant"] == "K.A.I.R.O."
    assert st["privacy_ram_only"] is True

    updated = ctrl.set_mode(
        speed_mode="fastest",
        mouse_speed=1.8,
        input_mode="voice",
        review_pause_seconds=3.0,
    )
    assert updated["speed_mode"] == "fastest"
    assert updated["mouse_speed"] == 1.8
    assert updated["input_mode"] == "voice"
    assert updated["review_pause_seconds"] == 3.0

    # Tier-1 safety guard flags risky keywords
    flag = ctrl.tier1_safety_check("dosyayı kalıcı delete et")
    assert flag["flagged"] is True
    assert flag["keyword"] == "delete"

    safe = ctrl.tier1_safety_check("not defterini aç")
    assert safe["flagged"] is False

    # Emergency stop & reset
    stopped = ctrl.trigger_emergency_stop("test stop")
    assert stopped["aborted"] is True
    assert ctrl.abort_event.is_set() is True

    reset = ctrl.reset_stop()
    assert reset["aborted"] is False
    assert ctrl.abort_event.is_set() is False


def test_skydive_tools_registered():
    settings = Settings()
    registry = ToolRegistry()
    register_skydive_tools(registry, settings)
    names = set(registry.list_names())
    expected = {
        "vega_live_stream",
        "vega_overlay_circle",
        "vega_overlay_arrow",
        "vega_overlay_text",
        "vega_overlay_clear",
        "vega_set_live_mode",
        "vega_emergency_stop",
    }
    assert expected.issubset(names)
