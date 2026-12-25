"""Unit tests for tools/neural_engine.py (pure-Python MLP & vector memory)."""

from __future__ import annotations

from pathlib import Path

from config import Settings
from core.memory import MemoryStore
from tools.neural_engine import (
    NeuralMemoryStore,
    neural_predict_series,
    register_neural_tools,
)
from tools.registry import ToolRegistry


def test_register_and_train_intent_mlp(tmp_path: Path) -> None:
    settings = Settings()
    settings.data_dir = tmp_path / "data"
    memory = MemoryStore(tmp_path / "neural.db")
    registry = ToolRegistry()

    store = register_neural_tools(registry, settings, memory)
    names = set(registry.list_names())
    assert {
        "neural_train_intent_classifier",
        "neural_predict_intent",
        "neural_index_memory",
        "neural_search_memory",
        "neural_predict_series",
    }.issubset(names)

    train_res = store.train_intent_model(epochs=100, lr=0.14)
    assert train_res["ok"] is True
    assert train_res["accuracy"] >= 0.85

    pred = store.predict_intent("sanal portföyümü göster hisse al")
    assert pred["ok"] is True
    assert pred["predicted_intent"] == "trading"
    assert len(pred["top_3"]) == 3


def test_vector_memory_cosine_search(tmp_path: Path) -> None:
    settings = Settings()
    settings.data_dir = tmp_path / "data"
    memory = MemoryStore(tmp_path / "vec.db")
    store = NeuralMemoryStore(memory, settings)

    store.add_memory("Python FastAPI ve pytest ile API testleri yazılıyor", category="coding")
    store.add_memory("BIST 100 ve AAPL teknik analizinde RSI 14 kullanılıyor", category="trading")
    store.add_memory("Yarın saat 14:00 toplantısı için takvim daveti", category="calendar")

    hits = store.search_memory("pytest kod testi python", top_k=2)
    assert len(hits) == 2
    assert hits[0]["category"] == "coding"
    assert hits[0]["similarity"] > hits[1]["similarity"]


def test_neural_series_forecast() -> None:
    seq = [10, 12, 14, 16, 18, 20, 22, 24, 26, 28]
    res = neural_predict_series(seq, steps_ahead=3, window_size=3, epochs=220)
    assert res["ok"] is True
    assert len(res["predictions"]) == 3
    assert res["predictions"][0] > 27.0
