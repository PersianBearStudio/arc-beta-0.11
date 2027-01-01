/** A tiny observable store. One state object, explicit actions, no framework lock-in. */

import { useSyncExternalStore } from "react";
import { api, ApiError } from "./api";
import { defaultVoiceFor, voiceChat } from "./voice";
import type {
  ActivityItem,
  Approval,
  DoctorReport,
  KernelStatus,
  LiveStatus,
  Message,
  MissionDetail,
  Note,
  PolicyAudit,
  Project,
  QuestionRequest,
  RecallHit,
  Session,
  StreamEvent,
  ToolInfo,
  ToolCallRow,
  Trace,
  ViewId,
} from "./types";

export interface Toast {
  id: number;
  kind: "ok" | "err" | "info";
  text: string;
}

export interface AppState {
  view: ViewId;
  lang: "en" | "fa";
  connection: "connecting" | "open" | "closed";
  health: { app: string; version: string; tools: number; providers: string[]; engine?: string } | null;
  status: KernelStatus | null;
  doctor: DoctorReport | null;

  sessions: Session[];
  activeSessionId: string | null;
  messages: Message[];
  streaming: string;
  /** A finished-but-uncommitted answer, held until the reveal catches up. */
  pendingFinal: Record<string, any> | null;
  isThinking: boolean;
  /** The mission the current turn is running, so "Stop" can actually cancel it. */
  activeMissionId: string | null;
  phase: string | null;
  phaseTrace: string[];
  plan: any | null;

  missions: any[];
  selectedMissionId: string | null;
  missionDetail: MissionDetail | null;

  tools: ToolInfo[];
  toolStats: any;
  toolHistory: ToolCallRow[];

  notes: Note[];
  memoryHits: RecallHit[];
  memoryQuery: string;
  preferences: any[];
  memoryStats: any;

  providers: any[];
  routing: any;
  modelHealth: any;
  providerList: any[];
  providerDetail: Record<string, any>;
  secrets: any;
  lastProbe: any;
  appSettings: any;
  schedules: any[];
  notifications: any[];
  unread: number;
  attachments: any[];
  cursor: any;

  policy: PolicyAudit | null;
  approvals: Approval[];
  questions: QuestionRequest[];
  auditLog: any[];

  projects: Project[];
  reports: any;
  errors: any;

  voice: any;
  voiceState: string;
  voiceDevices: any;
  voiceName: string;
  voiceRate: number;
  speakReplies: boolean;
  voiceNarration: boolean;
  /** Message currently being read aloud from the chat (if any). */
  readingMessageId: string | null;
  showReasoning: boolean;
  liveTrace: Trace;
  /** Latest live status from the core (connecting / waiting / thinking / writing / tool …). */
  liveStatus: LiveStatus | null;
  transcribing: boolean;
  lastTranscript: string | null;
  activity: ActivityItem[];
  toast: Toast | null;
  busy: Record<string, boolean>;
}

const initialState: AppState = {
  view: "command",
  lang: "en",
  connection: "connecting",
  health: null,
  status: null,
  doctor: null,
  sessions: [],
  activeSessionId: null,
  messages: [],
  streaming: "",
  pendingFinal: null,
  isThinking: false,
  activeMissionId: null,
  phase: null,
  phaseTrace: [],
  plan: null,
  missions: [],
  selectedMissionId: null,
  missionDetail: null,
  tools: [],
  toolStats: null,
  toolHistory: [],
  notes: [],
  memoryHits: [],
  memoryQuery: "",
  preferences: [],
  memoryStats: null,
  providers: [],
  routing: null,
  modelHealth: null,
  providerList: [],
  providerDetail: {},
  secrets: null,
  lastProbe: null,
  appSettings: null,
  schedules: [],
  notifications: [],
  unread: 0,
  attachments: [],
  cursor: null,
  policy: null,
  approvals: [],
  questions: [],
  auditLog: [],
  projects: [],
  reports: null,
  errors: null,
  voice: null,
  voiceState: "idle",
  voiceDevices: null,
  voiceName: "",
  voiceRate: 100,
  speakReplies: false,
  voiceNarration: true,
  readingMessageId: null,
  showReasoning: false,
  liveTrace: {},
  liveStatus: null,
  transcribing: false,
  lastTranscript: null,
  activity: [],
  toast: null,
  busy: {},
};

let state: AppState = initialState;
const listeners = new Set<() => void>();

/** Page-load time. Anything earlier is replayed history, not live events. */
const PAGE_EPOCH = Date.now() / 1000;

function commit(patch: Partial<AppState> | ((current: AppState) => Partial<AppState>)) {
  const next = typeof patch === "function" ? patch(state) : patch;
  state = { ...state, ...next };
  listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function useStore(): AppState {
  return useSyncExternalStore(subscribe, () => state, () => state);
}

export function getState(): AppState {
  return state;
}

// ---------------------------------------------------------------------------
// helpers
// ---------------------------------------------------------------------------

let toastTimer: number | undefined;
let toastId = 0;

export function toast(kind: Toast["kind"], text: string) {
  toastId += 1;
  commit({ toast: { id: toastId, kind, text } });
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => commit({ toast: null }), kind === "err" ? 7000 : 4200);
}

function busy(key: string, value: boolean) {
  commit((current) => ({ busy: { ...current.busy, [key]: value } }));
}

function describeError(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error) return error.message;
  return String(error);
}

