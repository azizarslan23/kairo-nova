# J.A.R.V.I.S. — Modüler Kişisel Yapay Zeka Asistanı (Windows 11)

8 GB RAM'li Windows 11 bilgisayarlar için optimize edilmiş, API tabanlı (Gemini / OpenRouter), **Telegram**, **Discord**, **Yerel Sesli Mod ("Jarvis")** ve **CLI** üzerinden kontrol edilebilen otonom kişisel yapay zeka asistanı.

## Klasör Yapısı

```text
jarvis/
├── main.py                 # Ana başlatıcı (--mode all | telegram | discord | cli | voice)
├── start_jarvis.bat        # Tek tıkla başlatma betiği
├── config.py               # .env tabanlı merkezi ayarlar
├── requirements.txt        # Python bağımlılıkları
├── .env.example            # API anahtarları & SMTP & Bot ayar şablonu
├── core/
│   ├── agent.py            # J.A.R.V.I.S. kişiliği, ReAct, Self-Correction ve Vision döngüsü
│   ├── llm_client.py       # Gemini & OpenRouter istemcisi + Sesli mesaj transkripsiyonu
│   ├── memory.py           # SQLite uzun süreli hafıza (sohbet arama, tercihler, görevler)
│   └── safety.py           # Risk analizi ve tek tuşla Telegram/Discord/CLI onay kapısı
├── tools/
│   ├── registry.py         # Function-calling araç kayıt ve yürütme motoru
│   ├── system_tools.py     # PowerShell/CMD, dosya arama/düzenleme, pencere, pano, ses, güç, SMTP e-posta
│   ├── browser_tools.py    # Lazy-loaded + 5 dk boşta kalınca otomatik kapanan Playwright otomasyonu
│   └── vision_gui_tools.py # mss/Pillow ekran görüntüsü + pyautogui fare/klavye kontrolü
├── interfaces/
│   ├── telegram_bot.py     # Telegram yazılı/sesli kontrol, dosya gönderimi & inline onay butonları
│   ├── discord_bot.py      # Discord DM/etiket kontrolü, ses ekleri, dosya & buton onayları
│   ├── voice_local.py      # sounddevice + "Jarvis" uyandırma kelimesi/kısayol + edge-tts/pyttsx3
│   └── cli.py              # Terminal sohbet modu (/status, /auto, /tasks, /clear)
├── scheduler/
│   └── task_scheduler.py   # Cron, gecikmeli (+X dk), aralıklı (her X dk) & arka plan görev motoru
└── tests/
    └── test_mvp_core.py    # Çekirdek doğrulama testleri
```

## Kurulum (Windows 11)

```bat
cd C:\Users\berkay\.gemini\antigravity\scratch\jarvis
python -m venv .venv
.venv\Scripts\activate.bat
pip install -r requirements.txt
playwright install chromium
copy .env.example .env
```

`.env` dosyasını açıp kullanmak istediğin kanalları doldur:
- **Beyin:** `GEMINI_API_KEY` (varsayılan model `gemini-3.5-flash-lite`) veya `OPENROUTER_API_KEY`
- **Telegram:** `TELEGRAM_BOT_TOKEN` ve `TELEGRAM_ALLOWED_USER_IDS`
- **Discord (isteğe bağlı):** `DISCORD_BOT_TOKEN` ve `DISCORD_ALLOWED_USER_IDS`
- **E-posta (isteğe bağlı):** `SMTP_USER` ve `SMTP_PASSWORD`
- **Yerel Ses (isteğe bağlı):** `ENABLE_VOICE_LOCAL=true`

## Çalıştırma

- **Tüm yapılandırılmış kanallar (Telegram + Discord + Zamanlayıcı + opsiyonel Ses):**
  ```bat
  python main.py
  ```
  veya çift tıkla: `start_jarvis.bat`
- **Sadece Yerel Terminal (CLI):** `python main.py --mode cli`
- **Sadece Yerel Sesli Mod:** `python main.py --mode voice`
- **Sadece Telegram:** `python main.py --mode telegram`
- **Sadece Discord:** `python main.py --mode discord`
