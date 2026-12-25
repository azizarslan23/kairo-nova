# NOVA AI — 150 Özelliklik Yol Haritası & Mevcut Durum

Bu belge, `jarvis` (K.A.I.R.O.) kod tabanının NOVA AI 150 özellik hedefine göre mevcut durumunu ve yapılan son yükseltmeleri özetler.

## Son Yapılan Çekirdek Yükseltmeler (NOVA Upgrade)

1. **NOVA VISION & Ekran Okuma (`tools/vision_gui_tools.py`, `tools/skydive_engine.py`)**
   - **Sıfır bağımlılıklı Windows 11 yerleşik OCR (`Windows.Media.Ocr`)** eklendi — Tesseract kurulu olmasa da ekran yazıları koordinatlarıyla okunur (varsa `pytesseract` otomatik yedek olarak kullanılır).
   - **Çok kelimeli ifade ve Türkçe karakter normalizasyonu** (`İ/i`, `I/ı`, `ş/s`, `ğ/g`, `ü/u`, `ö/o`, `ç/c`) eklendi.
   - Yeni **`screen_read_text`** aracı ile tüm ekran veya belirli bir bölge metin + koordinat olarak okunabilir.
   - **Per-Monitor DPI farkındalığı** (`SetProcessDpiAwareness(2)`) eklendi; %125 / %150 ekran ölçeklemesinde tıklamalar gerçek piksel koordinatına oturur.
   - **`gui_type` Türkçe/Unicode düzeltmesi**: ASCII dışı metinler (`ğ, ş, ı, İ, ö, ü, ç`) otomatik pano yapıştırma (`ctrl+v`) ile eksiksiz yazılır ve önceki pano korunur.
   - **`take_screenshot`** artık `scale_x`, `scale_y`, `saved_size`, `original_size`, `monitor_origin` ve `active_window` bilgilerini döndürür.
   - **`LiveScreenStream`** bayat kare koruması (`max_age_seconds`), aktif pencere takibi, önizleme boyutu ve **senkron kare yakalama yedeği** (`capture_once_sync`) ile güçlendirildi.

2. **NOVA AGENTS (`core/multi_agent.py`, `core/agent.py`)**
   - Çoklu ajan yönlendirici **8 uzman role** çıkarıldı: `developer`, `research`, `computer`, `creative`, `analyst`, `project_manager`, `security`, `tester`.
   - `core/agent.py` doğrudan `route_request` ile entegre edildi; her görevde aktif uzman kılavuzu ve adım planı sistem istemine eklenir ve sonuçta (`AgentResult.specialist`) döner.
   - Büyük hedefleri birden fazla uzmana dağıtan `build_team_plan(goal)` fonksiyonu eklendi.

3. **NOVA MEMORY (`core/memory.py`)**
   - SQLite üzerine **`knowledge` (Kişisel Bilgi Bankası)** tablosu ve CRUD metodları (`upsert_knowledge`, `search_knowledge`, `list_knowledge`, `delete_knowledge`) eklendi.
   - Token skorlu arama ve `get_memory_stats()` ile hafıza kontrol/izleme altyapısı kuruldu.
   - `core/agent.py` ilgili kişisel bilgi bankası notlarını otomatik olarak bağlama ekler.

## 15 Ana Kategori Durumu

| # | Kategori | Özellik | Mevcut Durum | Ana Dosya / Katman |
| :--- | :--- | :---: | :--- | :--- |
| 1 | NOVA CORE | 10 | Aktif (Yükseltildi) | `core/agent.py`, `core/llm_client.py`, `core/fast_router.py` |
| 2 | NOVA MEMORY | 10 | Aktif (Yükseltildi) | `core/memory.py`, `tools/neural_engine.py` |
| 3 | NOVA VOICE | 10 | Aktif | `interfaces/voice_local.py` |
| 4 | NOVA VISION | 10 | Aktif (Yükseltildi) | `tools/vision_gui_tools.py`, `tools/skydive_engine.py`, `native/cpp-vision/` |
| 5 | NOVA COMPUTER | 10 | Aktif (Yükseltildi) | `tools/system_tools.py`, `tools/vision_gui_tools.py`, `native/rust-core/` |
| 6 | NOVA RESEARCH | 10 | Aktif | `tools/research_pdf_tools.py`, `tools/grok_suite.py` |
| 7 | NOVA DEVELOPER | 15 | Aktif | `tools/coding_agent_tools.py`, `tools/subagent_tools.py` |
| 8 | NOVA AGENTS | 10 | Aktif (Yükseltildi) | `core/multi_agent.py`, `core/agent.py` |
| 9 | NOVA STUDIO | 10 | Temel / Genişletilecek | `interfaces/studio_tab.py`, `tools/research_pdf_tools.py` |
| 10 | NOVA AUTOMATION | 10 | Aktif | `scheduler/task_scheduler.py`, `tools/calendar_tools.py` |
| 11 | NOVA SECURITY | 10 | Aktif | `core/safety.py`, `tools/skydive_engine.py` |
| 12 | NOVA COMMAND CENTER | 10 | Aktif | `interfaces/api_server.py`, `interfaces/desktop_window.py`, `ui-ts/` |
| 13 | NOVA EVOLUTION | 10 | Aktif | `tools/self_evolution.py`, `tools/learning_tools.py` |
| 14 | NOVA CONNECT | 10 | Aktif | `interfaces/telegram_bot.py`, `interfaces/discord_bot.py`, `tools/mcp_engine.py` |
| 15 | NOVA FUTURE | 5 | Planlandı | İleriki faz (NOVA 5.0–6.0) |

## Geliştirme Fazları

- **NOVA 1.0:** Temel sohbet, hafıza ve model bağlantısı *(Tamamlandı)*
- **NOVA 2.0:** Ses, yerleşik Windows 11 OCR, DPI duyarlı ekran ve bilgisayar kontrolü *(Yükseltildi)*
- **NOVA 3.0:** 8 uzmanlı çoklu ajan yönlendirme, bilgi bankası ve otomasyon *(Aktif)*
- **NOVA 4.0:** Otonom yazılım geliştirme ve test ortamı *(Sıradaki odak)*
- **NOVA 5.0:** Dijital ikiz ve gelişmiş simülasyon *(Planlandı)*
- **NOVA 6.0:** Bütünleşik yapay zekâ ekosistemi *(Planlandı)*
