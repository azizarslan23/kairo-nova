import type {
  HistoryItem,
  KairoStatus,
  KnowledgeItem,
  ModeUpdate,
  OcrFindResponse,
  OcrReadResponse,
  ProjectItem,
  WsEvent
} from "./types";

export class KairoClient {
  private ws: WebSocket | null = null;
  private reconnectTimer: number | null = null;
  private baseUrl: string;
  private shouldReconnect = true;

  constructor(baseUrl = window.location.origin) {
    this.baseUrl = baseUrl.replace(/\/$/, "");
  }

  async getStatus(): Promise<KairoStatus> {
    const res = await fetch(`${this.baseUrl}/api/status`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
  }

  async updateMode(payload: ModeUpdate): Promise<KairoStatus> {
    const res = await fetch(`${this.baseUrl}/api/mode`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
  }

  async getHistory(): Promise<HistoryItem[]> {
    const res = await fetch(`${this.baseUrl}/api/history`);
    if (!res.ok) return [];
    const data = await res.json();
    return Array.isArray(data.items) ? data.items : [];
  }

  async getProjects(): Promise<ProjectItem[]> {
    const res = await fetch(`${this.baseUrl}/api/projects`);
    if (!res.ok) return [];
    const data = await res.json();
    return Array.isArray(data.items) ? data.items : [];
  }

  async createProject(payload: { name: string; goal: string; specialist: string }): Promise<ProjectItem | null> {
    const res = await fetch(`${this.baseUrl}/api/projects`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    if (!res.ok) return null;
    const data = await res.json();
    return data.project ?? null;
  }

  async clearOverlay(): Promise<void> {
    await fetch(`${this.baseUrl}/api/overlay/clear`, { method: "POST" });
  }

  async getKnowledge(query = ""): Promise<KnowledgeItem[]> {
    const qs = query.trim() ? `?q=${encodeURIComponent(query.trim())}` : "";
    const res = await fetch(`${this.baseUrl}/api/knowledge${qs}`);
    if (!res.ok) return [];
    const data = await res.json();
    return Array.isArray(data.items) ? data.items : [];
  }

  async saveKnowledge(payload: {
    title: string;
    content: string;
    category: string;
    tags: string;
  }): Promise<boolean> {
    const res = await fetch(`${this.baseUrl}/api/knowledge`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    return res.ok;
  }

  async deleteKnowledge(itemId: number): Promise<boolean> {
    const res = await fetch(`${this.baseUrl}/api/knowledge/${itemId}`, { method: "DELETE" });
    return res.ok;
  }

  async ocrRead(lang = "tr"): Promise<OcrReadResponse> {
    const res = await fetch(`${this.baseUrl}/api/ocr/read`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ monitor: 1, lang })
    });
    return res.json();
  }

  async ocrFind(query: string, clickMatch = false, lang = "tr"): Promise<OcrFindResponse> {
    const res = await fetch(`${this.baseUrl}/api/ocr/find`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query, click_match: clickMatch, monitor: 1, lang })
    });
    return res.json();
  }

  connect(
    onEvent: (ev: WsEvent) => void,
    onStateChange?: (connected: boolean) => void
  ): void {
    this.shouldReconnect = true;
    const wsProto = this.baseUrl.startsWith("https") ? "wss" : "ws";
    const wsUrl = this.baseUrl.replace(/^https?/, wsProto) + "/ws";

    try {
      this.ws = new WebSocket(wsUrl);
    } catch {
      onStateChange?.(false);
      this.scheduleReconnect(onEvent, onStateChange);
      return;
    }

    this.ws.onopen = () => onStateChange?.(true);
    this.ws.onmessage = (msg) => {
      try {
        onEvent(JSON.parse(msg.data) as WsEvent);
      } catch {
        // ignore malformed frames
      }
    };
    this.ws.onerror = () => onStateChange?.(false);
    this.ws.onclose = () => {
      onStateChange?.(false);
      if (this.shouldReconnect) {
        this.scheduleReconnect(onEvent, onStateChange);
      }
    };
  }

  private scheduleReconnect(
    onEvent: (ev: WsEvent) => void,
    onStateChange?: (connected: boolean) => void
  ): void {
    if (this.reconnectTimer !== null) return;
    this.reconnectTimer = window.setTimeout(() => {
      this.reconnectTimer = null;
      if (this.shouldReconnect) this.connect(onEvent, onStateChange);
    }, 2500);
  }

  sendPrompt(text: string, specialist = "auto"): boolean {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return false;
    this.ws.send(JSON.stringify({ type: "chat", text, specialist }));
    return true;
  }

  stop(): void {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify({ type: "stop" }));
    }
  }

  disconnect(): void {
    this.shouldReconnect = false;
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    this.ws?.close();
    this.ws = null;
  }
}
