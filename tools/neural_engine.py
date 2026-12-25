"""Local pure-Python neural network engine (MLP, intent classifier, semantic vector memory, series forecaster)."""

from __future__ import annotations

import json
import logging
import math
import random
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from config import Settings
from core.memory import MemoryStore
from tools.registry import ToolRegistry

logger = logging.getLogger(__name__)

_DEFAULT_INTENT_SAMPLES: list[tuple[str, str]] = [
    ("günlük brifing ver hava durumu nasıl", "general"),
    ("istanbul hava durumu ve döviz kurları", "general"),
    ("bu konuyu araştır ve pdf olarak kaydet", "research"),
    ("deepsearch yap kaynaklı rapor çıkar", "grok"),
    ("canlı gündem ve son dakika nabzı", "grok"),
    ("şu iddiayı doğrula fact check yap", "grok"),
    ("bu dosyayı analiz et csv özeti çıkar", "grok"),
    ("kodda hata var düzelt ve test çalıştır", "coding"),
    ("git diff göster proje ağacını çıkar", "coding"),
    ("yeni fonksiyon yaz py_compile ile kontrol et", "coding"),
    ("sanal portföyümü göster hisse al sat", "trading"),
    ("aapl fiyatını kontrol et rsi sma analizi", "trading"),
    ("twitter otomasyonu kur günlük tweet at", "twitter"),
    ("taslak tweet kuyruğunu listele", "twitter"),
    ("yarın saat 15 toplantı ekle takvim", "calendar"),
    ("toplantılarımı listele ics dışa aktar", "calendar"),
    ("youtube videosunu izle öğren ve kaydet", "learning"),
    ("aktivite özetimi göster neler yaptım", "learning"),
    ("ram optimize et sistem teşhisi yap", "system"),
    ("ai radarını çalıştır kendini geliştir", "evolution"),
    ("geliştirme önerilerini listele otomatik uygula", "evolution"),
]


def _tokenize(text: str) -> list[str]:
    clean = re.sub(r"[^a-zA-ZçğıöşüÇĞİÖŞÜ0-9]+", " ", text.lower()).strip()
    return [tok for tok in clean.split() if len(tok) >= 2]


def _hash_text_vector(text: str, dim: int = 96) -> list[float]:
    """Deterministic hashed word + char-3gram vector normalized to unit length."""
    vec = [0.0] * dim
    tokens = _tokenize(text)
    if not tokens:
        return vec
    counts: Counter[str] = Counter()
    for tok in tokens:
        counts[f"w:{tok}"] += 1
        padded = f"<{tok}>"
        for i in range(max(0, len(padded) - 2)):
            counts[f"c:{padded[i:i+3]}"] += 0.5
    for feat, weight in counts.items():
        idx = hash_stable(feat) % dim
        vec[idx] += float(weight)
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 1e-12:
        vec = [v / norm for v in vec]
    return vec


def hash_stable(text: str) -> int:
    """Process-independent FNV-1a 32-bit hash for reproducible feature vectors."""
    h = 2166136261
    for b in text.encode("utf-8", errors="ignore"):
        h ^= b
        h = (h * 16777619) & 0xFFFFFFFF
    return h


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na < 1e-12 or nb < 1e-12:
        return 0.0
    return dot / (na * nb)


def _relu(x: float) -> float:
    return x if x > 0.0 else 0.0


def _softmax(logits: list[float]) -> list[float]:
    m = max(logits)
    exps = [math.exp(max(-40.0, min(40.0, v - m))) for v in logits]
    s = sum(exps) or 1.0
    return [e / s for e in exps]