function pushActivity(item: Omit<ActivityItem, "id" | "ts">) {
  const entry: ActivityItem = { ...item, id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`, ts: Date.now() / 1000 };
  commit((current) => ({ activity: [entry, ...current.activity].slice(0, 250) }));
}

let missionRefreshTimer: number | undefined;
function scheduleMissionRefresh() {
  window.clearTimeout(missionRefreshTimer);
  missionRefreshTimer = window.setTimeout(() => {
    void actions.loadMissions();
  }, 350);
}

// ---------------------------------------------------------------------------
// actions
// ---------------------------------------------------------------------------

export const actions = {
  setView(view: ViewId) {
    commit({ view });
    if (view === "missions") void actions.loadMissions();
    if (view === "tools") void actions.loadTools();
    if (view === "memory") void actions.loadMemory();
    if (view === "models") void actions.loadModels();
    if (view === "security") void actions.loadSecurity();
    if (view === "projects") void actions.loadProjects();
    if (view === "reports") void actions.loadReports();
    if (view === "voice") void actions.loadVoice();
  },

  setLang(lang: "en" | "fa") {
    commit({ lang });
    document.documentElement.dir = lang === "fa" ? "rtl" : "ltr";
    document.documentElement.lang = lang;
    const voice = state.voiceName && state.voiceName.startsWith(lang === "en" ? "en-" : "fa-") ? state.voiceName : defaultVoiceFor(lang);
    if (voice !== state.voiceName) commit({ voiceName: voice });
    voiceChat.setConfig({ lang: lang === "fa" ? "fa" : "en", voice, rate: state.voiceRate });
    try {
      localStorage.setItem("arc.lang", lang);
    } catch {
      /* storage may be unavailable */
    }
  },

  async init() {
    try {
      const stored = localStorage.getItem("arc.lang");
      if (stored === "fa" || stored === "en") actions.setLang(stored);
      const speak = localStorage.getItem("arc.autoReadReplies");
      if (speak === "0" || speak === "1") commit({ speakReplies: speak === "1" });
      const narrate = localStorage.getItem("arc.voiceNarration");
      if (narrate === "0" || narrate === "1") commit({ voiceNarration: narrate === "1" });
      const reasoning = localStorage.getItem("arc.showModelReasoning");
      if (reasoning === "0" || reasoning === "1") commit({ showReasoning: reasoning === "1" });
      const voiceName = localStorage.getItem("arc.voiceName") || "";
      const voiceRate = Number(localStorage.getItem("arc.voiceRate") || "100");
      const rate = Number.isFinite(voiceRate) ? Math.max(75, Math.min(150, voiceRate)) : 100;
      const usable = voiceName && voiceName.startsWith(state.lang === "en" ? "en-" : "fa-") ? voiceName : defaultVoiceFor(state.lang);
      commit({ voiceName: usable, voiceRate: rate });
      voiceChat.setConfig({
        lang: state.lang === "fa" ? "fa" : "en",
        voice: usable,
        rate,
      });
    } catch {
      /* ignore */
    }
    await Promise.allSettled([
      actions.loadHealth(),
      actions.loadDoctor(),
      actions.loadSessions(),
      actions.loadProviderSummary(),
      actions.loadApprovals(),
      actions.loadVoice(),
      actions.loadSettings(),
      actions.loadSchedules(),
      actions.loadNotifications(),
      actions.loadRouting(),
      actions.loadCursor(),
    ]);
    if (!state.activeSessionId) {
      const latest = state.sessions[0];
      if (latest) await actions.selectSession(latest.id);
    }
  },

  async loadHealth() {
    try {
      const [health, status] = await Promise.all([api.health(), api.status()]);
      commit({ health, status });
    } catch (error) {
      pushActivity({ kind: "error", title: "Kernel unreachable", detail: describeError(error) });
    }
  },

  async loadDoctor(probe = false) {
    busy("doctor", true);
    try {
      commit({ doctor: await api.doctor(probe) });
    } catch (error) {
      toast("err", describeError(error));
    } finally {
      busy("doctor", false);
    }
  },

  async loadSessions() {
    try {
      const { sessions } = await api.sessions();
      commit({ sessions });
    } catch (error) {
      pushActivity({ kind: "error", title: "Cannot load sessions", detail: describeError(error) });
    }
  },

  async selectSession(sessionId: string) {
    commit({
      activeSessionId: sessionId,
      view: "chat",
      streaming: "",
      pendingFinal: null,
      isThinking: false,
      liveTrace: {},
      liveStatus: null,
      phase: null,
      activeMissionId: null,
    });
    try {
      const detail = await api.session(sessionId);
      commit({ messages: detail.messages, streaming: "", isThinking: false, liveTrace: {}, liveStatus: null, pendingFinal: null });
    } catch (error) {
      toast("err", describeError(error));
    }
  },

  async newSession() {
    // Reuse an empty conversation instead of stacking untitled rows in the sidebar.
    const empty = state.sessions.find((item) => item.message_count === 0);
    if (empty) {
      await actions.selectSession(empty.id);
      commit({ view: "chat" });
      return;
    }
    try {
      const session = await api.createSession();
      commit({
        sessions: [session, ...state.sessions],
        activeSessionId: session.id,
        messages: [],
        streaming: "",
        pendingFinal: null,
        isThinking: false,
        liveTrace: {},
        liveStatus: null,
        activeMissionId: null,
        view: "chat",
      });
    } catch (error) {
      toast("err", describeError(error));
    }
  },

  async refreshSession() {
    const id = state.activeSessionId;
    if (!id) return;
    try {
      const detail = await api.session(id);
      commit({ messages: detail.messages });
      void actions.loadSessions();
    } catch {
      /* the session may have been deleted */
    }
  },

  async send(text: string) {
    const trimmed = text.trim();
    if (!trimmed && state.attachments.length === 0) return;
    const attachmentIds = state.attachments.map((item) => item.id);
    const optimistic: Message = {
      id: `local-${Date.now()}`,
      session_id: state.activeSessionId ?? "",
      role: "user",
      content: trimmed + (state.attachments.length ? `\n\n📎 ${state.attachments.map((a) => a.name).join(", ")}` : ""),
      reasoning: "",
      tokens_in: 0,
      tokens_out: 0,
      created_at: Date.now() / 1000,
      meta: {},
    };
    commit((current) => ({
      messages: [...current.messages, optimistic],
      streaming: "",
      isThinking: true,
      activeMissionId: null,
      phase: "observe",
      phaseTrace: [],
      liveTrace: { phases: ["observe"], steps: [], reasoning: [] },
      liveStatus: { stage: "preparing", at: Date.now() },
    }));
    try {
      const response = await api.chat({
        text: trimmed || "(see the attached files)",
        session_id: state.activeSessionId,
        stream: true,
        wait: false,
        attachments: attachmentIds,
      });
      if (response?.session_id && response.session_id !== state.activeSessionId) {
        commit({ activeSessionId: response.session_id });
      }
      commit({ attachments: [] });
      void actions.loadSessions();
    } catch (error) {
      commit({ isThinking: false });
      toast("err", describeError(error));
      pushActivity({ kind: "error", title: "Turn failed to start", detail: describeError(error) });
    }
  },

  async commitFinal() {
    if (!state.pendingFinal) {
      if (state.streaming) commit({ streaming: "" });
      return;
    }
    const payload = state.pendingFinal;
    commit((current) => ({ ...finalizeStored(current, payload), isThinking: false, liveTrace: {}, liveStatus: null }));
    void actions.refreshSession();
  },

  async stopTurn() {
    const fa = state.lang === "fa";
    const missionId =
      state.activeMissionId || state.missions.find((mission) => mission.status === "running")?.id;
    if (!missionId) {
      // A plain answer (no mission yet) cannot be cancelled on the server; stop showing
      // the wait state locally so the button always does something visible.
      if (state.isThinking) commit({ isThinking: false, phase: null, liveTrace: {}, liveStatus: null });
      toast("info", fa ? "چیزی برای توقف نیست" : "nothing to stop");
      return;
    }
    try {
      await api.cancelMission(missionId);
      toast("ok", fa ? "درخواست توقف ثبت شد" : "cancellation requested");
    } catch (error) {
      toast("err", describeError(error));
    }
  },

  // -- missions ------------------------------------------------------------

  async loadMissions() {
    try {
      const { missions } = await api.missions({ limit: 50 });
      commit({ missions });
      if (state.selectedMissionId) {
        void actions.loadMissionDetail(state.selectedMissionId, true);
      }
    } catch (error) {
      pushActivity({ kind: "error", title: "Cannot load missions", detail: describeError(error) });
    }
  },

  async loadMissionDetail(missionId: string, quiet = false) {
    commit({ selectedMissionId: missionId });
    if (!quiet) commit({ selectedMissionId: missionId });
    try {
      const detail = await api.mission(missionId);
      commit({ missionDetail: detail });
    } catch (error) {
      if (!quiet) toast("err", describeError(error));
    }
  },

  async cancelMission(missionId: string) {
    try {
      await api.cancelMission(missionId);
      toast("ok", "cancellation requested");
      void actions.loadMissions();
    } catch (error) {
      toast("err", describeError(error));
    }
  },

  async resumeMission(missionId: string) {
    try {
      await api.resumeMission(missionId);
      toast("ok", "mission resumed");
      void actions.loadMissions();
    } catch (error) {
      toast("err", describeError(error));
    }
  },

  async deleteMission(missionId: string) {
    try {
      await api.deleteMission(missionId);
      commit((current) => ({
        missions: current.missions.filter((mission) => mission.id !== missionId),
        missionDetail: current.missionDetail?.mission.id === missionId ? null : current.missionDetail,
      }));
      toast("ok", "mission removed from history");
    } catch (error) {
      toast("err", describeError(error));
    }
  },

  // -- tools ---------------------------------------------------------------

  async loadTools() {
    busy("tools", true);
    try {
      const body = await api.tools();
      commit({ tools: body.tools, toolStats: body.stats });
      const history = await api.toolHistory({ limit: 120 });
      commit({ toolHistory: history.calls });
    } catch (error) {
      toast("err", describeError(error));
    } finally {
      busy("tools", false);
    }
  },

  async runTool(name: string, args: Record<string, unknown>, dryRun = false) {
    busy(`tool:${name}`, true);
    try {
      const result = await api.runTool(name, args, dryRun);
      pushActivity({
        kind: "tool",
        title: name,
        detail: result.ok ? (result.output || "ok").slice(0, 160) : result.error,
        ok: result.ok,
      });
      void actions.loadTools();
      return result;
    } catch (error) {
      toast("err", describeError(error));
      return null;
    } finally {
      busy(`tool:${name}`, false);
    }
  },

  // -- memory --------------------------------------------------------------

  async loadMemory() {
    busy("memory", true);
    try {
      const [notes, stats, preferences] = await Promise.all([
        api.notes({ limit: 200 }),
        api.memoryStats(),
        api.preferences(),
      ]);
      commit({ notes: notes.notes, memoryStats: stats, preferences: preferences.preferences });
    } catch (error) {
      toast("err", describeError(error));
    } finally {
      busy("memory", false);
    }
  },

  async searchMemory(query: string) {
    commit({ memoryQuery: query });
    if (!query.trim()) {
      commit({ memoryHits: [] });
      return;
    }
    try {
      const result = await api.searchMemory(query, 12);
      commit({ memoryHits: result.hits });
    } catch (error) {
      toast("err", describeError(error));
    }
  },

  async addNote(payload: { content: string; kind: string; title: string; salience: number }) {
    try {
      await api.addNote(payload);
      toast("ok", "memory stored");
      void actions.loadMemory();
    } catch (error) {
      toast("err", describeError(error));
    }
  },

  async deleteNote(id: string) {
    try {
      await api.deleteNote(id);
      commit((current) => ({ notes: current.notes.filter((note) => note.id !== id) }));
      toast("ok", "memory erased");
    } catch (error) {
      toast("err", describeError(error));
    }
  },

  async pinNote(note: Note) {
    try {
      await api.updateNote(note.id, { pinned: !note.pinned });
      void actions.loadMemory();
    } catch (error) {
      toast("err", describeError(error));
    }
  },

  async decayMemory() {
    try {
      const result = await api.decayMemory();
      toast("ok", `decayed ${result.decayed || 0}, archived ${result.archived || 0}`);
      void actions.loadMemory();
    } catch (error) {
      toast("err", describeError(error));
    }
  },

  async setPreference(key: string, value: unknown) {
    try {
      await api.setPreference(key, value);
      const preferences = await api.preferences();
      commit({ preferences: preferences.preferences });
    } catch (error) {
      toast("err", describeError(error));
    }
  },

  // -- models --------------------------------------------------------------

  async loadProviderSummary() {
    try {
      const summary = await api.providers();
      commit({ providerList: summary.providers });
    } catch {
      /* the model label is cosmetic */
    }
  },

  async loadApprovals() {
    try {
      const body = await api.approvals("pending");
      commit({ approvals: body.pending });
    } catch {
      /* approvals are optional on first load */
    }
  },

  async attachFiles(files: FileList | File[]) {
    const list = Array.from(files).slice(0, 8);
    if (!list.length) return;
    busy("upload", true);
    try {
      for (const file of list) {
        const uploaded = await api.upload(file);
        commit((current) => ({
          attachments: [
            ...current.attachments.filter((item) => item.id !== uploaded.id),
            uploaded,
          ].slice(0, 8),
        }));
      }
      toast("ok", state.lang === "fa" ? `${list.length} فایل پیوست شد` : `${list.length} file(s) attached`);
    } catch (error) {
      toast("err", describeError(error));
    } finally {
      busy("upload", false);
    }
  },

  removeAttachment(id: string) {
    commit((current) => ({ attachments: current.attachments.filter((item) => item.id !== id) }));
  },

  async loadSchedules() {
    try {
      const body = await api.schedules();
      commit({ schedules: body.schedules });
    } catch {
      /* schedules are optional */
    }
  },

  async loadNotifications() {
    try {
      const body = await api.notifications();
      commit({ notifications: body.notifications, unread: body.unread });
    } catch {
      /* notifications are optional */
    }
  },

  async createSchedule(prompt: string, when: string, name = "") {
    try {
      const created = await api.createSchedule({ prompt, when, name });
      toast("ok", `${created.when}`);
      void actions.loadSchedules();
      return created;
    } catch (error) {
      toast("err", describeError(error));
      return null;
    }
  },

  async deleteSchedule(id: string) {
    try {
      await api.deleteSchedule(id);
      commit((current) => ({ schedules: current.schedules.filter((item) => item.id !== id) }));
    } catch (error) {
      toast("err", describeError(error));
    }
  },

  async toggleSchedule(id: string, enabled: boolean) {
    try {
      await api.patchSchedule(id, { enabled });
      void actions.loadSchedules();
    } catch (error) {
      toast("err", describeError(error));
    }
  },

  async runSchedule(id: string) {
    busy(`schedule:${id}`, true);
    try {
      const result = await api.runSchedule(id);
      toast(result.ok ? "ok" : "err", result.ok ? "ran successfully" : result.error || "run failed");
      void actions.loadSchedules();
      void actions.loadNotifications();
      void actions.loadSessions();
    } catch (error) {
      toast("err", describeError(error));
    } finally {
      busy(`schedule:${id}`, false);
    }
  },

  async markNotificationRead(id: string) {
    try {
      const result = await api.markNotificationRead(id, true);
      commit((current) => ({
        notifications: current.notifications.map((item) =>
          item.id === id ? { ...item, read: 1 } : item,
        ),
        unread: result.unread ?? current.unread,
      }));
    } catch (error) {
      toast("err", describeError(error));
    }
  },

  async markAllNotificationsRead() {
    try {
      await api.markAllNotificationsRead();
      commit((current) => ({
        notifications: current.notifications.map((item) => ({ ...item, read: 1 })),
        unread: 0,
      }));
    } catch (error) {
      toast("err", describeError(error));
    }
  },

  async deleteNotification(id: string) {
    try {
      await api.deleteNotification(id);
      commit((current) => ({
        notifications: current.notifications.filter((item) => item.id !== id),
      }));
    } catch (error) {
      toast("err", describeError(error));
    }
  },

  async loadRouting() {
    try {
      commit({ routing: await api.routing() });
    } catch {
      /* routing is a display nicety until it loads */
    }
  },

  async loadCursor() {
    try {
      commit({ cursor: await api.cursorStatus() });
    } catch {
      /* the pointer is optional */
    }
  },

  async toggleCursorMode(enabled: boolean) {
    busy("cursor", true);
    try {
      const status = await api.cursorToggle(enabled);
      commit((current) => ({
        cursor: status,
        appSettings: current.appSettings
          ? {
              ...current.appSettings,
              cursor: { ...(current.appSettings.cursor || {}), enabled: Boolean(status.enabled) },
            }
          : current.appSettings,
      }));
      if (enabled && status.enabled) {
        toast("ok", state.lang === "fa" ? "حالت نشانگر فعال شد" : "Cursor mode is on");
        // A short visible tour so the pointer announces itself.
        void api.cursorDemo().catch(() => null);
      } else if (enabled) {
        toast("err", String(status.reason || (state.lang === "fa" ? "نشانگر مجازی در دسترس نیست" : "the virtual pointer is unavailable")));
      } else {
        toast("info", state.lang === "fa" ? "حالت نشانگر خاموش شد" : "Cursor mode is off");
      }
    } catch (error) {
      toast("err", describeError(error));
    } finally {
      busy("cursor", false);
    }
  },

  async loadModels() {
    busy("models", true);
    try {
      const [models, routing, providers, secrets] = await Promise.all([
        api.models(),
        api.routing(),
        api.providers(),
        api.secrets().catch(() => null),
      ]);
      commit({ providers: models.providers, routing, providerList: providers.providers, secrets });
      const nvidia = providers.providers.find((item: any) => item.kind === "nvidia");
      if (nvidia) {
        const detail = await api.provider(nvidia.id).catch(() => null);
        if (detail) commit((current) => ({ providerDetail: { ...current.providerDetail, [nvidia.id]: detail } }));
      }
    } catch (error) {
      toast("err", describeError(error));
    } finally {
      busy("models", false);
    }
  },

  async probeProvider(providerId: string, chat = false) {
    busy(`probe:${providerId}`, true);
    try {
      const result = await api.probeProvider(providerId, { chat, prompt: "Reply with the single word: ready" });
      commit({ lastProbe: result });
      if (result.ok) {
        toast("ok", `${providerId} answered in ${Math.round(result.latency_ms)}ms${chat && result.chat?.usage ? ` · ${result.chat.usage.total_tokens} tokens` : ""}`);
      } else {
        toast("err", `${providerId}: ${result.error || "unreachable"}`);
      }
      const detail = await api.provider(providerId).catch(() => null);
      if (detail) commit((current) => ({ providerDetail: { ...current.providerDetail, [providerId]: detail } }));
      return result;
    } catch (error) {
      toast("err", describeError(error));
      return null;
    } finally {
      busy(`probe:${providerId}`, false);
    }
  },

  async setReasoningEffort(providerId: string, effort: string) {
    try {
      await api.patchProvider(providerId, { reasoning_effort: effort });
      toast("ok", `reasoning effort → ${effort}`);
      void actions.loadModels();
    } catch (error) {
      toast("err", describeError(error));
    }
  },

  async saveSecret(name: string, value: string) {
    if (!value.trim()) return;
    busy("secret", true);
    try {
      const result = await api.setSecret(name, value.trim());
      toast("ok", `${name} stored in ${result.target}`);
      const secrets = await api.secrets().catch(() => null);
      commit({ secrets });
      void actions.loadModels();
    } catch (error) {
      toast("err", describeError(error));
    } finally {
      busy("secret", false);
    }
  },

  async removeSecret(name: string) {
    try {
      await api.deleteSecret(name);
      const secrets = await api.secrets().catch(() => null);
      commit({ secrets });
      toast("ok", `${name} removed`);
    } catch (error) {
      toast("err", describeError(error));
    }
  },

  async probeModels() {
    busy("modelHealth", true);
    try {
      const health = await api.modelHealth();
      commit({ modelHealth: health });
      const routing = await api.routing();
      commit({ routing });
      toast(health.usable_providers > 0 ? "ok" : "err", `${health.usable_providers || 0} provider(s) answered`);
    } catch (error) {
      toast("err", describeError(error));
    } finally {
      busy("modelHealth", false);
    }
  },

  // -- security ------------------------------------------------------------

  async loadSecurity() {
    try {
      const [policy, approvals, audit] = await Promise.all([
        api.policy(),
        api.approvals("pending"),
        api.auditLog(120),
      ]);
      commit({ policy, approvals: approvals.pending, auditLog: audit.calls });
    } catch (error) {
      toast("err", describeError(error));
    }
  },

  async decideApproval(id: string, granted: boolean, reason = "") {
    try {
      await api.decideApproval(id, granted, reason);
      commit((current) => ({ approvals: current.approvals.filter((approval) => approval.id !== id) }));
      const fa = state.lang === "fa";
      toast(granted ? "ok" : "info", granted ? (fa ? "تأیید شد" : "approved") : fa ? "رد شد" : "denied");
      void actions.loadSecurity();
    } catch (error) {
      toast("err", describeError(error));
    }
  },

  async answerQuestion(id: string, answers: string[]) {
    try {
      await api.answerQuestion(id, answers);
      commit((current) => ({ questions: current.questions.filter((question) => question.id !== id) }));
    } catch (error) {
      toast("err", describeError(error));
    }
  },

  // -- projects ------------------------------------------------------------

  async loadProjects() {
    try {
      const { projects } = await api.projects();
      commit({ projects });
    } catch (error) {
      toast("err", describeError(error));
    }
  },

  async addProject(path: string, name = "") {
    try {
      await api.addProject(path, name);
      toast("ok", "project registered");
      void actions.loadProjects();
    } catch (error) {
      toast("err", describeError(error));
    }
  },

  async detectProject(id: string) {
    busy(`detect:${id}`, true);
    try {
      const result = await api.detectProject(id);
      toast("ok", `${result.project?.stack?.join(", ") || "analysed"}`);
      void actions.loadProjects();
    } catch (error) {
      toast("err", describeError(error));
    } finally {
      busy(`detect:${id}`, false);
    }
  },

  async removeProject(id: string) {
    try {
      await api.deleteProject(id);
      commit((current) => ({ projects: current.projects.filter((project) => project.id !== id) }));
    } catch (error) {
      toast("err", describeError(error));
    }
  },

  // -- reports -------------------------------------------------------------

  async loadReports() {
    busy("reports", true);
    try {
      const [reports, errors, experience] = await Promise.all([
        api.reports(),
        api.errorReport(),
        api.experienceReport(),
      ]);
      commit({ reports, errors: { ...errors, experience } });
    } catch (error) {
      toast("err", describeError(error));
    } finally {
      busy("reports", false);
    }
  },

  // -- voice ---------------------------------------------------------------

  async loadVoice() {
    try {
      const [status, devices] = await Promise.all([
        api.voiceStatus().catch(() => null),
        api.voiceDevices().catch(() => null),
      ]);
      commit({
        voice: status,
        voiceDevices: {
          ...(devices || {}),
          stt: status?.stt ?? null,
          tts: status?.tts ?? null,
          languages: status?.languages ?? [],
        },
      });
      const voices: any[] = status?.tts?.voices ?? [];
      if (voices.length > 0 && state.voiceName && !voices.some((item) => item.id === state.voiceName)) {
        const fallback = defaultVoiceFor(state.lang);
        commit({ voiceName: fallback });
        voiceChat.setConfig({ voice: fallback });
      }
    } catch {
      /* voice is optional */
    }
  },

  setSpeakReplies(value: boolean) {
    commit({ speakReplies: value });
    try {
      localStorage.setItem("arc.autoReadReplies", value ? "1" : "0");
    } catch {
      /* ignore */
    }
    voiceChat.refreshNarration();
  },

  setVoiceNarration(value: boolean) {
    commit({ voiceNarration: value });
    try {
      localStorage.setItem("arc.voiceNarration", value ? "1" : "0");
    } catch {
      /* ignore */
    }
    voiceChat.refreshNarration();
  },

  setShowReasoning(value: boolean) {
    commit({ showReasoning: value });
    try {
      localStorage.setItem("arc.showModelReasoning", value ? "1" : "0");
    } catch {
      /* ignore */
    }
  },

  async renameSession(sessionId: string, title: string) {
    try {
      await api.renameSession(sessionId, title);
      commit((current) => ({
        sessions: current.sessions.map((item) => (item.id === sessionId ? { ...item, title } : item)),
      }));
    } catch (error) {
      toast("err", describeError(error));
    }
  },

  async removeSession(sessionId: string) {
    try {
      await api.deleteSession(sessionId);
      const remaining = state.sessions.filter((item) => item.id !== sessionId);
      commit({ sessions: remaining });
      if (state.activeSessionId === sessionId) {
        const next = remaining[0];
        if (next) await actions.selectSession(next.id);
        else {
          commit({ messages: [], activeSessionId: null });
          await actions.newSession();
        }
      }
      toast("ok", state.lang === "fa" ? "گفتگو حذف شد" : "conversation deleted");
    } catch (error) {
      toast("err", describeError(error));
    }
  },

  /** Transcribe a recorded WAV, show it, and send it as a turn. */
  async transcribeAndSend(blob: Blob) {
    commit({ transcribing: true });
    try {
      const result = await api.transcribe(blob, state.lang === "fa" ? "fa" : "en");
      const text = String(result?.text || "").trim();
      commit({ lastTranscript: text, transcribing: false });
      if (!text) {
        toast("info", "چیزی نشنیدم / I did not catch that");
        return;
      }
      await actions.send(text);
    } catch (error) {
      commit({ transcribing: false });
      toast("err", describeError(error));
    }
  },

  /** Speak a reply through the neural voice (sentence queue, barge-in aware). */
  async speak(text: string) {
    if (!text.trim()) return;
    voiceChat.speak(text.slice(0, 8_000));
  },

  /** Open the voice channel. `handsFree` keeps the mic open for a full conversation. */
  async startVoice(options: { handsFree?: boolean } = {}) {
    const lang = state.lang === "fa" ? "fa" : "en";
    const voice = state.voiceName && state.voiceName.startsWith(lang === "en" ? "en-" : "fa-") ? state.voiceName : defaultVoiceFor(lang);
    voiceChat.setConfig({ lang, voice, rate: state.voiceRate });
    await voiceChat.start({ handsFree: options.handsFree ?? false, lang, voice });
    const snapshot = voiceChat.getState();
    if (snapshot.error) {
      toast("err", snapshot.error);
      return;
    }
    if (snapshot.handsFree) toast("info", state.lang === "fa" ? "گفتگوی صوتی شروع شد — حرف بزنید" : "voice chat is on — just talk");
  },

  stopVoice() {
    voiceChat.stop();
  },

  finishVoice() {
    voiceChat.finish();
  },

  stopSpeaking() {
    voiceChat.stopSpeaking({ mute: true });
    if (state.readingMessageId) commit({ readingMessageId: null });
  },

  /** Read one chat message aloud on demand; clicking again stops it. */
  readAloud(messageId: string, text: string) {
    if (!text.trim()) return;
    const current = voiceChat.getState();
    if (current.speaking && state.readingMessageId === messageId) {
      voiceChat.stopSpeaking({ mute: true });
      commit({ readingMessageId: null });
      return;
    }
    if (current.speaking) voiceChat.stopSpeaking({ mute: true });
    const lang = state.lang === "fa" ? "fa" : "en";
    const voice = state.voiceName && state.voiceName.startsWith(lang === "en" ? "en-" : "fa-") ? state.voiceName : defaultVoiceFor(lang);
    voiceChat.setConfig({ lang, voice, rate: state.voiceRate });
    commit({ readingMessageId: messageId });
    voiceChat.speak(text);
  },

  setVoiceName(name: string) {
    commit({ voiceName: name });
    voiceChat.setConfig({ voice: name });
    try {
      localStorage.setItem("arc.voiceName", name);
    } catch {
      /* ignore */
    }
    const lang = name.startsWith("en-") ? "en" : "fa";
    void api
      .voicePrepare(name, lang)
      .then(() => actions.loadVoice())
      .catch(() => undefined);
  },

  setVoiceRate(rate: number) {
    const value = Math.max(75, Math.min(150, Math.round(rate / 5) * 5));
    commit({ voiceRate: value });
    voiceChat.setConfig({ rate: value });
    try {
      localStorage.setItem("arc.voiceRate", String(value));
    } catch {
      /* ignore */
    }
  },

  /** One-shot TTS test from the voice panel. */
  async voiceSpeak(text: string) {
    if (!text.trim()) return;
    const lang = state.lang === "fa" ? "fa" : "en";
    const voice = state.voiceName && state.voiceName.startsWith(lang === "en" ? "en-" : "fa-") ? state.voiceName : defaultVoiceFor(lang);
    voiceChat.setConfig({ lang, voice, rate: state.voiceRate });
    voiceChat.speak(text);
  },

  // -- settings ------------------------------------------------------------

  async loadSettings() {
    try {
      commit({ appSettings: await api.settings() });
    } catch {
      /* settings are cosmetic until changed */
    }
  },

  async patchSettings(patch: Record<string, unknown>) {
    busy("settings", true);
    try {
      const result = await api.patchSettings(patch);
      commit({ appSettings: result.settings });
      toast("ok", state.lang === "fa" ? "تنظیمات به‌روزرسانی شد" : `updated ${result.changed.length} setting(s)`);
      void actions.loadHealth();
    } catch (error) {
      toast("err", describeError(error));
    } finally {
      busy("settings", false);
    }
  },

  async setWorkspace(path: string): Promise<boolean> {
    busy("settings", true);
    try {
      const result = await api.patchSettings({ workspace_dir: path });
      commit({ appSettings: result.settings });
      toast(
        "ok",
        state.lang === "fa"
          ? `پوشه کاری تنظیم شد: ${result.settings?.workspace_dir || path || "پیش‌فرض"}`
          : `working folder set: ${result.settings?.workspace_dir || path || "default"}`,
      );
      void actions.loadHealth();
      return true;
    } catch (error) {
      toast("err", describeError(error));
      return false;
    } finally {
      busy("settings", false);
    }
  },
};

// The voice channel hands finished utterances back as ordinary chat turns.
voiceChat.setHandlers({
  isBusy: () => state.isThinking || Boolean(state.streaming),
  onUtterance: (text) => {
    if (!text.trim()) return;
    pushActivity({ kind: "info", title: "heard", detail: text.slice(0, 160) });
    void actions.send(text);
  },
  // Narrate progress whenever the voice channel is open or spoken replies are on.
  shouldNarrate: () => state.voiceNarration && (voiceChat.getState().active || state.speakReplies),
});

// ---------------------------------------------------------------------------
// stream handling
// ---------------------------------------------------------------------------

/**
 * Fold a stored assistant message into the transcript without a blink.
 *
 * A streamed answer lives only in `streaming` until it is stored; a non-streamed one
 * already exists as a `live-` placeholder. Either way we update in place when we can,
 * and append only as a last resort — so the reply never disappears for a frame.
 */
function finalizeStored(current: AppState, payload: Record<string, any>): Partial<AppState> {
  const text = String(payload.text || "");
  const messageId = String(payload.message_id || "");
  const trace = payload.trace as Trace | undefined;
  const messages = [...current.messages];

  let target = -1;
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const message = messages[index];
    if (message.role !== "assistant") continue;
    if (message.id.startsWith("live-") || message.id.startsWith("local-")) {
      target = index;
      break;
    }
  }

  if (target >= 0) {
    const existing = messages[target];
    messages[target] = {
      ...existing,
      id: messageId || existing.id,
      content: text || existing.content,
      model: (payload.model as string) ?? existing.model,
      tokens_in: Number(payload.tokens_in ?? existing.tokens_in),
      tokens_out: Number(payload.tokens_out ?? existing.tokens_out),
      mission_id: (payload.mission_id as string) ?? existing.mission_id,
      meta: trace ? { ...(existing.meta || {}), trace } : existing.meta,
    };
  } else if (text) {
    messages.push({
      id: messageId || `stored-${Date.now()}`,
      session_id: String(payload.session_id || current.activeSessionId || ""),
      role: "assistant",
      content: text,
      reasoning: "",
      mission_id: (payload.mission_id as string) ?? null,
      model: (payload.model as string) ?? null,
      tokens_in: Number(payload.tokens_in || 0),
      tokens_out: Number(payload.tokens_out || 0),
      created_at: Number(payload.created_at || Date.now() / 1000),
      meta: trace ? { trace } : {},
    });
  }

  return { messages, streaming: "", pendingFinal: null };
}

let lastSpokenReply = { text: "", at: 0 };

/** Speak a finished reply once, even when several events carry the same text. */
function speakReply(text: string) {
  const clean = text.trim();
  if (!clean || !state.speakReplies) return;
  const now = Date.now();
  if (clean === lastSpokenReply.text && now - lastSpokenReply.at < 8000) return;
  lastSpokenReply = { text: clean, at: now };
  void actions.speak(clean);
}

export function applyEvent(event: StreamEvent) {
  const { kind, data } = event;

  // The WebSocket replays recent history so a reconnect can catch up. On a fresh
  // page that history is already loaded from the database, so replaying chat events
  // would duplicate messages and make the transcript jump. Anything older than this
  // page load is therefore ignored for transcript-shaping events.
  if (event.ts > 0 && event.ts < PAGE_EPOCH - 2) {
    if (
      [
        "assistant.message",
        "assistant.stored",
        "turn.started",
        "turn.finished",
        "token",
        "phase.changed",
        "reasoning",
        "tool.started",
        "tool.finished",
        "tool.delta",
        "task.updated",
        "approval.requested",
        "question.requested",
      ].includes(kind)
    ) {
      return;
    }
  }

  // A live turn belongs to exactly one conversation. Tokens from a mission running
  // in another session (a schedule, or a second tab) must never be typed into the
  // chat on screen.
  if (
    event.session_id &&
    ["token", "reasoning", "phase.changed", "agent.status", "assistant.message", "assistant.stored", "turn.started", "turn.finished", "tool.delta", "task.updated"].includes(kind)
  ) {
    if (state.activeSessionId && event.session_id !== state.activeSessionId) {
      if (kind === "turn.finished") void actions.loadSessions();
      return;
    }
    if (!state.activeSessionId) commit({ activeSessionId: event.session_id });
  }

  switch (kind) {
    case "token": {
      commit((current) => ({ streaming: current.streaming + (data.text || "") }));
      // Voice chat: speak the answer sentence by sentence while it streams.
      if (voiceChat.getState().active && (!event.session_id || event.session_id === state.activeSessionId)) {
        voiceChat.feed(state.streaming);
      } else {
        // Spoken replies (voice channel closed): the answer starts streaming, stop narrating.
        voiceChat.answerArrived();
      }
      break;
    }
    case "stream.reset": {
      if (voiceChat.getState().active && (!event.session_id || event.session_id === state.activeSessionId)) {
        voiceChat.endSegment();
      }
      commit({ streaming: "" });
      break;
    }
    case "phase.changed": {
      if (data.done) break;
      const phase = String(data.phase || "");
      commit((current) => ({
        phase,
        phaseTrace: current.phaseTrace.includes(phase) ? current.phaseTrace : [...current.phaseTrace, phase],
        liveTrace: {
          ...current.liveTrace,
          phases: (current.liveTrace.phases ?? []).includes(phase)
            ? current.liveTrace.phases
            : [...(current.liveTrace.phases ?? []), phase],
        },
      }));
      pushActivity({ kind: "phase", title: phase, detail: data.snapshot ? String(data.snapshot).slice(0, 120) : "" });
      break;
    }
    case "agent.status": {
      commit({ liveStatus: { ...(data as unknown as LiveStatus), at: Date.now() } });
      break;
    }
    case "reasoning": {
      const text = String(data.text || "");
      if (!text) break;
      const phase = String(data.phase || "answer");
      const step = typeof data.step === "number" ? data.step : undefined;
      commit((current) => {
        const existing = current.liveTrace.reasoning ?? [];
        const last = existing[existing.length - 1];
        // Stream chunks of one model call merge into one thought; a new step (or a
        // new phase) starts a fresh entry so each step keeps its own thinking.
        const merge =
          last &&
          last.phase === phase &&
          (step === undefined ? last.step === undefined : last.step === step);
        const reasoning = merge
          ? [...existing.slice(0, -1), { ...last, text: last.text + text }]
          : [...existing, { phase, text, step }];
        return { liveTrace: { ...current.liveTrace, reasoning } };
      });
      break;
    }
    case "turn.started": {
      commit({ activeMissionId: null });
      voiceChat.beginTurn();
      break;
    }
    case "mission.created": {
      const missionId = String(event.mission_id || data.id || "");
      if (missionId) commit({ activeMissionId: missionId });
      scheduleMissionRefresh();
      break;
    }
    case "mission.updated": {
      scheduleMissionRefresh();
      break;
    }
    case "mission.finished": {
      if (event.mission_id && event.mission_id === state.activeMissionId) {
        commit({ activeMissionId: null });
      }
      scheduleMissionRefresh();
      pushActivity({
        kind: "mission",
        title: `mission ${String(data.status || "finished")}`,
        detail: data.verdict?.reason ? String(data.verdict.reason).slice(0, 140) : "",
        ok: data.status === "completed",
      });
      break;
    }
    case "plan.ready": {
      commit((current) => ({
        plan: data.plan || null,
        liveTrace: { ...current.liveTrace, plan: data.plan || undefined },
      }));
      void actions.loadMissions();
      break;
    }
    case "task.updated": {
      const step = {
        id: data.task_id ? String(data.task_id) : undefined,
        title: String(data.title || ""),
        description: (data.description as string) ?? undefined,
        tool: (data.tool as string) ?? null,
        args: (data.args as Record<string, any>) ?? undefined,
        status: String(data.status || ""),
        result: (data.result as string) ?? null,
        error: (data.error as string) ?? null,
        duration_ms: Number(data.duration_ms || 0),
      };
      commit((current) => {
        const steps = [...(current.liveTrace.steps ?? [])];
        const index = step.id
          ? steps.findIndex((item) => item.id === step.id)
          : steps.findIndex((item) => item.title === step.title);
        if (index >= 0) {
          steps[index] = {
            ...steps[index],
            ...step,
            artifacts: steps[index].artifacts,
            ...(step.status !== "running" || Object.keys(step.args || {}).length > 0 ? { stream: undefined } : {}),
          };
        } else steps.push(step);
        return { liveTrace: { ...current.liveTrace, steps } };
      });
      pushActivity({
        kind: "tool",
        title: String(data.title || ""),
        detail: `${data.status}${data.tool ? ` · ${data.tool}` : ""}${data.error ? ` · ${data.error}` : ""}`,
        ok: data.status === "done",
      });
      break;
    }
    case "tool.delta": {
      const delta = String(data.delta || "");
      if (!delta) break;
      const taskId = data.task_id ? String(data.task_id) : "";
      const tool = String(data.tool || "");
      commit((current) => {
        const steps = [...(current.liveTrace.steps ?? [])];
        const index = taskId ? steps.findIndex((item) => item.id === taskId) : -1;
        if (index < 0) {
          steps.push({
            id: taskId || undefined,
            title: tool || "…",
            tool,
            args: {},
            status: "running",
            stream: delta.slice(-200000),
          });
        } else {
          const merged = (steps[index].stream || "") + delta;
          steps[index] = { ...steps[index], status: "running", stream: merged.slice(-200000) };
        }
        return { liveTrace: { ...current.liveTrace, steps } };
      });
      break;
    }
    case "tool.started": {
      pushActivity({ kind: "tool", title: String(data.tool || "tool"), detail: JSON.stringify(data.args || {}).slice(0, 120) });
      if (!event.session_id || event.session_id === state.activeSessionId) {
        voiceChat.toolStarted(String(data.tool || ""), (data.args as Record<string, unknown>) || {});
      }
      break;
    }
    case "tool.finished": {
      const artifacts = Array.isArray(data.artifacts) ? data.artifacts : [];
      if (artifacts.length) {
        commit((current) => {
          const steps = [...(current.liveTrace.steps ?? [])];
          // Attach to the newest running step (usually the one that produced it).
          for (let index = steps.length - 1; index >= 0; index -= 1) {
            if (steps[index].status === "running") {
              steps[index] = {
                ...steps[index],
                artifacts: [...(steps[index].artifacts ?? []), ...artifacts],
              };
              break;
            }
          }
          const seen = new Set(
            (current.liveTrace.artifacts ?? []).map((item: any) => item.path || item.label),
          );
          const fresh = artifacts.filter((item: any) => !seen.has(item.path || item.label));
          return {
            liveTrace: {
              ...current.liveTrace,
              steps,
              artifacts: [...(current.liveTrace.artifacts ?? []), ...fresh],
            },
          };
        });
      }
      pushActivity({
        kind: "tool",
        title: String(data.tool || "tool"),
        detail: data.ok ? String(data.preview || "ok").slice(0, 140) : String(data.error || "failed"),
        ok: Boolean(data.ok),
      });
      if (!event.session_id || event.session_id === state.activeSessionId) {
        voiceChat.toolFinished(String(data.tool || ""), Boolean(data.ok));
      }
      break;
    }
    case "approval.requested": {
      const approval = data as unknown as Approval;
      commit((current) => ({
        approvals: current.approvals.some((item) => item.id === approval.id)
          ? current.approvals
          : [...current.approvals, approval],
      }));
      toast("info", state.lang === "fa" ? `نیاز به تأیید: ${approval.tool}` : `approval needed: ${approval.tool}`);
      pushActivity({ kind: "approval", title: approval.tool, detail: approval.summary, risk: approval.risk });
      if (!event.session_id || event.session_id === state.activeSessionId) voiceChat.notifyNeedsInput("approval");
      break;
    }
    case "approval.decided": {
      commit((current) => ({ approvals: current.approvals.filter((item) => item.id !== data.id) }));
      break;
    }
    case "question.requested": {
      const question = data as unknown as QuestionRequest;
      if (!question?.id || !Array.isArray(question.questions)) break;
      commit((current) => ({
        questions: current.questions.some((item) => item.id === question.id)
          ? current.questions
          : [...current.questions, question],
      }));
      toast("info", state.lang === "fa" ? "A.R.C سؤالی دارد" : "A.R.C has a question");
      pushActivity({ kind: "approval", title: question.questions[0]?.header || "question", detail: question.questions[0]?.question || "" });
      if (!event.session_id || event.session_id === state.activeSessionId) voiceChat.notifyNeedsInput("question");
      break;
    }
    case "question.answered": {
      commit((current) => ({ questions: current.questions.filter((item) => item.id !== data.id) }));
      break;
    }
    case "session.renamed": {
      const sessionId = String(data.session_id || "");
      const title = String(data.title || "");
      if (!sessionId || !title) break;
      commit((current) => ({
        sessions: current.sessions.map((session) => (session.id === sessionId ? { ...session, title } : session)),
      }));
      break;
    }
    case "assistant.message": {
      const text = String(data.text || "");
      if (!text) break;
      const message: Message = {
        id: `live-${Date.now()}`,
        session_id: event.session_id || state.activeSessionId || "",
        role: "assistant",
        content: text,
        reasoning: "",
        mission_id: event.mission_id,
        tokens_in: 0,
        tokens_out: 0,
        created_at: Date.now() / 1000,
        meta: { trace: state.liveTrace },
      };
      commit((current) => ({ messages: [...current.messages, message], streaming: "", isThinking: false, liveStatus: null }));
      // A replayed or repeated event must not append the same reply twice.
      const already = state.messages.some(
        (existing) => existing.role === "assistant" && existing.content.trim() === text.trim(),
      );
      if (already) {
        commit((current) => ({ messages: current.messages.filter((item) => item.id !== message.id) }));
        break;
      }
      if (voiceChat.getState().active && (!event.session_id || event.session_id === state.activeSessionId)) {
        voiceChat.finishSegment(text);
      } else {
        voiceChat.answerArrived();
        speakReply(text);
      }
      break;
    }
    case "turn.finished": {
      const hadPending = Boolean(state.pendingFinal);
      commit((current) => ({
        isThinking: false,
        activeMissionId: null,
        phase: null,
        liveTrace: {},
        liveStatus: null,
        // If the answer is still typing out, keep it on screen; commitFinal swaps in
        // the stored row the moment the reveal catches up.
        streaming: current.pendingFinal ? current.streaming : "",
      }));
      if (!hadPending) void actions.refreshSession();
      void actions.loadSessions();
      voiceChat.notifyTurnFinished();
      break;
    }
    case "assistant.stored": {
      // The server's row is authoritative (it includes verification and usage), and
      // now carries the reply text too.
      const replyText = String(data.text || "");
      const sameSession = !event.session_id || event.session_id === state.activeSessionId;
      if (voiceChat.getState().active && sameSession) {
        voiceChat.finishSegment(replyText);
      } else if (sameSession) {
        voiceChat.answerArrived();
        speakReply(replyText);
      }
      const payload = { ...(data as Record<string, any>), session_id: event.session_id, mission_id: event.mission_id };
      if (state.streaming) {
        // An answer is mid-reveal: hold the final row and let the typewriter finish.
        commit({ pendingFinal: payload });
        break;
      }
      commit((current) => finalizeStored(current, payload));
      break;
    }
    case "voice.state": {
      commit({ voiceState: String(data.state || "idle") });
      break;
    }
    case "cursor.state": {
      commit((current) => ({
        cursor: data,
        appSettings: current.appSettings
          ? {
              ...current.appSettings,
              cursor: { ...(current.appSettings.cursor || {}), enabled: Boolean(data.enabled) },
            }
          : current.appSettings,
      }));
      break;
    }
    case "notification": {
      const notification = data.notification ?? data;
      if (!notification?.id) break;
      commit((current) => ({
        notifications: [
          notification,
          ...current.notifications.filter((item) => item.id !== notification.id),
        ].slice(0, 100),
        unread: current.unread + 1,
      }));
      toast("info", `${notification.title}${notification.urgency === "high" ? " ⚠" : ""}`);
      break;
    }
    case "schedule.updated": {
      void actions.loadSchedules();
      if (data.action === "fired") void actions.loadNotifications();
      break;
    }
    case "schedule.fired": {
      pushActivity({ kind: "mission", title: `schedule: ${String(data.name || "")}`, detail: String(data.prompt || "").slice(0, 120) });
      break;
    }
    case "transcript": {
      pushActivity({ kind: "info", title: "heard", detail: String(data.text || "").slice(0, 160) });
      break;
    }
    case "error": {
      toast("err", String(data.message || "kernel error"));
      pushActivity({ kind: "error", title: "kernel error", detail: String(data.message || "") });
      break;
    }
    case "model.fallback": {
      pushActivity({ kind: "info", title: "model fallback", detail: `${data.from} → ${data.to}` });
      break;
    }
    case "model.error": {
      pushActivity({ kind: "error", title: "model error", detail: String(data.errors || "") });
      break;
    }
    case "kernel.started": {
      void actions.loadHealth();
      break;
    }
    default:
      break;
  }
}

export function setConnection(connection: AppState["connection"]) {
  commit({ connection });
}