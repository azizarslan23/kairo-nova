export interface LayerStatus {
  active: boolean;
  mode: string;
  detail: string;
}

export interface ArchitectureInfo {
  python: LayerStatus;
  typescript: LayerStatus;
  rust: LayerStatus;
  cpp: LayerStatus;
}

export interface SpecialistInfo {
  id: string;
  name: string;
  role: string;
  accent: string;
}

export interface ProjectItem {
  id: string;
  name: string;
  goal: string;
  status: string;
  specialist: string;
  notes: string;
  created_at: string;
  updated_at: string;
}

export interface LiveInfo {
  running?: boolean;
  speed_mode?: string;
  mouse_speed?: number;
  emergency_stopped?: boolean;
  [key: string]: unknown;
}

export interface KnowledgeItem {
  id: number;
  category: string;
  title: string;
  content: string;
  tags: string;
  updated_at: string;
}

export interface KnowledgeStats {
  messages?: number;
  sessions?: number;
  preferences?: number;
  tasks?: number;
  knowledge_items?: number;
  db_size_kb?: number;
}

export interface OcrLine {
  text: string;
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface OcrReadResponse {
  ok: boolean;
  engine?: string;
  language?: string;
  active_window?: string;
  text?: string;
  lines?: OcrLine[];
  line_count?: number;
  error?: string;
}

export interface OcrMatch {
  text: string;
  line: string;
  x: number;
  y: number;
  match_type: string;
}

export interface OcrFindResponse {
  ok: boolean;
  engine?: string;
  query?: string;
  matches?: OcrMatch[];
  clicked?: OcrMatch;
  total_matches?: number;
  error?: string;
}

export interface KairoStatus {
  ok: boolean;
  assistant: string;
  tagline: string;
  model: string;
  autonomous_mode: boolean;
  voice_on_startup: boolean;
  tools_count: number;
  uptime_seconds: number;
  active_window: string;
  cpu_pct: number;
  ram_pct: number;
  ram_used_gb: number;
  ram_total_gb: number;
  live: LiveInfo;
  architecture?: ArchitectureInfo;
  memory_stats?: { tasks: number; projects: number };
  knowledge_stats?: KnowledgeStats;
  specialists?: SpecialistInfo[];
}

export interface ModeUpdate {
  speed_mode?: "default" | "fastest";
  mouse_speed?: number;
  autonomous_mode?: boolean;
  emergency_action?: "stop" | "reset";
}

export interface HistoryItem {
  id: string;
  project_id?: string | null;
  timestamp: string;
  prompt: string;
  specialist?: string;
  status: "running" | "done" | "stopped" | "error";
  steps: number;
  elapsed: number;
  reply: string;
}

export type WsEvent =
  | { type: "ready"; message: string }
  | { type: "routed"; specialist: SpecialistInfo; plan: string[] }
  | { type: "thinking"; text: string }
  | { type: "step"; text: string }
  | { type: "reply"; text: string; specialist?: string; steps: number; elapsed: number }
  | { type: "stopped"; message: string }
  | { type: "error"; text: string };