class PurePythonMLP:
    """Compact 2-layer MLP (Input -> ReLU Hidden -> Linear/Softmax Output) with SGD backprop."""

    def __init__(
        self,
        input_size: int,
        hidden_size: int,
        output_size: int,
        seed: int = 42,
    ) -> None:
        rng = random.Random(seed)
        self.input_size = input_size
        self.hidden_size = hidden_size
        self.output_size = output_size

        scale1 = math.sqrt(2.0 / max(1, input_size))
        scale2 = math.sqrt(2.0 / max(1, hidden_size))
        self.w1 = [[rng.gauss(0.0, scale1) for _ in range(input_size)] for _ in range(hidden_size)]
        self.b1 = [0.0] * hidden_size
        self.w2 = [[rng.gauss(0.0, scale2) for _ in range(hidden_size)] for _ in range(output_size)]
        self.b2 = [0.0] * output_size

    def forward(self, x: list[float]) -> tuple[list[float], list[float], list[float]]:
        h_pre = [
            sum(self.w1[j][i] * x[i] for i in range(self.input_size)) + self.b1[j]
            for j in range(self.hidden_size)
        ]
        h = [_relu(v) for v in h_pre]
        out = [
            sum(self.w2[k][j] * h[j] for j in range(self.hidden_size)) + self.b2[k]
            for k in range(self.output_size)
        ]
        return h_pre, h, out

    def train_classifier(
        self,
        samples_x: list[list[float]],
        samples_y: list[int],
        epochs: int = 60,
        lr: float = 0.08,
    ) -> dict[str, Any]:
        """Train with cross-entropy loss and softmax output."""
        if not samples_x:
            return {"final_loss": 0.0, "accuracy": 0.0}
        rng = random.Random(7)
        indices = list(range(len(samples_x)))
        final_loss = 0.0

        for _ in range(max(1, epochs)):
            rng.shuffle(indices)
            epoch_loss = 0.0
            for idx in indices:
                x = samples_x[idx]
                y = samples_y[idx]
                h_pre, h, logits = self.forward(x)
                probs = _softmax(logits)
                epoch_loss -= math.log(max(1e-12, probs[y]))

                d_out = [probs[k] - (1.0 if k == y else 0.0) for k in range(self.output_size)]
                d_h = [0.0] * self.hidden_size
                for k in range(self.output_size):
                    dk = d_out[k]
                    self.b2[k] -= lr * dk
                    for j in range(self.hidden_size):
                        d_h[j] += dk * self.w2[k][j]
                        self.w2[k][j] -= lr * dk * h[j]

                for j in range(self.hidden_size):
                    if h_pre[j] <= 0.0:
                        continue
                    dj = d_h[j]
                    self.b1[j] -= lr * dj
                    for i in range(self.input_size):
                        self.w1[j][i] -= lr * dj * x[i]

            final_loss = epoch_loss / len(samples_x)

        correct = 0
        for x, y in zip(samples_x, samples_y):
            _, _, logits = self.forward(x)
            pred = max(range(self.output_size), key=lambda k: logits[k])
            if pred == y:
                correct += 1
        return {
            "final_loss": round(final_loss, 5),
            "accuracy": round(correct / len(samples_x), 4),
            "epochs": epochs,
        }

    def train_regressor(
        self,
        samples_x: list[list[float]],
        samples_y: list[float],
        epochs: int = 120,
        lr: float = 0.02,
    ) -> dict[str, Any]:
        """Train single-output MSE regression MLP."""
        if not samples_x:
            return {"final_mse": 0.0}
        final_mse = 0.0
        for _ in range(max(1, epochs)):
            sq_err = 0.0
            for x, target in zip(samples_x, samples_y):
                h_pre, h, out = self.forward(x)
                pred = out[0]
                err = pred - target
                sq_err += err * err
                d_out0 = max(-5.0, min(5.0, 2.0 * err))
                self.b2[0] -= lr * d_out0
                d_h = [0.0] * self.hidden_size
                for j in range(self.hidden_size):
                    d_h[j] = d_out0 * self.w2[0][j]
                    self.w2[0][j] -= lr * d_out0 * h[j]
                for j in range(self.hidden_size):
                    if h_pre[j] <= 0.0:
                        continue
                    dj = d_h[j]
                    self.b1[j] -= lr * dj
                    for i in range(self.input_size):
                        self.w1[j][i] -= lr * dj * x[i]
            final_mse = sq_err / len(samples_x)
        return {"final_mse": round(final_mse, 6), "epochs": epochs}

    def predict_proba(self, x: list[float]) -> list[float]:
        _, _, logits = self.forward(x)
        return _softmax(logits)

    def predict_value(self, x: list[float]) -> float:
        _, _, out = self.forward(x)
        return out[0]

    def to_dict(self) -> dict[str, Any]:
        return {
            "input_size": self.input_size,
            "hidden_size": self.hidden_size,
            "output_size": self.output_size,
            "w1": self.w1,
            "b1": self.b1,
            "w2": self.w2,
            "b2": self.b2,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PurePythonMLP":
        net = cls(int(data["input_size"]), int(data["hidden_size"]), int(data["output_size"]))
        net.w1 = data["w1"]
        net.b1 = data["b1"]
        net.w2 = data["w2"]
        net.b2 = data["b2"]
        return net


class NeuralMemoryStore:
    """SQLite vector index for semantic similarity search across notes, skills, and facts."""

    def __init__(self, memory: MemoryStore, settings: Settings) -> None:
        self.memory = memory
        self.settings = settings
        self.models_dir = settings.data_dir / "neural_models"
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _init_schema(self) -> None:
        with self.memory._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS neural_vectors (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL DEFAULT 'general',
                    text TEXT NOT NULL,
                    vector_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS intent_samples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    text TEXT NOT NULL,
                    label TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def add_memory(self, text: str, category: str = "general") -> int:
        vec = _hash_text_vector(text, dim=96)
        with self.memory._connect() as conn:
            cur = conn.execute(
                "INSERT INTO neural_vectors (category, text, vector_json, created_at) VALUES (?, ?, ?, ?)",
                (category.strip() or "general", text.strip(), json.dumps(vec), datetime.now().isoformat(timespec="seconds")),
            )
            return int(cur.lastrowid)

    def search_memory(self, query: str, top_k: int = 5, category: str = "") -> list[dict[str, Any]]:
        q_vec = _hash_text_vector(query, dim=96)
        with self.memory._connect() as conn:
            if category.strip():
                rows = conn.execute(
                    "SELECT id, category, text, vector_json, created_at FROM neural_vectors WHERE category = ?",
                    (category.strip(),),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, category, text, vector_json, created_at FROM neural_vectors"
                ).fetchall()
        scored: list[dict[str, Any]] = []
        for r in rows:
            vec = json.loads(r["vector_json"])
            sim = _cosine_similarity(q_vec, vec)
            scored.append(
                {
                    "id": r["id"],
                    "category": r["category"],
                    "text": r["text"],
                    "similarity": round(sim, 4),
                    "created_at": r["created_at"],
                }
            )
        scored.sort(key=lambda item: item["similarity"], reverse=True)
        return scored[: max(1, min(int(top_k), 25))]

    def add_intent_sample(self, text: str, label: str) -> int:
        with self.memory._connect() as conn:
            cur = conn.execute(
                "INSERT INTO intent_samples (text, label, created_at) VALUES (?, ?, ?)",
                (text.strip(), label.strip().lower(), datetime.now().isoformat(timespec="seconds")),
            )
            return int(cur.lastrowid)

    def get_all_intent_samples(self) -> list[tuple[str, str]]:
        with self.memory._connect() as conn:
            rows = conn.execute("SELECT text, label FROM intent_samples").fetchall()
        return list(_DEFAULT_INTENT_SAMPLES) + [(r["text"], r["label"]) for r in rows]

    def train_intent_model(self, hidden_size: int = 24, epochs: int = 80, lr: float = 0.12) -> dict[str, Any]:
        samples = self.get_all_intent_samples()
        labels = sorted({lbl for _, lbl in samples})
        label_to_idx = {lbl: i for i, lbl in enumerate(labels)}
        dim = 64
        xs = [_hash_text_vector(txt, dim=dim) for txt, _ in samples]
        ys = [label_to_idx[lbl] for _, lbl in samples]

        net = PurePythonMLP(input_size=dim, hidden_size=max(8, min(hidden_size, 64)), output_size=len(labels))
        stats = net.train_classifier(xs, ys, epochs=max(20, min(epochs, 300)), lr=lr)

        model_path = self.models_dir / "intent_mlp.json"
        payload = {
            "labels": labels,
            "dim": dim,
            "network": net.to_dict(),
            "stats": stats,
            "trained_at": datetime.now().isoformat(timespec="seconds"),
            "sample_count": len(samples),
        }
        model_path.write_text(json.dumps(payload), encoding="utf-8")
        return {"ok": True, "model_path": str(model_path), "labels": labels, "sample_count": len(samples), **stats}

    def predict_intent(self, text: str) -> dict[str, Any]:
        model_path = self.models_dir / "intent_mlp.json"
        if not model_path.exists():
            self.train_intent_model()
        payload = json.loads(model_path.read_text(encoding="utf-8"))
        net = PurePythonMLP.from_dict(payload["network"])
        labels: list[str] = payload["labels"]
        dim = int(payload["dim"])
        probs = net.predict_proba(_hash_text_vector(text, dim=dim))
        ranked = sorted(
            [{"label": labels[i], "confidence": round(probs[i], 4)} for i in range(len(labels))],
            key=lambda x: x["confidence"],
            reverse=True,
        )
        return {
            "ok": True,
            "text": text,
            "predicted_intent": ranked[0]["label"],
            "confidence": ranked[0]["confidence"],
            "top_3": ranked[:3],
        }


def neural_predict_series(
    values: list[float],
    steps_ahead: int = 3,
    window_size: int = 4,
    epochs: int = 180,
) -> dict[str, Any]:
    """Train a local sliding-window MLP on a numeric series and forecast next N values."""
    nums = [float(v) for v in values]
    win = max(2, min(int(window_size), 12))
    if len(nums) <= win + 1:
        return {"ok": False, "error": f"Tahmin için en az {win + 2} sayısal veri noktası gerekli."}

    vmin = min(nums)
    vmax = max(nums)
    span = (vmax - vmin) or 1.0
    norm = [(v - vmin) / span for v in nums]

    xs: list[list[float]] = []
    ys: list[float] = []
    for i in range(len(norm) - win):
        xs.append(norm[i : i + win])
        ys.append(norm[i + win])

    net = PurePythonMLP(input_size=win, hidden_size=12, output_size=1, seed=42)
    stats = net.train_regressor(xs, ys, epochs=max(40, min(epochs, 500)), lr=0.05)

    cur_win = norm[-win:]
    preds: list[float] = []
    for _ in range(max(1, min(int(steps_ahead), 12))):
        next_norm = net.predict_value(cur_win)
        preds.append(round(next_norm * span + vmin, 4))
        cur_win = cur_win[1:] + [next_norm]

    return {
        "ok": True,
        "input_count": len(nums),
        "window_size": win,
        "predictions": preds,
        "note": "Yerel sinir ağı (MLP) ile üretilmiş istatistiksel tahmindir; yatırım tavsiyesi değildir.",
        **stats,
    }


def register_neural_tools(
    registry: ToolRegistry,
    settings: Settings,
    memory: MemoryStore,
) -> NeuralMemoryStore:
    """Register local neural network, intent classifier, vector memory, and forecaster tools."""
    store = NeuralMemoryStore(memory, settings)

    registry.register(
        name="neural_train_intent_classifier",
        description=(
            "Jarvis'in yerel sinir ağı (2 katmanlı MLP) niyet sınıflandırıcısını eğitir. "
            "İsteğe bağlı olarak yeni (metin, etiket) örneği ekleyip ağırlıkları diske kaydeder."
        ),
        parameters={
            "type": "object",
            "properties": {
                "sample_text": {"type": "string", "description": "İsteğe bağlı yeni eğitim cümlesi."},
                "sample_label": {"type": "string", "description": "Örneğin kategorisi (ör: coding, trading, grok)."},
                "epochs": {"type": "integer", "description": "Eğitim döngüsü sayısı (varsayılan 80)."},
            },
        },
        handler=lambda sample_text="", sample_label="", epochs=80: (
            (store.add_intent_sample(sample_text, sample_label) if sample_text and sample_label else None)
            or store.train_intent_model(epochs=epochs)
            if not (sample_text and sample_label)
            else {
                "added_sample": True,
                **store.train_intent_model(epochs=epochs),
            }
        ),
    )

    registry.register(
        name="neural_predict_intent",
        description="Eğitilmiş yerel MLP sinir ağıyla bir kullanıcı komutunun niyetini/kategorisini olasılıklarıyla tahmin eder.",
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Sınıflandırılacak komut veya cümle."},
            },
            "required": ["text"],
        },
        handler=lambda text: store.predict_intent(text),
    )

    registry.register(
        name="neural_index_memory",
        description="Bir bilgi, not, kod parçası veya öğrenilen beceriyi yerel vektör (sinir/semantik) hafızaya kaydeder.",
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Vektör olarak indekslenecek metin."},
                "category": {"type": "string", "description": "Kategori (ör: note, skill, research, general)."},
            },
            "required": ["text"],
        },
        handler=lambda text, category="general": {
            "ok": True,
            "vector_id": store.add_memory(text, category),
            "category": category,
        },
    )

    registry.register(
        name="neural_search_memory",
        description="Yerel vektör hafızada kosinüs benzerliği (cosine similarity) ile anlamsal olarak en yakın kayıtları bulur.",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Arama sorgusu."},
                "top_k": {"type": "integer", "description": "Döndürülecek sonuç sayısı (varsayılan 5)."},
                "category": {"type": "string", "description": "İsteğe bağlı kategori filtresi."},
            },
            "required": ["query"],
        },
        handler=lambda query, top_k=5, category="": {
            "ok": True,
            "results": store.search_memory(query, top_k=top_k, category=category),
        },
    )

    registry.register(
        name="neural_predict_series",
        description=(
            "Verilen sayısal zaman serisi (ör: satışlar, sıcaklık, fiyatlar) üzerinde yerel MLP sinir ağı "
            "eğitip sonraki N adımı tahmin eder (eğitim/analiz amaçlı)."
        ),
        parameters={
            "type": "object",
            "properties": {
                "values": {
                    "type": "array",
                    "items": {"type": "number"},
                    "description": "Geçmiş sayısal değerler dizisi (en az 6 sayı).",
                },
                "steps_ahead": {"type": "integer", "description": "Tahmin edilecek adım sayısı (varsayılan 3)."},
                "window_size": {"type": "integer", "description": "Giriş pencere boyutu (varsayılan 4)."},
            },
            "required": ["values"],
        },
        handler=neural_predict_series,
    )

    return store
