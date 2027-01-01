/** Typed HTTP client for the local A.R.C API. */

const inTauri = typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

/**
 * In the Tauri shell the UI is served from `tauri://localhost`, so the API needs an
 * absolute origin. When served by `arc serve` it is same-origin.
 */
export const API_ORIGIN = inTauri ? "http://127.0.0.1:8760" : "";
export const API = `${API_ORIGIN}/api`;
export const WS_URL = `${API_ORIGIN.replace(/^http/, "ws")}/ws`;

export class ApiError extends Error {
  status: number;
  body: unknown;
  constructor(status: number, message: string, body: unknown) {
    super(message);
    this.status = status;
    this.body = body;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API}${path}`, {
      headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
      ...init,
    });
  } catch (error) {
    throw new ApiError(0, `cannot reach the kernel at ${API_ORIGIN || "this origin"}`, error);
  }
  const text = await response.text();
  let body: unknown = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    body = text;
  }
  if (!response.ok) {
    const detail =
      (body && typeof body === "object" && "detail" in body ? String((body as any).detail) : "") ||
      (typeof body === "string" ? body : "") ||
      `HTTP ${response.status}`;
    throw new ApiError(response.status, detail, body);
  }
  return body as T;
}

const qs = (params: Record<string, unknown>) => {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "") continue;
    search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
};

export const api = {
  // system
  health: () => request<any>("/health"),
  status: () => request<any>("/status"),
  doctor: (probe = false) => request<any>(`/doctor${qs({ probe })}`),
  events: (limit = 100) => request<any>(`/events${qs({ limit })}`),
  settings: () => request<any>("/settings"),
  patchSettings: (patch: Record<string, unknown>) =>
    request<any>("/settings", { method: "PATCH", body: JSON.stringify(patch) }),
  listDirs: (path?: string) => request<any>(`/fs/dirs${qs({ path })}`),

  // virtual cursor (background computer use)
  cursorStatus: () => request<any>("/cursor"),
  cursorToggle: (enabled: boolean, color?: string) =>
    request<any>("/cursor/toggle", { method: "POST", body: JSON.stringify({ enabled, color }) }),
  cursorDemo: () => request<any>("/cursor/demo", { method: "POST" }),
  cursorPoint: (x: number, y: number, click = false) =>
    request<any>("/cursor/point", { method: "POST", body: JSON.stringify({ x, y, click }) }),
  cursorWiggle: (seconds = 0.8) =>
    request<any>(`/cursor/wiggle?seconds=${seconds}`, { method: "POST" }),

  // chat
  chat: (payload: { text: string; session_id?: string | null; stream?: boolean; wait?: boolean; cwd?: string | null; attachments?: string[] }) =>
    request<any>("/chat", { method: "POST", body: JSON.stringify(payload) }),
  sessions: (limit = 50) => request<{ sessions: any[] }>(`/sessions${qs({ limit })}`),
  session: (id: string) => request<any>(`/sessions/${id}`),
  createSession: () => request<any>("/sessions", { method: "POST" }),
  deleteSession: (id: string) => request<any>(`/sessions/${id}`, { method: "DELETE" }),
  renameSession: (id: string, title: string) =>
    request<any>(`/sessions/${id}/title`, { method: "POST", body: JSON.stringify({ title }) }),

  // missions
  missions: (params: Record<string, unknown> = {}) => request<{ missions: any[] }>(`/missions${qs(params)}`),
  activeMissions: () => request<{ missions: any[] }>("/missions/active"),
  mission: (id: string) => request<any>(`/missions/${id}`),
  cancelMission: (id: string) => request<any>(`/missions/${id}/cancel`, { method: "POST" }),
  resumeMission: (id: string) => request<any>(`/missions/${id}/resume`, { method: "POST" }),
  deleteMission: (id: string) => request<any>(`/missions/${id}`, { method: "DELETE" }),

  // memory
  memoryStats: () => request<any>("/memory/stats"),
  notes: (params: Record<string, unknown> = {}) => request<{ notes: any[] }>(`/memory/notes${qs(params)}`),
  addNote: (payload: Record<string, unknown>) =>
    request<any>("/memory/notes", { method: "POST", body: JSON.stringify(payload) }),
  updateNote: (id: string, payload: Record<string, unknown>) =>
    request<any>(`/memory/notes/${id}`, { method: "PATCH", body: JSON.stringify(payload) }),
  deleteNote: (id: string) => request<any>(`/memory/notes/${id}`, { method: "DELETE" }),
  searchMemory: (q: string, limit = 10) => request<any>(`/memory/search${qs({ q, limit })}`),
  decayMemory: () => request<any>("/memory/decay", { method: "POST" }),
  reindexMemory: () => request<any>("/memory/reindex", { method: "POST" }),
  preferences: () => request<{ preferences: any[] }>("/memory/preferences"),
  setPreference: (key: string, value: unknown) =>
    request<any>(`/memory/preferences/${encodeURIComponent(key)}`, { method: "PUT", body: JSON.stringify({ value }) }),
  deletePreference: (key: string) =>
    request<any>(`/memory/preferences/${encodeURIComponent(key)}`, { method: "DELETE" }),

  // models
  models: () => request<any>("/models"),
  modelCatalog: () => request<any>("/models/catalog"),
  routing: () => request<any>("/models/routing"),
  modelHealth: () => request<any>("/models/health", { method: "POST" }),
  availableModels: () => request<any>("/models/available"),
  profiles: () => request<any>("/models/profiles"),
  applyProfile: (id: string) =>
    request<any>("/models/profiles", { method: "POST", body: JSON.stringify({ id }) }),
  setRole: (role: string, models: string[]) =>
    request<any>("/models/roles", { method: "POST", body: JSON.stringify({ role, models }) }),
  setEffort: (effort: string) =>
    request<any>("/models/effort", { method: "POST", body: JSON.stringify({ effort }) }),
  benchmark: (models: string[] = [], timeoutS = 30) =>
    request<any>("/models/benchmark", {
      method: "POST",
      body: JSON.stringify({ models, timeout_s: timeoutS }),
    }),

  // tools
  tools: () => request<any>("/tools"),
  runTool: (name: string, args: Record<string, unknown>, dryRun = false) =>
    request<any>(`/tools/${encodeURIComponent(name)}/run`, {
      method: "POST",
      body: JSON.stringify({ args, dry_run: dryRun }),
    }),
  toolHistory: (params: Record<string, unknown> = {}) => request<any>(`/tools/history${qs(params)}`),

  // security
  policy: () => request<any>("/security/policy"),
  approvals: (status = "pending") => request<any>(`/security/approvals${qs({ status })}`),
  decideApproval: (id: string, granted: boolean, reason = "") =>
    request<any>(`/security/approvals/${id}`, { method: "POST", body: JSON.stringify({ granted, reason }) }),
  answerQuestion: (id: string, answers: string[]) =>
    request<any>(`/questions/${id}/answer`, { method: "POST", body: JSON.stringify({ answers }) }),
  auditLog: (limit = 100) => request<any>(`/security/audit${qs({ limit })}`),

  // projects
  projects: () => request<{ projects: any[] }>("/projects"),
  addProject: (path: string, name = "", description = "") =>
    request<any>("/projects", { method: "POST", body: JSON.stringify({ path, name, description }) }),
  deleteProject: (id: string) => request<any>(`/projects/${id}`, { method: "DELETE" }),
  detectProject: (id: string) => request<any>(`/projects/${id}/detect`, { method: "POST" }),

  // reports
  reports: () => request<any>("/reports/overview"),
  errorReport: () => request<any>("/reports/errors"),
  experienceReport: () => request<any>("/reports/experience"),

  // providers & secrets
  providers: () => request<any>("/providers"),
  provider: (id: string) => request<any>(`/providers/${encodeURIComponent(id)}`),
  probeProvider: (id: string, payload: Record<string, unknown> = {}) =>
    request<any>(`/providers/${encodeURIComponent(id)}/probe`, { method: "POST", body: JSON.stringify(payload) }),
  patchProvider: (id: string, payload: Record<string, unknown>) =>
    request<any>(`/providers/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify(payload) }),
  secrets: () => request<any>("/secrets"),
  setSecret: (name: string, value: string, target = "vault") =>
    request<any>(`/secrets/${encodeURIComponent(name)}`, { method: "PUT", body: JSON.stringify({ value, target }) }),
  deleteSecret: (name: string) =>
    request<any>(`/secrets/${encodeURIComponent(name)}`, { method: "DELETE" }),

  // artifacts and uploads
  artifacts: (missionId?: string) => request<any>(`/artifacts${qs({ mission_id: missionId })}`),
  artifactUrl: (id: string, thumb = false) => `${API}/artifacts/${encodeURIComponent(id)}/file${qs({ thumb })}`,
  upload: async (file: File): Promise<any> => {
    const form = new FormData();
    form.append("file", file, file.name);
    const response = await fetch(`${API}/uploads`, { method: "POST", body: form });
    const text = await response.text();
    let body: any = null;
    try {
      body = text ? JSON.parse(text) : null;
    } catch {
      body = text;
    }
    if (!response.ok) {
      throw new ApiError(response.status, body?.detail ? String(body.detail) : `HTTP ${response.status}`, body);
    }
    return body;
  },

  // proactivity
  schedules: () => request<any>("/schedules"),
  createSchedule: (payload: { prompt: string; when: string; name?: string; cwd?: string | null }) =>
    request<any>("/schedules", { method: "POST", body: JSON.stringify(payload) }),
  patchSchedule: (id: string, payload: Record<string, unknown>) =>
    request<any>(`/schedules/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify(payload) }),
  deleteSchedule: (id: string) => request<any>(`/schedules/${encodeURIComponent(id)}`, { method: "DELETE" }),
  runSchedule: (id: string) => request<any>(`/schedules/${encodeURIComponent(id)}/run`, { method: "POST" }),
  notifications: (unreadOnly = false) => request<any>(`/notifications${qs({ unread_only: unreadOnly })}`),
  markNotificationRead: (id: string, read = true) =>
    request<any>(`/notifications/${encodeURIComponent(id)}/read${qs({ read })}`, { method: "POST" }),
  markAllNotificationsRead: () => request<any>("/notifications/read-all", { method: "POST" }),
  deleteNotification: (id: string) =>
    request<any>(`/notifications/${encodeURIComponent(id)}`, { method: "DELETE" }),

  // voice
  voiceStatus: () => request<any>("/voice/status"),
  voiceDevices: () => request<any>("/voice/devices"),
  transcribe: async (blob: Blob, language = ""): Promise<any> => {
    const form = new FormData();
    form.append("file", blob, "speech.wav");
    form.append("language", language);
    const response = await fetch(`${API}/voice/transcribe`, { method: "POST", body: form });
    const text = await response.text();
    let body: any = null;
    try {
      body = text ? JSON.parse(text) : null;
    } catch {
      body = text;
    }
    if (!response.ok) {
      throw new ApiError(response.status, body?.detail ? String(body.detail) : `HTTP ${response.status}`, body);
    }
    return body;
  },
  voiceSpeak: (text: string, language = "") =>
    request<any>("/voice/speak", { method: "POST", body: JSON.stringify({ text, language }) }),
  voicePrepare: (voice = "", language = "") =>
    request<any>("/voice/prepare", { method: "POST", body: JSON.stringify({ voice, language }) }),
  voiceImport: async (form: FormData) => {
    const response = await fetch(`${API}/voice/import`, { method: "POST", body: form });
    const text = await response.text();
    let body: any = null;
    try {
      body = text ? JSON.parse(text) : null;
    } catch {
      body = text;
    }
    if (!response.ok) {
      throw new ApiError(response.status, body?.detail ? String(body.detail) : `HTTP ${response.status}`, body);
    }
    return body;
  },
  voiceDelete: (id: string) => request<any>(`/voice/voices/${encodeURIComponent(id)}`, { method: "DELETE" }),
  voiceAudio: async (text: string, voice = "", language = "", rate = 100): Promise<Blob> => {
    const response = await fetch(`${API}/voice/speak`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, voice, language, rate }),
    });
    if (!response.ok) {
      let detail = `HTTP ${response.status}`;
      try {
        const body = await response.json();
        if (body?.detail) detail = String(body.detail);
      } catch {
        /* not JSON */
      }
      throw new ApiError(response.status, detail, null);
    }
    return response.blob();
  },
  voiceListen: (payload: Record<string, unknown> = {}) =>
    request<any>("/voice/listen", { method: "POST", body: JSON.stringify(payload) }),
  voiceStop: () => request<any>("/voice/stop", { method: "POST" }),
  voiceContinuous: (start: boolean) =>
    request<any>("/voice/continuous", { method: "POST", body: JSON.stringify({ start }) }),
};
