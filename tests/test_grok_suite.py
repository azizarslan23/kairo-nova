"""Unit tests for tools/grok_suite.py (offline-safe)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from unittest.mock import patch

from config import Settings
from tools.grok_suite import (
    _score_sentiment,
    grok_analyze_document,
    grok_deep_search,
    grok_fact_check,
    grok_save_dossier,
    register_grok_suite_tools,
)
from tools.registry import ToolRegistry


def test_register_grok_suite_tools() -> None:
    registry = ToolRegistry()
    settings = Settings()
    register_grok_suite_tools(registry, settings)
    names = set(registry.list_names())
    assert {
        "grok_deep_search",
        "grok_live_pulse",
        "grok_fact_check",
        "grok_analyze_document",
        "grok_save_dossier",
    }.issubset(names)


def test_sentiment_scoring() -> None:
    pos = _score_sentiment(["Şirket rekor büyüme ve güçlü artış açıkladı"])
    neg = _score_sentiment(["Sert düşüş, dava ve kriz uyarısı"])
    assert pos["label"] == "olumlu"
    assert neg["label"] == "olumsuz"


def test_analyze_csv_and_json_and_docx(tmp_path: Path) -> None:
    csv_file = tmp_path / "data.csv"
    csv_file.write_text("symbol,price,qty\nAAPL,180,5\nMSFT,420,\nNVDA,130,10\n", encoding="utf-8")
    csv_res = grok_analyze_document(str(csv_file))
    assert csv_res["ok"] is True
    assert csv_res["row_count"] == 3
    assert csv_res["missing_counts"]["qty"] == 1
    assert "price" in csv_res["numeric_summary"]

    json_file = tmp_path / "items.json"
    json_file.write_text(json.dumps([{"a": 1, "b": "x"}]), encoding="utf-8")
    json_res = grok_analyze_document(str(json_file))
    assert json_res["ok"] is True
    assert json_res["structure"]["item_count"] == 1

    docx_file = tmp_path / "note.docx"
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>Grok analiz testi</w:t></w:r></w:p></w:body></w:document>"
    )
    with zipfile.ZipFile(docx_file, "w") as zf:
        zf.writestr("word/document.xml", xml)
    docx_res = grok_analyze_document(str(docx_file))
    assert docx_res["ok"] is True
    assert "Grok analiz testi" in docx_res["content"]


def test_save_dossier(tmp_path: Path) -> None:
    settings = Settings()
    out = tmp_path / "rapor.md"
    res = grok_save_dossier("Test Raporu", "Özet içerik [1]", settings=settings, output_path=str(out))
    assert res["ok"] is True
    assert out.exists()
    content = out.read_text(encoding="utf-8")
    assert "# Test Raporu" in content
    assert "Özet içerik [1]" in content


def test_deep_search_and_fact_check_mocked() -> None:
    settings = Settings()
    fake_web = [
        {
            "title": "Resmi açıklama doğrulandı",
            "url": "https://example.org/a",
            "domain": "example.org",
            "source_type": "web",
            "published_at": "",
            "snippet": "Resmi açıklama ile bilgi doğrulandı.",
        }
    ]
    fake_news = [
        {
            "title": "Yeni güncelleme duyuruldu",
            "url": "https://news.example.com/b",
            "domain": "news.example.com",
            "source_type": "news",
            "published_at": "Fri, 18 Dec 2026 12:00:00 GMT",
            "snippet": "Şirket resmi olarak onayladı.",
        }
    ]
    with (
        patch("tools.grok_suite._search_duckduckgo", return_value=fake_web),
        patch("tools.grok_suite._search_google_news_rss", return_value=fake_news),
        patch("tools.grok_suite._search_x_recent", return_value={"ok": False, "reason": "mock", "items": []}),
        patch("tools.grok_suite._fetch_page_excerpt", return_value="Örnek sayfa özeti"),
    ):
        ds = grok_deep_search("test konusu", settings=settings, depth="deep")
        assert ds["ok"] is True
        assert ds["source_count"] == 2
        assert ds["unique_domains"] == 2
        assert len(ds["reasoning_trace"]) >= 4

        fc = grok_fact_check("örnek iddia", settings=settings)
        assert fc["ok"] is True
        assert fc["verdict_hint"] == "destekleniyor"
        assert fc["confidence"] == "yüksek"
