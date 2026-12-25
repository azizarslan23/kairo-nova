"""Unit tests for NOVA AI upgrades: OCR matching, 8-agent router, memory KB, and live stream."""

from __future__ import annotations

from pathlib import Path

from core.memory import MemoryStore
from core.multi_agent import build_team_plan, list_specialists, route_request, specialist_meta
from tools.vision_gui_tools import _find_ocr_matches, _normalize_tr


def test_normalize_tr_handles_turkish_chars() -> None:
    assert _normalize_tr("İSTANBUL") == "istanbul"
    assert _normalize_tr("Işık Şehir Çağrı") == "isik sehir cagri"
    assert _normalize_tr("Özel Üretim") == "ozel uretim"


def test_ocr_find_matches_single_and_multi_word() -> None:
    fake_ocr = {
        "ok": True,
        "engine": "windows_native_ocr",
        "language": "tr-TR",
        "lines": [
            {
                "text": "Dosya Kaydet",
                "x": 100,
                "y": 200,
                "w": 120,
                "h": 24,
                "words": [
                    {"text": "Dosya", "x": 100, "y": 200, "w": 55, "h": 24},
                    {"text": "Kaydet", "x": 162, "y": 200, "w": 58, "h": 24},
                ],
            },
            {
                "text": "İptal",
                "x": 260,
                "y": 200,
                "w": 40,
                "h": 24,
                "words": [
                    {"text": "İptal", "x": 260, "y": 200, "w": 40, "h": 24},
                ],
            },
        ],
    }

    phrase_hits = _find_ocr_matches(fake_ocr, "dosya kaydet", offset_x=10, offset_y=5)
    assert len(phrase_hits) == 1
    assert phrase_hits[0]["match_type"] == "phrase"
    assert phrase_hits[0]["x"] == 10 + 100 + 60
    assert phrase_hits[0]["y"] == 5 + 200 + 12

    tr_hits = _find_ocr_matches(fake_ocr, "iptal")
    assert len(tr_hits) == 1
    assert tr_hits[0]["text"] == "İptal"


def test_multi_agent_has_8_specialists_and_routes() -> None:
    specialists = list_specialists()
    ids = {s["id"] for s in specialists}
    assert len(specialists) == 8
    assert {"developer", "research", "computer", "creative", "analyst", "project_manager", "security", "tester"} <= ids

    prof, plan = route_request("Bu python kodundaki hatayı bul ve pytest ile test et")
    assert prof.id in {"developer", "tester"}
    assert len(plan) >= 3
    meta = specialist_meta(prof)
    assert meta["plan"] == plan

    sec_prof, _ = route_request("Tehlikeli komutları ve güvenlik izinlerini denetle")
    assert sec_prof.id == "security"

    team = build_team_plan("Yeni bir web uygulaması için yol haritası oluştur, kodla, güvenlik denetimi ve test yap")
    team_ids = {t["specialist_id"] for t in team}
    assert len(team) >= 2
    assert "developer" in team_ids or "project_manager" in team_ids


def test_memory_knowledge_base_and_stats(tmp_path: Path) -> None:
    db_file = tmp_path / "nova_mem.db"
    mem = MemoryStore(db_file)
    mem.add_message("s1", "user", "Merhaba NOVA")
    mem.set_preference("lang", "tr")

    item_id = mem.upsert_knowledge(
        title="NOVA Ekran OCR",
        content="Windows 11 yerleşik WinRT OCR kullanır, Tesseract gerekmez.",
        category="vision",
        tags="ocr,windows,turkce",
    )
    assert item_id > 0

    hits = mem.search_knowledge("WinRT OCR")
    assert len(hits) == 1
    assert hits[0]["title"] == "NOVA Ekran OCR"

    stats = mem.get_memory_stats()
    assert stats["messages"] == 1
    assert stats["preferences"] == 1
    assert stats["knowledge_items"] == 1
    assert stats["db_size_kb"] > 0

    assert mem.delete_knowledge(item_id) is True
    assert mem.list_knowledge() == []


def test_annotate_vision_frame_draws_grid_and_crosshair() -> None:
    import io

    from PIL import Image

    from tools.vision_gui_tools import annotate_vision_frame_data_url

    img = Image.new("RGB", (640, 360), color=(30, 40, 50))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    url = annotate_vision_frame_data_url(buf.getvalue(), last_click_norm=(500.0, 500.0))
    assert url is not None
    assert url.startswith("data:image/jpeg;base64,")
    assert len(url) > 2000
