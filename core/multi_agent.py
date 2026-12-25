"""NOVA AGENTS — 8-Specialist Multi-Agent Router & Team Planner.

Routes tasks to focused specialist profiles (`developer`, `research`,
`computer`, `creative`, `analyst`, `project_manager`, `security`, `tester`)
without multiplying LLM API calls, keeping free-tier quotas safe while giving
sharper planning, peer-review checklists, and UI visibility.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class SpecialistProfile:
    id: str
    name: str
    role: str
    accent: str
    keywords: tuple[str, ...]
    guidance: str
    plan: tuple[str, ...]


SPECIALISTS: dict[str, SpecialistProfile] = {
    "developer": SpecialistProfile(
        id="developer",
        name="Developer AI",
        role="Kodlama, hata ayıklama, mimari ve proje geliştirme",
        accent="#38bdf8",
        keywords=(
            "kod", "code", "python", "typescript", "react", "html", "css", "js",
            "javascript", "rust", "c++", "bug", "hata", "derle", "build", "site",
            "website", "uygulama", "api", "script", "betik", "github", "git",
            "fonksiyon", "dosya oluştur", "refactor", "modül",
        ),
        guidance=(
            "[UZMAN MODU: Developer AI] Önce dosya yapısını ve ilgili kodu oku, "
            "temiz ve cerrahi değişiklik yap, mümkünse sözdizimi/test doğrulaması çalıştır, "
            "hata çıkarsa kök nedeni çöz ve sonucu kısa raporla."
        ),
        plan=("Dosya yapısını ve ilgili kodu incele", "Cerrahi değişikliği uygula", "Sözdizimi/test doğrulaması yap"),
    ),
    "research": SpecialistProfile(
        id="research",
        name="Research AI",
        role="Web araştırması, karşılaştırma ve kaynak doğrulama",
        accent="#a78bfa",
        keywords=(
            "araştır", "ara", "karşılaştır", "compare", "fiyat", "haber", "nedir",
            "kimdir", "kaynak", "google", "web", "özetle", "en iyi", "öner",
            "farkı", "rapor", "makale", "pdf", "akademik",
        ),
        guidance=(
            "[UZMAN MODU: Research AI] Güncel ve doğrulanmış kaynakları topla, "
            "birden fazla kaynağı karşılaştır, emin olmadığın detayı uydurma, "
            "sonucu net maddeler veya kısa tablo halinde özetle."
        ),
        plan=("Güncel kaynakları araştır", "Bulguları karşılaştır ve doğrula", "Net rapor/özet sun"),
    ),
    "computer": SpecialistProfile(
        id="computer",
        name="Computer AI",
        role="Windows kontrolü, ekran okuma (OCR), uygulama ve dosya yönetimi",
        accent="#34d399",
        keywords=(
            "aç", "kapat", "tıkla", "ekran", "oku", "ocr", "pencere", "chrome",
            "not defteri", "notepad", "dosya", "klasör", "masaüstü", "cpu", "ram",
            "sistem", "youtube", "oyun", "fare", "klavye", "ayar", "taşı", "kontrol",
        ),
        guidance=(
            "[UZMAN MODU: Computer AI] Önce canlı ekranı veya `screen_read_text` / "
            "`screen_ocr_find_text` ile mevcut durumu algıla. Tıklarken `scale_x/scale_y` "
            "ve DPI duyarlı koordinatlara dikkat et. Yıkıcı işlemlerden önce onay iste."
        ),
        plan=("Ekranı/aktif pencereyi algıla", "Hedef işlemi uygula", "Sonucu ekrandan doğrula"),
    ),
    "creative": SpecialistProfile(
        id="creative",
        name="Creative AI",
        role="Tasarım, marka/konsept geliştirme, sunum ve içerik yazarlığı",
        accent="#f472b6",
        keywords=(
            "tasarım", "logo", "isim", "kulüp", "metin", "yazı", "hikaye",
            "slogan", "renk", "konsept", "sunum", "afiş", "video", "görsel",
            "senaryo", "reklam", "marka", "tanıtım", "e-posta yaz", "müzik",
        ),
        guidance=(
            "[UZMAN MODU: Creative AI] Özgün, sade ve amaca uygun konsept üret; "
            "gerektiğinde isim, renk paleti, ton ve kullanıma hazır içerik metnini "
            "düzenli biçimde teslim et."
        ),
        plan=("Konsept ve tonu belirle", "İçeriği üret", "Kullanıma hazır teslim et"),
    ),
    "analyst": SpecialistProfile(
        id="analyst",
        name="Analyst AI",
        role="Veri analizi, tablo/istatistik yorumlama ve karar desteği",
        accent="#fbbf24",
        keywords=(
            "analiz", "istatistik", "veri", "tablo", "excel", "csv", "grafik",
            "oran", "maliyet", "bütçe", "karlılık", "tahmin", "kpi", "skor",
        ),
        guidance=(
            "[UZMAN MODU: Analyst AI] Verileri sayısal ve doğrulanabilir biçimde hesapla, "
            "temel eğilimleri ve riskleri ayırt et, net çıkarımları kısa tabloyla sun."
        ),
        plan=("Veri girdilerini doğrula", "Hesaplama ve eğilim analizi yap", "Karar önerilerini özetle"),
    ),
    "project_manager": SpecialistProfile(
        id="project_manager",
        name="Project Manager AI",
        role="Büyük hedefleri aşamalara bölme, önceliklendirme ve ekip koordinasyonu",
        accent="#fb923c",
        keywords=(
            "plan", "yol haritası", "roadmap", "aşama", "proje", "strateji",
            "ekip", "görev dağılımı", "takvim", "zaman planı", "faz", "sprint",
        ),
        guidance=(
            "[UZMAN MODU: Project Manager AI] Hedefi net, ölçülebilir aşamalara böl; "
            "her aşama için sorumlu uzman rolünü, bağımlılıkları ve doğrulama kriterini belirt."
        ),
        plan=("Hedefi ve kısıtları netleştir", "Aşamaları uzmanlara dağıt", "Takip ve doğrulama kriteri belirle"),
    ),
    "security": SpecialistProfile(
        id="security",
        name="Security AI",
        role="Güvenlik denetimi, izin sınırları, riskli komut ve gizlilik analizi",
        accent="#f87171",
        keywords=(
            "güvenlik", "izin", "risk", "virüs", "şüpheli", "tehlikeli", "denetim",
            "audit", "gizlilik", "şifre", "token", "yetki", "acil durdurma",
        ),
        guidance=(
            "[UZMAN MODU: Security AI] En az ayrıcalık ilkesini uygula, riskli komutları "
            "işaretle, gizli anahtarları (.env/token) asla açığa çıkarma ve geri alınabilir "
            "güvenli adımlar öner."
        ),
        plan=("Risk ve yetki yüzeyini tara", "Tehlikeli kalıpları işaretle", "Güvenli çözüm öner"),
    ),
    "tester": SpecialistProfile(
        id="tester",
        name="Tester AI",
        role="Otomatik test, regresyon kontrolü ve kalite doğrulama",
        accent="#2dd4bf",
        keywords=(
            "test", "pytest", "doğrula", "kalite", "qa", "çalışıyor mu",
            "kontrol et", "regresyon", "benchmark", "performans", "sına",
        ),
        guidance=(
            "[UZMAN MODU: Tester AI] Hem mutlu yolu hem uç/hata durumlarını test et; "
            "eksik veya başarısız doğrulamaları açıkça raporla ve mümkünse minimal test yaz."
        ),
        plan=("Test kapsamını belirle", "Otomatik kontrolleri çalıştır", "Bulguları ve açık riskleri raporla"),
    ),
}


def list_specialists() -> list[dict[str, Any]]:
    return [
        {
            "id": p.id,
            "name": p.name,
            "role": p.role,
            "accent": p.accent,
        }
        for p in SPECIALISTS.values()
    ]


def route_request(prompt: str, override: str | None = None) -> tuple[SpecialistProfile, list[str]]:
    """Select the best specialist profile and return its execution checklist."""
    if override and override in SPECIALISTS:
        profile = SPECIALISTS[override]
        return profile, list(profile.plan)

    low = (prompt or "").lower()
    scores: dict[str, int] = {sid: 0 for sid in SPECIALISTS}
    for sid, prof in SPECIALISTS.items():
        for kw in prof.keywords:
            if kw in low:
                scores[sid] += 2 if " " in kw else 1
    best_id = max(scores, key=lambda k: scores[k])
    profile = SPECIALISTS[best_id] if scores[best_id] > 0 else SPECIALISTS["computer"]
    return profile, list(profile.plan)


def build_team_plan(goal: str) -> list[dict[str, Any]]:
    """Decompose a multi-domain goal into specialist-assigned subtasks (zero extra LLM calls)."""
    low = (goal or "").lower()
    assigned: list[SpecialistProfile] = []
    for prof in SPECIALISTS.values():
        if any(kw in low for kw in prof.keywords):
            assigned.append(prof)
    if not assigned:
        assigned = [SPECIALISTS["project_manager"], SPECIALISTS["computer"], SPECIALISTS["tester"]]
    elif len(assigned) == 1 and assigned[0].id in {"developer", "computer"}:
        assigned.append(SPECIALISTS["tester"])

    return [
        {
            "specialist_id": prof.id,
            "specialist_name": prof.name,
            "role": prof.role,
            "accent": prof.accent,
            "steps": list(prof.plan),
        }
        for prof in assigned[:4]
    ]


def format_prompt_with_specialist(prompt: str, profile: SpecialistProfile) -> str:
    return f"{profile.guidance}\n\nKullanıcı isteği: {prompt}"


def specialist_meta(profile: SpecialistProfile) -> dict[str, Any]:
    data = asdict(profile)
    data.pop("keywords", None)
    data.pop("guidance", None)
    data["plan"] = list(profile.plan)
    return data
