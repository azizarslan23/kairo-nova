# K.A.I.R.O. — 4 Katmanlı Hibrit Masaüstü Mimarisi

| Katman | Teknoloji | Konum | Durum |
| :--- | :--- | :--- | :--- |
| **Beyin & Otomasyon** | Python + FastAPI + WebSocket | `core/`, `tools/`, `interfaces/api_server.py` | Aktif (Ana motor, 110+ araç, RAM canlı ekran) |
| **Masaüstü Uygulaması** | Bağımsız pencere (`PyQt6 WebEngine` / Edge-Chrome `--app`) + TypeScript/React/Electron | `interfaces/desktop_window.py`, `ui-ts/` | Aktif (imleç ikonu kaldırıldı) |
| **Sistem Kontrolü** | Rust (`windows-sys`, JSON-line IPC) | `native/rust-core/` | İskelet hazır (`core/native_bridge.py` otomatik bağlanır) |
| **Görüntü Performansı** | C++20 (`ctypes` C ABI DLL) | `native/cpp-vision/` | `tools/skydive_engine.py` → `native_bridge.frame_diff_pct` bağlı |

## Çalıştırma & Derleme
- **Hemen Masaüstü Uygulaması Olarak Aç:** Masaüstündeki `KAIRO.lnk` veya `start_kairo_next.bat` (adres çubuğu/sekme yok; backend hazır olana kadar bekler, imleç ikonu açmaz).
- **Electron + React + TypeScript Sürümü:** `build_kairo_desktop.bat` (`npm install` → `npm run build` → `npm run desktop`).
- **Kapatma:** `stop_kairo.ps1` (eski `cursor_buddy_qt`, `desktop_window`, `api_server` süreçlerini temizler).
- **Güvenlik:** Çift `Esc` acil durdurma, fare sol üst köşe failsafe, ses açılışta her zaman kapalı, ekran kareleri yalnızca RAM'de.
