import React, { useEffect, useMemo, useRef, useState } from "react";
import { KairoClient } from "./client";
import type { HistoryItem, KairoStatus, KnowledgeItem, OcrReadResponse, ProjectItem, WsEvent } from "./types";

type TabKey = "chat" | "history" | "ocr" | "arch" | "settings";

interface ChatMessage {
  id: string;
  role: "user" | "ai" | "step" | "error";
  text: string;
  meta?: string;
}

const SPECIALIST_OPTIONS = [
  { id: "auto", label: "Oto" },
  { id: "developer", label: "Developer" },
  { id: "research", label: "Research" },
  { id: "computer", label: "Computer" },
  { id: "creative", label: "Creative" },
  { id: "analyst", label: "Analyst" },
  { id: "project_manager", label: "PM" },
  { id: "security", label: "Security" },
  { id: "tester", label: "Tester" }
];

const QUICK_PROMPTS = [
  "Ekranımda şu an ne açık? Kısaca özetle.",
  "Chrome'u aç ve YouTube'a gir.",
  "Bana bir futbol kulübü kur (isim, renk, konsept).",
  "Bilgisayarımın CPU ve RAM durumunu kontrol et."
];

export default function App() {
  const client = useMemo(() => new KairoClient(), []);
  const [tab, setTab] = useState<TabKey>("chat");
  const [connected, setConnected] = useState(false);
  const [thinking, setThinking] = useState(false);
  const [status, setStatus] = useState<KairoStatus | null>(null);
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const [projects, setProjects] = useState<ProjectItem[]>([]);
  const [knowledge, setKnowledge] = useState<KnowledgeItem[]>([]);
  const [kbTitle, setKbTitle] = useState("");
  const [kbCategory, setKbCategory] = useState("general");
  const [kbContent, setKbContent] = useState("");
  const [kbQuery, setKbQuery] = useState("");
  const [ocrResult, setOcrResult] = useState<OcrReadResponse | null>(null);
  const [ocrQuery, setOcrQuery] = useState("");
  const [ocrStatus, setOcrStatus] = useState("");
  const [ocrBusy, setOcrBusy] = useState(false);
  const [specialist, setSpecialist] = useState<string>("auto");
  const [activeAgentName, setActiveAgentName] = useState<string>("");
  const [projName, setProjName] = useState("");
  const [projGoal, setProjGoal] = useState("");
  const [input, setInput] = useState("");
  const [messages, setMessages] = useState<ChatMessage[]>([
    {
      id: "welcome",
      role: "ai",
      text: "K.A.I.R.O. / NOVA hazır. Kalıcı bilgi bankası, Windows 11 yerleşik OCR ve 8 uzman ajan aktif. Ses açılışta kapalıdır."
    }
  ]);
  const endRef = useRef<HTMLDivElement | null>(null);

  const pushMsg = (role: ChatMessage["role"], text: string, meta?: string) => {
    setMessages((prev) => [
      ...prev,
      { id: `${Date.now()}-${Math.random()}`, role, text, meta }
    ]);
  };

  useEffect(() => {
    client.connect(
      (ev: WsEvent) => {
        if (ev.type === "ready") return;
        if (ev.type === "routed") {
          setActiveAgentName(ev.specialist.name);
          pushMsg("step", `${ev.specialist.name} devrede · Plan: ${ev.plan.join(" → ")}`);
        } else if (ev.type === "thinking") {
          setThinking(true);
        } else if (ev.type === "step") {
          pushMsg("step", ev.text);
        } else if (ev.type === "reply") {
          setThinking(false);
          const tag = ev.specialist ? `${ev.specialist} · ` : "";
          pushMsg("ai", ev.text, `${tag}${ev.steps} adım · ${ev.elapsed.toFixed(1)}s`);
          client.getHistory().then(setHistory).catch(() => {});
        } else if (ev.type === "stopped") {
          setThinking(false);
          pushMsg("step", ev.message);
          client.getHistory().then(setHistory).catch(() => {});
        } else if (ev.type === "error") {
          setThinking(false);
          pushMsg("error", ev.text);
          client.getHistory().then(setHistory).catch(() => {});
        }
      },
      (ok) => setConnected(ok)
    );

    const poll = () => {
      client.getStatus().then(setStatus).catch(() => {});
    };
    poll();
    client.getHistory().then(setHistory).catch(() => {});
    client.getProjects().then(setProjects).catch(() => {});
    client.getKnowledge().then(setKnowledge).catch(() => {});
    const timer = window.setInterval(poll, 3500);

    return () => {
      window.clearInterval(timer);
      client.disconnect();
    };
  }, [client]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, thinking]);

  const send = (textOverride?: string) => {
    const text = (textOverride ?? input).trim();
    if (!text) return;
    if (tab !== "chat") setTab("chat");
    pushMsg("user", text);
    if (!client.sendPrompt(text, specialist)) {
      pushMsg("error", "Sunucu bağlantısı yok. Backend'in açık olduğundan emin ol.");
      return;
    }
    setInput("");
  };

  const addProject = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!projName.trim()) return;
    const saved = await client.createProject({
      name: projName.trim(),
      goal: projGoal.trim(),
      specialist
    });
    if (saved) {
      setProjects((prev) => [saved, ...prev]);
      setProjName("");
      setProjGoal("");
    }
  };

  const saveKb = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!kbTitle.trim() || !kbContent.trim()) return;
    const ok = await client.saveKnowledge({
      title: kbTitle.trim(),
      content: kbContent.trim(),
      category: kbCategory.trim() || "general",
      tags: ""
    });
    if (ok) {
      setKbTitle("");
      setKbContent("");
      client.getKnowledge(kbQuery).then(setKnowledge).catch(() => {});
    }
  };

  const removeKb = async (id: number) => {
    await client.deleteKnowledge(id);
    client.getKnowledge(kbQuery).then(setKnowledge).catch(() => {});
  };

  const runOcrRead = async () => {
    setOcrBusy(true);
    setOcrStatus("Ekran okunuyor (Windows 11 OCR)...");
    try {
      const res = await client.ocrRead("tr");
      setOcrResult(res);
      setOcrStatus(res.ok ? `${res.engine} (${res.language}) · ${res.line_count ?? 0} satır` : res.error || "OCR hatası");
    } catch (err) {
      setOcrStatus(String(err));
    } finally {
      setOcrBusy(false);
    }
  };

  const runOcrFind = async (clickMatch: boolean) => {
    if (!ocrQuery.trim()) return;
    setOcrBusy(true);
    setOcrStatus(`Ekranda "${ocrQuery.trim()}" aranıyor...`);
    try {
      const res = await client.ocrFind(ocrQuery.trim(), clickMatch, "tr");
      if (!res.ok) {
        setOcrStatus(res.error || "Arama hatası");
      } else if (clickMatch && res.clicked) {
        setOcrStatus(`Tıklandı: "${res.clicked.text}" (${res.clicked.x}, ${res.clicked.y})`);
      } else {
        setOcrStatus(`${res.total_matches ?? 0} eşleşme bulundu.`);
      }
    } catch (err) {
      setOcrStatus(String(err));
    } finally {
      setOcrBusy(false);
    }
  };

  const setSpeedMode = async (mode: "default" | "fastest") => {
    try {
      setStatus(await client.updateMode({ speed_mode: mode }));
    } catch {}
  };

  const setMouseSpeed = async (val: number) => {
    try {
      setStatus(await client.updateMode({ mouse_speed: val }));
    } catch {}
  };

  const toggleAutonomous = async () => {
    if (!status) return;
    try {
      setStatus(await client.updateMode({ autonomous_mode: !status.autonomous_mode }));
    } catch {}
  };

  const emergencyStop = async () => {
    client.stop();
    setThinking(false);
    try {
      setStatus(await client.updateMode({ emergency_action: "stop" }));
    } catch {}
  };

  const speedMode = status?.live?.speed_mode === "fastest" ? "fastest" : "default";
  const mouseSpeed = Number(status?.live?.mouse_speed ?? 1.0);
  const arch = status?.architecture;

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <div className={`orb ${thinking ? "thinking" : ""}`} />
          <div>
            <div className="brand-title">{status?.assistant ?? "K.A.I.R.O."}</div>
            <div className="brand-sub">NOVA Çoklu Ajan Merkezi</div>
          </div>
        </div>

        <nav className="nav">
          <button className={`nav-btn ${tab === "chat" ? "active" : ""}`} onClick={() => setTab("chat")}>
            <span>Sohbet &amp; Ajanlar</span>
            <span className={`pill ${thinking ? "warn" : "ok"}`}>{thinking ? "Aktif" : "Hazır"}</span>
          </button>
          <button
            className={`nav-btn ${tab === "history" ? "active" : ""}`}
            onClick={() => {
              setTab("history");
              client.getHistory().then(setHistory).catch(() => {});
              client.getProjects().then(setProjects).catch(() => {});
              client.getKnowledge(kbQuery).then(setKnowledge).catch(() => {});
            }}
          >
            <span>Bilgi &amp; Hafıza</span>
            <span className="pill">{knowledge.length}</span>
          </button>
          <button className={`nav-btn ${tab === "ocr" ? "active" : ""}`} onClick={() => setTab("ocr")}>
            <span>Canlı OCR &amp; Ekran</span>
            <span className="pill ok">Win11</span>
          </button>
          <button className={`nav-btn ${tab === "arch" ? "active" : ""}`} onClick={() => setTab("arch")}>
            <span>4 Katmanlı Mimari</span>
            <span className="pill ok">4 Dil</span>
          </button>
          <button className={`nav-btn ${tab === "settings" ? "active" : ""}`} onClick={() => setTab("settings")}>
            <span>Ayarlar &amp; Güvenlik</span>
          </button>
        </nav>

        <div className="panel-card">
          <div className="card-label">Sistem &amp; Hafıza</div>
          <div className="stat-row">
            <span>CPU</span>
            <strong>{status ? `${Math.round(status.cpu_pct)}%` : "--"}</strong>
          </div>
          <div className="stat-row">
            <span>RAM</span>
            <strong>{status ? `${status.ram_used_gb} / ${status.ram_total_gb} GB` : "--"}</strong>
          </div>
          <div className="stat-row">
            <span>Araç / Proje / Not</span>
            <strong>{status?.tools_count ?? "--"} / {status?.memory_stats?.projects ?? 0} / {status?.knowledge_stats?.knowledge_items ?? 0}</strong>
          </div>
          <div className="stat-row">
            <span>Ses (Açılış)</span>
            <span className="pill">Kapalı</span>
          </div>
        </div>

        <div className="panel-card">
          <div className="card-label">Hız Modu</div>
          <div className="btn-row">
            <button className={`btn ${speedMode === "default" ? "active" : ""}`} onClick={() => setSpeedMode("default")}>
              Default
            </button>
            <button className={`btn ${speedMode === "fastest" ? "active" : ""}`} onClick={() => setSpeedMode("fastest")}>
              Fastest
            </button>
          </div>
          <button className="btn" onClick={() => client.clearOverlay()}>
            Ekran Çizimlerini Temizle
          </button>
        </div>

        <button className="btn-danger" onClick={emergencyStop}>
          DURDUR (2×Esc)
        </button>
      </aside>

      <main className="main">
        <header className="topbar">
          <div className="topbar-title">
            {tab === "chat" && (activeAgentName ? `Canlı Oturum · ${activeAgentName}` : "Canlı Operatör Oturumu (8 Uzman)")}
            {tab === "history" && "Kişisel Bilgi Bankası, Projeler & Görev Geçmişi"}
            {tab === "ocr" && "Canlı Ekran Okuma (Windows 11 Yerleşik OCR)"}
            {tab === "arch" && "Python · TypeScript · Rust · C++ Mimarisi"}
            {tab === "settings" && "Ayarlar ve Güvenlik Kontrolleri"}
          </div>
          <div className="topbar-meta">
            {status?.active_window && <span className="pill">{status.active_window.slice(0, 32)}</span>}
            <span className={`pill ${connected ? "ok" : "err"}`}>
              {connected ? "WS Bağlı" : "Bağlantı Yok"}
            </span>
          </div>
        </header>

        {tab === "chat" && (
          <>
            <div className="quick-row" style={{ paddingTop: 12 }}>
              {SPECIALIST_OPTIONS.map((sp) => (
                <button
                  key={sp.id}
                  className={`chip ${specialist === sp.id ? "active" : ""}`}
                  style={specialist === sp.id ? { borderColor: "#38bdf8", color: "#e0f2fe", background: "rgba(56,189,248,0.16)" } : undefined}
                  onClick={() => setSpecialist(sp.id)}
                >
                  {sp.id === "auto" ? "Oto Yönlendir" : `${sp.label} AI`}
                </button>
              ))}
            </div>

            <div className="content">
              {messages.map((m) => (
                <div key={m.id} className={`msg ${m.role}`}>
                  <div>{m.text}</div>
                  {m.meta && <div className="msg-meta">{m.meta}</div>}
                </div>
              ))}
              {thinking && (
                <div className="msg step">{activeAgentName || "K.A.I.R.O."} çalışıyor...</div>
              )}
              <div ref={endRef} />
            </div>

            <div className="quick-row">
              {QUICK_PROMPTS.map((q) => (
                <button key={q} className="chip" onClick={() => send(q)}>
                  {q}
                </button>
              ))}
            </div>

            <form
              className="composer"
              onSubmit={(e) => {
                e.preventDefault();
                send();
              }}
            >
              <input
                value={input}
                onChange={(e) => setInput(e.target.value)}
                placeholder="Bir görev yaz… (ör. Chrome'u aç, YouTube'a gir veya bana bir site kur)"
              />
              <button type="submit">Gönder</button>
            </form>
          </>
        )}

        {tab === "history" && (
          <div className="content">
            <form className="panel-card" onSubmit={saveKb}>
              <div className="card-label">Kişisel Bilgi Bankasına Not Ekle</div>
              <div className="btn-row">
                <input
                  value={kbTitle}
                  onChange={(e) => setKbTitle(e.target.value)}
                  placeholder="Başlık (ör. Proje Kuralları)"
                  style={{ background: "rgba(5,9,17,0.8)", border: "1px solid var(--border)", color: "var(--text)", borderRadius: 10, padding: "9px 12px" }}
                />
                <input
                  value={kbCategory}
                  onChange={(e) => setKbCategory(e.target.value)}
                  placeholder="Kategori (general, coding, vision)"
                  style={{ background: "rgba(5,9,17,0.8)", border: "1px solid var(--border)", color: "var(--text)", borderRadius: 10, padding: "9px 12px" }}
                />
              </div>
              <input
                value={kbContent}
                onChange={(e) => setKbContent(e.target.value)}
                placeholder="Bilgi içeriği..."
                style={{ background: "rgba(5,9,17,0.8)", border: "1px solid var(--border)", color: "var(--text)", borderRadius: 10, padding: "9px 12px", width: "100%" }}
              />
              <div className="btn-row">
                <button className="btn active" type="submit">Bilgi Bankasına Kaydet</button>
                <input
                  value={kbQuery}
                  onChange={(e) => {
                    setKbQuery(e.target.value);
                    client.getKnowledge(e.target.value).then(setKnowledge).catch(() => {});
                  }}
                  placeholder="Notlarda ara..."
                  style={{ background: "rgba(5,9,17,0.8)", border: "1px solid var(--border)", color: "var(--text)", borderRadius: 10, padding: "9px 12px" }}
                />
              </div>
            </form>

            {knowledge.length > 0 && (
              <div className="grid-2">
                {knowledge.map((k) => (
                  <div key={k.id} className="history-item">
                    <div className="history-head">
                      <span className="pill ok">{k.category}</span>
                      <button className="btn" onClick={() => removeKb(k.id)}>Sil</button>
                    </div>
                    <strong>{k.title}</strong>
                    <div className="arch-desc">{k.content}</div>
                  </div>
                ))}
              </div>
            )}

            <form className="panel-card" onSubmit={addProject}>
              <div className="card-label">Yeni Kalıcı Proje Kaydet</div>
              <div className="btn-row">
                <input
                  value={projName}
                  onChange={(e) => setProjName(e.target.value)}
                  placeholder="Proje adı (ör. Futbol Kulübü)"
                  style={{ background: "rgba(5,9,17,0.8)", border: "1px solid var(--border)", color: "var(--text)", borderRadius: 10, padding: "9px 12px" }}
                />
                <input
                  value={projGoal}
                  onChange={(e) => setProjGoal(e.target.value)}
                  placeholder="Hedef / kısa not"
                  style={{ background: "rgba(5,9,17,0.8)", border: "1px solid var(--border)", color: "var(--text)", borderRadius: 10, padding: "9px 12px" }}
                />
              </div>
              <button className="btn active" type="submit">SQLite Hafızaya Kaydet</button>
            </form>

            {projects.length > 0 && (
              <div className="grid-2">
                {projects.map((p) => (
                  <div key={p.id} className="history-item">
                    <div className="history-head">
                      <span>{p.updated_at}</span>
                      <span className="pill ok">{p.specialist}</span>
                    </div>
                    <strong>{p.name}</strong>
                    {p.goal && <div className="arch-desc">{p.goal}</div>}
                  </div>
                ))}
              </div>
            )}

            <div className="card-label" style={{ marginTop: 6 }}>Görev Geçmişi</div>
            {history.length === 0 ? (
              <div className="panel-card">Henüz kaydedilmiş görev yok.</div>
            ) : (
              history.map((item) => (
                <div key={item.id} className="history-item">
                  <div className="history-head">
                    <span>{item.timestamp}</span>
                    <span className={`pill ${item.status === "done" ? "ok" : item.status === "error" ? "err" : "warn"}`}>
                      {(item.specialist || "ai")} · {item.status} · {item.steps} adım · {item.elapsed}s
                    </span>
                  </div>
                  <strong>{item.prompt}</strong>
                  {item.reply && <div className="arch-desc">{item.reply}</div>}
                </div>
              ))
            )}
          </div>
        )}

        {tab === "ocr" && (
          <div className="content">
            <div className="panel-card">
              <div className="card-label">Windows 11 Yerleşik Ekran Okuma (Tesseract Gerekmez)</div>
              <div className="btn-row">
                <button className="btn active" disabled={ocrBusy} onClick={runOcrRead}>
                  {ocrBusy ? "Okunuyor..." : "Ekranı Oku"}
                </button>
                <input
                  value={ocrQuery}
                  onChange={(e) => setOcrQuery(e.target.value)}
                  placeholder="Ekranda metin ara (ör. Dosya Kaydet)"
                  style={{ background: "rgba(5,9,17,0.8)", border: "1px solid var(--border)", color: "var(--text)", borderRadius: 10, padding: "9px 12px" }}
                />
                <button className="btn" disabled={ocrBusy} onClick={() => runOcrFind(false)}>Bul</button>
                <button className="btn" disabled={ocrBusy} onClick={() => runOcrFind(true)}>Bul &amp; Tıkla</button>
              </div>
              {ocrStatus && <div className="msg-meta">{ocrStatus}</div>}
            </div>
            {ocrResult && (
              <div className="panel-card">
                <div className="card-label">Okunan Metin {ocrResult.active_window ? `· ${ocrResult.active_window}` : ""}</div>
                <pre style={{ whiteSpace: "pre-wrap", fontSize: 12.5, lineHeight: 1.5, margin: 0 }}>
                  {ocrResult.text || "(Metin bulunamadı)"}
                </pre>
              </div>
            )}
          </div>
        )}

        {tab === "arch" && (
          <div className="content">
            <div className="grid-2">
              <div className="arch-card">
                <div className="arch-head">
                  <span className="arch-title">Python</span>
                  <span className="pill ok">Aktif · Ana Beyin</span>
                </div>
                <div className="arch-desc">
                  8 uzman ajanlı yönlendirici, SQLite kişisel bilgi bankası, Windows 11 yerleşik OCR ve 110+ otomasyon aracı.
                </div>
                <div className="msg-meta">{arch?.python.detail ?? "FastAPI + Ajan"}</div>
              </div>

              <div className="arch-card">
                <div className="arch-head">
                  <span className="arch-title">TypeScript + React + Electron</span>
                  <span className={`pill ${arch?.typescript.active ? "ok" : "warn"}`}>
                    {arch?.typescript.active ? "Derlenmiş (dist)" : "App Fallback"}
                  </span>
                </div>
                <div className="arch-desc">
                  Bağımsız masaüstü uygulama penceresi (`desktop_window.py` veya `ui-ts/electron/`).
                </div>
                <div className="msg-meta">{arch?.typescript.detail ?? "ui-ts/src"}</div>
              </div>

              <div className="arch-card">
                <div className="arch-head">
                  <span className="arch-title">Rust</span>
                  <span className={`pill ${arch?.rust.active ? "ok" : "warn"}`}>
                    {arch?.rust.active ? "Native Binary" : "Python Fallback"}
                  </span>
                </div>
                <div className="arch-desc">
                  Düşük seviyeli Windows fare/klavye, imleç ve aktif pencere kontrol köprüsü (`native/rust-core/`).
                </div>
                <div className="msg-meta">{arch?.rust.detail ?? "cargo/rustup bekleniyor"}</div>
              </div>

              <div className="arch-card">
                <div className="arch-head">
                  <span className="arch-title">C++20</span>
                  <span className={`pill ${arch?.cpp.active ? "ok" : "warn"}`}>
                    {arch?.cpp.active ? "Native DLL" : "Python Fallback"}
                  </span>
                </div>
                <div className="arch-desc">
                  `LiveScreenStream` kare farkı hızlandırması (`native/cpp-vision/` → `native_bridge.frame_diff_pct`).
                </div>
                <div className="msg-meta">{arch?.cpp.detail ?? "CMake/MSVC bekleniyor"}</div>
              </div>
            </div>
          </div>
        )}

        {tab === "settings" && (
          <div className="content">
            <div className="grid-2">
              <div className="arch-card">
                <div className="arch-head">
                  <span className="arch-title">Fare Hızı</span>
                  <span className="pill">{mouseSpeed.toFixed(1)}×</span>
                </div>
                <input
                  className="slider"
                  type="range"
                  min="0.5"
                  max="3"
                  step="0.1"
                  value={mouseSpeed}
                  onChange={(e) => setMouseSpeed(parseFloat(e.target.value))}
                />
                <div className="arch-desc">Ajanın fare hareket hızını canlı olarak ayarlar.</div>
              </div>

              <div className="arch-card">
                <div className="arch-head">
                  <span className="arch-title">Otonom Mod</span>
                  <span className={`pill ${status?.autonomous_mode ? "warn" : "ok"}`}>
                    {status?.autonomous_mode ? "Açık" : "Güvenli (Kapalı)"}
                  </span>
                </div>
                <button className={`btn ${status?.autonomous_mode ? "active" : ""}`} onClick={toggleAutonomous}>
                  {status?.autonomous_mode ? "Güvenli Moda Dön" : "Otonom Modu Aç"}
                </button>
                <div className="arch-desc">Yüksek riskli işlemlerde onay isteme davranışını belirler.</div>
              </div>

              <div className="arch-card">
                <div className="arch-head">
                  <span className="arch-title">Güvenlik Katmanı</span>
                  <span className="pill ok">Aktif</span>
                </div>
                <div className="arch-desc">
                  • Çift Esc acil durdurma aktif<br />
                  • Fare sol üst köşe failsafe aktif<br />
                  • Ses başlangıçta her zaman kapalı<br />
                  • Ekran görüntüleri yalnızca RAM'de
                </div>
              </div>
            </div>
          </div>
        )}
      </main>
    </div>
  );
}
