import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Markdown } from "../components/Markdown";
import { ArtifactPreview } from "../components/ArtifactPreview";
import { DiffView } from "../components/DiffView";
import { Palette, Shortcuts, type Command } from "../components/Palette";
import { QuestionCard } from "../components/QuestionCard";
import { TraceView } from "../components/Trace";
import { Thinking } from "../components/Thinking";
import { WorkspacePicker } from "../components/WorkspacePicker";
import { VoiceRoom } from "./Voice";
import { Icon } from "../components/ui";
import { useVoiceChat, voiceChat } from "../lib/voice";
import { api } from "../lib/api";
import { actions, useStore } from "../lib/store";
import { makeT, type T } from "../lib/i18n";
import { chord } from "../lib/keys";
import type { Trace } from "../lib/types";

const SUGGESTIONS: { icon: string; titleKey: string; promptKey: string }[] = [
  { icon: "monitor", titleKey: "sug.screen.title", promptKey: "sug.screen.prompt" },
  { icon: "folder", titleKey: "sug.downloads.title", promptKey: "sug.downloads.prompt" },
  { icon: "file", titleKey: "sug.file.title", promptKey: "sug.file.prompt" },
  { icon: "chat", titleKey: "sug.recap.title", promptKey: "sug.recap.prompt" },
];

function greeting(lang: "en" | "fa"): string {
  const hour = new Date().getHours();
  if (lang === "fa") {
    if (hour < 12) return "صبح‌بخیر";
    if (hour < 18) return "بعدازظهر بخیر";
    return "شب‌بخیر";
  }
  if (hour < 12) return "Good morning";
  if (hour < 18) return "Good afternoon";
  return "Good evening";
}

/** A typewriter line under the greeting that cycles through what the agent can do. */
function RotatingLine({ lang }: { lang: "en" | "fa" }) {
  const t = makeT(lang);
  const lines = [0, 1, 2, 3, 4].map((index) => t(`home.rotate.${index}`));
  const [index, setIndex] = useState(0);
  const [shown, setShown] = useState("");

  useEffect(() => {
    let cancelled = false;
    let hold = 0;
    const text = lines[index] ?? "";
    setShown("");
    let cursor = 0;
    const timer = window.setInterval(() => {
      if (cancelled) return;
      cursor += 1;
      setShown(text.slice(0, cursor));
      if (cursor >= text.length) {
        window.clearInterval(timer);
        hold = window.setTimeout(() => setIndex((current) => (current + 1) % lines.length), 2400);
      }
    }, 28);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
      window.clearTimeout(hold);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [index, lang]);

  return (
    <span className="welcome-rotator" aria-live="off">
      <span className="welcome-rotator-text">{shown}</span>
      <i className="welcome-rotator-caret" aria-hidden="true" />
    </span>
  );
}

function shortModel(id: string | undefined): string {
  if (!id) return "—";
  return id.split("/").filter(Boolean).pop() ?? id;
}

function phaseLabel(phase: string, t: T): string {
  const key = `phase.${phase}`;
  const label = t(key);
  return label === key ? phase : label;
}

/**
 * Reveal the model's answer at a steady, human pace.
 * Smooths however fast tokens actually arrive into a character reveal that never
 * trails far behind: the deeper the backlog, the faster it catches up.
 */
function StreamingAnswer({
  text,
  ready,
  onReady,
  lang,
}: {
  text: string;
  ready: boolean;
  onReady: () => void;
  lang: "en" | "fa";
}) {
  // Show every token the moment it arrives. A smoothed typewriter trails behind a
  // fast stream and makes a complete answer look like it landed in one piece, so
  // the live text is rendered as-is and the stored row simply replaces it.
  useEffect(() => {
    if (ready) onReady();
  }, [ready, onReady]);

  return <Markdown text={text} lang={lang} />;
}

/** Overlays live on <body>: inside the shell they would be clamped by its stacking context. */
function Portal({ children }: { children: React.ReactNode }) {
  return createPortal(children, document.body);
}

export function Home({
  onOpenNav,
  onOpenSettings,
  onOpenBoard,
  consoleOpen,
  onToggleConsole,
}: {
  onOpenNav: () => void;
  onOpenSettings: () => void;
  onOpenBoard: () => void;
  consoleOpen: boolean;
  onToggleConsole: () => void;
}) {
  const state = useStore();
  const t = makeT(state.lang);
  const [draft, setDraft] = useState("");
  const [requesting, setRequesting] = useState(false);
  const [micError, setMicError] = useState<string | null>(null);
  const voice = useVoiceChat();
  const recording = voice.active;
  const level = voice.level;
  const handsFree = voice.active && voice.handsFree;
  const listening = voice.active && (voice.phase === "listening" || voice.phase === "hearing" || voice.phase === "connecting");
  const voicePartial = voice.partial;
  const [copied, setCopied] = useState<string | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const [pinned, setPinned] = useState(true);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [preview, setPreview] = useState<any | null>(null);
  const [workspaceOpen, setWorkspaceOpen] = useState(false);
  const [voiceRoomOpen, setVoiceRoomOpen] = useState(false);
  const [dragging, setDragging] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const logRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  const busy = state.isThinking || state.transcribing;
  const stream = state.streaming;
  const isEmpty = state.messages.length === 0 && !stream && !busy;

  const lastTrace = useMemo(() => {
    for (let index = state.messages.length - 1; index >= 0; index -= 1) {
      const message = state.messages[index];
      const trace = message.meta?.trace as Trace | undefined;
      if (message.role === "assistant" && trace) return trace;
    }
    return undefined;
  }, [state.messages]);

  const lastAssistantId = useMemo(() => {
    for (let index = state.messages.length - 1; index >= 0; index -= 1) {
      if (state.messages[index].role === "assistant") return state.messages[index].id;
    }
    return undefined;
  }, [state.messages]);

  const modelFull = useMemo(() => {
    const lead =
      state.routing?.roles?.reasoning?.[0]?.ref ??
      state.routing?.reasoning?.[0] ??
      state.providerList.find((p: any) => p.kind === "nvidia")?.models?.[0]?.id;
    return String(lastTrace?.model ?? lead ?? "");
  }, [lastTrace, state.routing, state.providerList]);

  const cursorOn = Boolean(state.cursor?.enabled ?? state.appSettings?.cursor?.enabled);
  const visionOn = Boolean(state.appSettings?.vision?.allow_cloud_upload);
  const workspace = String(state.appSettings?.workspace_dir || "").trim();
  const toolCount = Number(state.health?.tools || 0);

  const activeSession = state.sessions.find((session) => session.id === state.activeSessionId);
  const headerTitle = activeSession
    ? activeSession.title || t("home.untitled")
    : t("home.newConversation");

  useEffect(() => {
    void actions.loadVoice();
    inputRef.current?.focus();
    return () => {
      if (voiceChat.getState().active) voiceChat.stop();
    };
  }, []);

  useEffect(() => {
    const node = logRef.current;
    if (node && pinned) node.scrollTop = node.scrollHeight;
  }, [state.messages.length, stream, busy, pinned]);

  // Grow the composer with its content, up to the CSS max-height.
  useEffect(() => {
    const node = inputRef.current;
    if (!node) return;
    node.style.height = "auto";
    node.style.height = `${Math.min(node.scrollHeight, 200)}px`;
  }, [draft]);

  useEffect(() => {
    if (!busy && !stream) {
      setElapsed(0);
      return;
    }
    const started = Date.now();
    const timer = window.setInterval(
      () => setElapsed(Math.max(1, Math.round((Date.now() - started) / 1000))),
      500,
    );
    return () => window.clearInterval(timer);
  }, [busy, stream]);

  const commands = useMemo<Command[]>(() => {
    const base: Command[] = [
      {
        id: "new",
        label: t("cmd.new"),
        keys: chord("N"),
        group: t("cmd.group.session"),
        run: () => void actions.newSession(),
      },
      {
        id: "reasoning",
        label: state.showReasoning ? t("cmd.reasoningOff") : t("cmd.reasoningOn"),
        keys: chord("R"),
        group: t("cmd.group.view"),
        run: () => actions.setShowReasoning(!state.showReasoning),
      },
      {
        id: "speak",
        label: state.speakReplies ? t("cmd.speakOff") : t("cmd.speakOn"),
        group: t("cmd.group.view"),
        run: () => actions.setSpeakReplies(!state.speakReplies),
      },
      {
        id: "vision",
        label: t("cmd.vision"),
        hint: state.appSettings?.vision?.allow_cloud_upload ? t("models.on") : t("models.effortNone"),
        group: t("cmd.group.view"),
        run: () =>
          void actions.patchSettings({
            vision_allow_cloud_upload: !state.appSettings?.vision?.allow_cloud_upload,
          }),
      },
      {
        id: "board",
        label: t("cmd.board"),
        hint: state.unread > 0 ? `${state.unread}` : undefined,
        group: t("cmd.group.session"),
        run: onOpenBoard,
      },
      {
        id: "settings",
        label: t("home.settings"),
        group: t("cmd.group.view"),
        run: onOpenSettings,
      },
      {
        id: "shortcuts",
        label: t("cmd.shortcuts"),
        keys: "?",
        group: t("cmd.group.view"),
        run: () => setShortcutsOpen(true),
      },
    ];
    if (busy || stream) {
      base.unshift({
        id: "stop",
        label: t("cmd.stop"),
        keys: "Esc",
        group: t("cmd.group.action"),
        run: () => void actions.stopTurn(),
      });
    }
    if (lastTrace) {
      base.unshift({
        id: "copy",
        label: t("cmd.copyLast"),
        group: t("cmd.group.action"),
        run: () => {
          const last = [...state.messages].reverse().find((m) => m.role === "assistant");
          if (last) void navigator.clipboard?.writeText(last.content);
        },
      });
    }
    const sessions = state.sessions
      .filter((session) => session.message_count > 0)
      .slice(0, 8)
      .map<Command>((session) => ({
        id: `session-${session.id}`,
        label: session.title || t("home.untitled"),
        hint: `${session.message_count}`,
        group: t("cmd.group.chats"),
        run: () => void actions.selectSession(session.id),
      }));
    return [...base, ...sessions];
  }, [state.showReasoning, state.speakReplies, state.appSettings, state.sessions, state.messages, lastTrace, busy, stream, t, onOpenBoard, onOpenSettings]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const meta = event.ctrlKey || event.metaKey;
      if (meta && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setPaletteOpen((open) => !open);
        return;
      }
      if (meta && event.key.toLowerCase() === "n") {
        event.preventDefault();
        void actions.newSession();
        return;
      }
      if (meta && event.key.toLowerCase() === "r") {
        event.preventDefault();
        actions.setShowReasoning(!state.showReasoning);
        return;
      }
      if (event.key === "Escape") {
        setPaletteOpen(false);
        setShortcutsOpen(false);
      }
      const tag = (event.target as HTMLElement | null)?.tagName;
      if (event.key === "?" && tag !== "TEXTAREA" && tag !== "INPUT") {
        setShortcutsOpen(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [state.showReasoning]);

  const onScroll = () => {
    const node = logRef.current;
    if (!node) return;
    setPinned(node.scrollHeight - node.scrollTop - node.clientHeight < 90);
  };

  const send = (text?: string) => {
    const value = (text ?? draft).trim();
    if (!value || busy) return;
    setDraft("");
    void actions.send(value);
  };

  const toggleMic = async () => {
    if (voice.active) {
      actions.stopVoice();
      return;
    }
    setMicError(null);
    setRequesting(true);
    try {
      await actions.startVoice({ handsFree: false });
      const snapshot = voiceChat.getState();
      if (snapshot.error) setMicError(snapshot.error);
    } finally {
      setRequesting(false);
    }
  };

  const toggleHandsFree = async () => {
    if (voice.active && voice.handsFree) {
      actions.stopVoice();
      return;
    }
    setMicError(null);
    setRequesting(true);
    try {
      await actions.startVoice({ handsFree: true });
      const snapshot = voiceChat.getState();
      if (snapshot.error) setMicError(snapshot.error);
    } finally {
      setRequesting(false);
    }
  };

  const voiceStatus = (() => {
    if (!voice.active) return "";
    if (voice.phase === "connecting") {
      if (voice.downloading) {
        return t("voice.preparingModel").replace("{percent}", String(Math.round(voice.downloading.percent || 0)));
      }
      return t("voice.connecting");
    }
    if (voice.speaking || voice.phase === "speaking") return t("simple.speaking");
    if (voice.phase === "hearing" && voice.partial) return voice.partial;
    if (voice.phase === "listening") return handsFree ? t("voice.listeningHandsFree") : t("simple.listening");
    if (voice.phase === "thinking" && !state.isThinking && !state.streaming) return voice.step || t("simple.thinking");
    return "";
  })();

  const status = requesting
    ? t("simple.requesting")
    : state.transcribing
      ? t("simple.transcribing")
      : voiceStatus ||
        (state.isThinking
          ? state.phase
            ? phaseLabel(state.phase, t)
            : t("home.thinking")
          : state.voiceState === "speaking"
            ? t("simple.speaking")
            : "");

  const busyNow = busy || Boolean(stream) || voice.active;

  return (
    <>
      <header className="shell-bar">
        <div className="shell-id">
          <button className="icon-btn nav-trigger" onClick={onOpenNav} aria-label={t("home.history")}>
            <Icon name="menu" size={17} />
          </button>
          <span className={`shell-dot ${state.connection}`} title={t(`conn.${state.connection}`)} />
          <span className="shell-title">{headerTitle}</span>
          <button
            className="shell-workspace"
            onClick={() => setWorkspaceOpen(true)}
            title={workspace || "D:\\arc"}
            aria-label={t("ws.title")}
          >
            <Icon name="folder" size={13} />
            <span className="shell-workspace-path">{workspace || "D:\\arc"}</span>
            <Icon name="chevron" size={11} />
          </button>
          {modelFull && (
            <span className="shell-model-chip" title={modelFull}>
              <span className="model-dot" aria-hidden="true" />
              {shortModel(modelFull)}
            </span>
          )}
          {state.health?.engine === "rust" && (
            <span className="shell-engine" title={t("home.engineRust")}>
              <Icon name="zap" size={11} />
              Rust
            </span>
          )}
        </div>
        <div className="shell-actions">
          <span className={`shell-state ${busyNow ? "busy" : "idle"}`} role="status">
            <i aria-hidden="true" />
            {busyNow ? status || t("home.working") : t("home.ready")}
          </span>
          <button
            className={`icon-btn console-toggle-btn ${consoleOpen ? "on" : ""} ${busy ? "live" : ""}`}
            onClick={onToggleConsole}
            title={consoleOpen ? t("console.close") : t("console.open")}
            aria-label={consoleOpen ? t("console.close") : t("console.open")}
            aria-pressed={consoleOpen}
          >
            <Icon name="activity" size={16} />
            {busy && <i className="live-dot" aria-hidden="true" />}
          </button>
          <button
            className={`icon-btn ${voice.active ? "on" : ""}`}
            onClick={() => setVoiceRoomOpen(true)}
            title={t("voice.title")}
            aria-label={t("voice.title")}
          >
            <Icon name="voice" size={16} />
            {voice.active && <i className="live-dot" aria-hidden="true" />}
          </button>
          <button className="kbd" onClick={() => setPaletteOpen(true)} title={t("cmd.palette")}>
            {chord("K")}
          </button>
          <button className="icon-btn" onClick={onOpenSettings} title={t("home.settings")} aria-label={t("home.settings")}>
            <Icon name="settings" size={16} />
          </button>
        </div>
      </header>

      {busyNow && (
        <div className="shell-progress" aria-hidden="true">
          <i />
        </div>
      )}

      {state.connection !== "open" && (
        <div className={`offline ${state.connection}`}>
          <span className="pulse-dot" />
          {state.connection === "connecting" ? t("offline.connecting") : t("offline.down")}
        </div>
      )}

      <div
        className={`shell-thread ${dragging ? "dragging" : ""}`}
        ref={logRef}
        onScroll={onScroll}
        aria-live="polite"
        onDragOver={(event) => {
          event.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => {
          event.preventDefault();
          setDragging(false);
          if (event.dataTransfer?.files?.length) void actions.attachFiles(event.dataTransfer.files);
        }}
        onPaste={(event) => {
          const files = Array.from(event.clipboardData?.files ?? []);
          if (files.length) {
            event.preventDefault();
            void actions.attachFiles(files);
          }
        }}
      >
        {isEmpty ? (
          <div
            className="welcome"
            onMouseMove={(event) => {
              const node = event.currentTarget;
              const rect = node.getBoundingClientRect();
              node.style.setProperty("--mx", `${event.clientX - rect.left}px`);
              node.style.setProperty("--my", `${event.clientY - rect.top}px`);
            }}
          >
            <div className="welcome-orb" aria-hidden="true">
              <span className="welcome-orb-core">A</span>
              <i className="welcome-ring r1" />
              <i className="welcome-ring r2" />
            </div>
            <div className="welcome-kicker">
              <Icon name="sparkles" size={13} />
              <span>A.R.C · {t("home.agent")}</span>
            </div>
            <h1 className="welcome-title">
              {greeting(state.lang)}
              <span className="welcome-cursor" />
            </h1>
            <p className="welcome-sub">{t("home.ask")}</p>
            <RotatingLine lang={state.lang} />
            <div className="welcome-grid">
              {SUGGESTIONS.map((item) => (
                <button key={item.titleKey} className="sug" onClick={() => send(t(item.promptKey))}>
                  <span className="sug-icon" aria-hidden="true">
                    <Icon name={item.icon} size={18} />
                  </span>
                  <span className="sug-body">
                    <span className="sug-title">{t(item.titleKey)}</span>
                    <span className="sug-prompt">{t(item.promptKey)}</span>
                  </span>
                  <span className="sug-arrow" aria-hidden="true">
                    <Icon name="arrow" size={14} />
                  </span>
                </button>
              ))}
            </div>
            <div className="welcome-chips">
              {state.health?.engine === "rust" && (
                <span className="welcome-chip engine on">
                  <Icon name="zap" size={12} />
                  {t("home.engineRust")}
                </span>
              )}
              {toolCount > 0 && (
                <span className="welcome-chip">
                  <Icon name="tools" size={12} />
                  {t("home.toolsReady").replace("{n}", String(toolCount))}
                </span>
              )}
              <span className={`welcome-chip ${visionOn ? "on" : ""}`}>
                <Icon name="eye" size={12} />
                {visionOn ? t("home.visionOn") : t("home.visionOff")}
              </span>
              <button
                className="welcome-chip clickable"
                title={t("ws.title")}
                onClick={() => setWorkspaceOpen(true)}
              >
                <Icon name="folder" size={12} />
                {workspace || "D:\\arc"}
                <Icon name="chevron" size={11} />
              </button>
            </div>
            <div className="welcome-hint">
              <span>
                <kbd>{chord("K")}</kbd> {t("cmd.palette")}
              </span>
              <span>
                <kbd>?</kbd> {t("cmd.shortcuts")}
              </span>
            </div>
          </div>
        ) : (
          <div className="thread">
            {state.messages.map((message) => {
              if (message.role === "tool") return null;
              const mine = message.role === "user";
              const trace = message.meta?.trace as Trace | undefined;
              return (
                <article key={message.id} className={`msg ${mine ? "msg-you" : "msg-arc"}`}>
                  {!mine && (
                    <div className="msg-avatar" aria-hidden="true">
                      A
                    </div>
                  )}
                  <div className="msg-body">
                    {!mine && (
                      <div className="msg-head">
                        <span className="msg-name">A.R.C</span>
                        {trace?.model && <span className="msg-model">{shortModel(trace.model)}</span>}
                        {trace?.duration_s ? (
                          <span className="msg-meta">{trace.duration_s.toFixed(1)}s</span>
                        ) : null}
                      </div>
                    )}
                    {!mine && trace && (
                      <TraceView
                        trace={trace}
                        defaultOpen={message.id === lastAssistantId}
                        showReasoning={state.showReasoning}
                        lang={state.lang}
                        onArtifact={setPreview}
                      />
                    )}
                    <div className="msg-text">
                      {mine ? message.content : <Markdown text={message.content} lang={state.lang} />}
                    </div>
                    {!mine &&
                      trace &&
                      (trace.artifacts ?? []).some(
                        (item) => item.kind === "image" || item.kind === "screenshot",
                      ) && (
                        <div className="msg-images">
                          {(trace.artifacts ?? [])
                            .filter((item) => item.kind === "image" || item.kind === "screenshot")
                            .map((artifact, index) => (
                              <button
                                key={`${artifact.id ?? artifact.path}-${index}`}
                                className="msg-image"
                                onClick={() => setPreview(artifact)}
                                title={artifact.label || artifact.path}
                              >
                                {artifact.id ? (
                                  <img
                                    src={api.artifactUrl(artifact.id, true)}
                                    alt={artifact.label || "image"}
                                    loading="lazy"
                                  />
                                ) : (
                                  <span className="msg-image-missing">{artifact.label}</span>
                                )}
                                {artifact.label && <span className="msg-image-cap">{artifact.label}</span>}
                              </button>
                            ))}
                        </div>
                      )}
                    {!mine && message.content && (
                      <div className="msg-actions">
                        <button
                          className={`msg-copy msg-read ${voice.speaking && state.readingMessageId === message.id ? "on" : ""}`}
                          onClick={() => actions.readAloud(message.id, message.content)}
                          title={voice.speaking && state.readingMessageId === message.id ? t("home.stopReading") : t("home.readAloud")}
                          aria-label={voice.speaking && state.readingMessageId === message.id ? t("home.stopReading") : t("home.readAloud")}
                          aria-pressed={voice.speaking && state.readingMessageId === message.id}
                        >
                          <Icon name={voice.speaking && state.readingMessageId === message.id ? "stop" : "speaker"} size={12} />
                          {voice.speaking && state.readingMessageId === message.id ? t("home.stopReading") : t("home.readAloud")}
                        </button>
                        <button
                          className="msg-copy"
                          onClick={() => {
                            void navigator.clipboard?.writeText(message.content);
                            setCopied(message.id);
                            window.setTimeout(() => setCopied(null), 1400);
                          }}
                        >
                          <Icon name="copy" size={12} />
                          {copied === message.id ? t("home.copied") : t("home.copy")}
                        </button>
                      </div>
                    )}
                  </div>
                </article>
              );
            })}

            {(busy || stream) && (
              <article className="msg msg-arc msg-live">
                <div className="msg-avatar" aria-hidden="true">
                  A
                </div>
                <div className="msg-body">
                  <div className="msg-head">
                    <span className="msg-name">A.R.C</span>
                    {stream ? (
                      <span className="msg-model live">
                        <i aria-hidden="true" />
                        {t("home.streaming")}
                      </span>
                    ) : null}
                  </div>
                  {state.isThinking ? (
                    <Thinking
                      elapsed={elapsed}
                      lang={state.lang}
                      trace={state.liveTrace}
                      status={state.liveStatus}
                      streaming={Boolean(stream)}
                      showReasoning={state.showReasoning}
                      onArtifact={setPreview}
                    />
                  ) : !stream ? (
                    <div className="msg-working">
                      <span className="pulse-dot" />
                      <span>{status || t("home.thinking")}</span>
                    </div>
                  ) : null}
                  {stream ? (
                    <div className="msg-text streaming">
                      <StreamingAnswer
                        text={stream}
                        ready={Boolean(state.pendingFinal)}
                        onReady={() => void actions.commitFinal()}
                        lang={state.lang}
                      />
                      <span className="caret" aria-hidden="true" />
                    </div>
                  ) : null}
                </div>
              </article>
            )}
          </div>
        )}
      </div>

      <QuestionCard />

      {state.approvals.length > 0 && (
        <div className="shell-consent">
          {state.approvals.map((approval) => (
            <div key={approval.id} className="consent">
              <span className="consent-icon" aria-hidden="true">
                <Icon name="shield" size={18} />
              </span>
              <div className="consent-text">
                <strong>{t("home.needsPermission")}</strong>
                <span>{approval.summary}</span>
                {approval.preview && <DiffView diff={approval.preview} />}
              </div>
              <div className="consent-actions">
                <button
                  className="ghost-btn"
                  onClick={() => void actions.decideApproval(approval.id, false, "declined")}
                >
                  {t("action.deny")}
                </button>
                <button
                  className="solid-btn"
                  onClick={() => void actions.decideApproval(approval.id, true, "approved")}
                >
                  {t("action.approve")}
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      <div className="shell-composer">
        <div className="composer-inner">
          {micError && <div className="shell-error">{micError}</div>}
          {state.attachments.length > 0 && (
            <div className="attach-row">
              {state.attachments.map((attachment: any) => (
                <span key={attachment.id} className="attach-chip" title={attachment.path}>
                  <Icon name={attachment.is_image ? "image" : "file"} size={13} />
                  <span className="attach-name">{attachment.name}</span>
                  <button
                    onClick={() => actions.removeAttachment(attachment.id)}
                    aria-label={t("attach.remove")}
                    title={t("attach.remove")}
                  >
                    <Icon name="close" size={11} />
                  </button>
                </span>
              ))}
            </div>
          )}
          <input
            ref={fileRef}
            type="file"
            multiple
            hidden
            onChange={(event) => {
              if (event.target.files?.length) void actions.attachFiles(event.target.files);
              event.target.value = "";
            }}
          />
          {(voice.active || voice.speaking) && (
            <div className={`voice-live ${voice.active ? voice.phase : "speaking"}`} role="status" aria-live="polite">
              <span className="voice-live-orb" aria-hidden="true">
                <i />
              </span>
              <span className="voice-live-bars" aria-hidden="true">
                {[0, 1, 2, 3, 4, 5, 6].map((index) => {
                  const live = voice.speaking || voice.phase === "speaking" ? Math.max(voice.outLevel, 0.05) : level;
                  return <i key={index} style={{ transform: `scaleY(${0.18 + Math.min(1, live * (1 + index * 0.22))})` }} />;
                })}
              </span>
              <span className="voice-live-phase">
                {t(`voice.phase.${voice.active ? (voice.phase === "thinking" && voice.working ? "working" : voice.phase) : "speaking"}`)}
              </span>
              <span className="voice-live-text" dir="auto">
                {voicePartial || (voice.active && voice.phase === "thinking" ? voice.step : "") || (voice.speaking ? "" : voice.lastHeard) || ""}
              </span>
              <span className="voice-live-actions">
                {(voice.speaking || voice.phase === "speaking") && (
                  <button
                    className="voice-live-stop"
                    onClick={() => actions.stopSpeaking()}
                    title={t("voice.stopSpeaking")}
                    aria-label={t("voice.stopSpeaking")}
                  >
                    <Icon name="stop" size={13} />
                  </button>
                )}
                {voice.active && (
                  <button
                    className="voice-live-stop"
                    onClick={() => actions.stopVoice()}
                    title={t("voice.end")}
                    aria-label={t("voice.end")}
                  >
                    <Icon name="close" size={13} />
                  </button>
                )}
              </span>
            </div>
          )}
          <div className={`input-shell ${recording ? "listening" : ""}`}>
            <textarea
              ref={inputRef}
              rows={1}
              value={draft}
              placeholder={recording ? voicePartial || t("simple.listening") : t("home.placeholder")}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter" && !event.shiftKey) {
                  event.preventDefault();
                  send();
                }
              }}
            />
            {recording && listening && (
              <div className="input-levels" aria-hidden="true">
                {[0, 1, 2, 3, 4].map((index) => (
                  <i key={index} style={{ transform: `scaleY(${0.2 + Math.min(1, level * (1 + index * 0.3))})` }} />
                ))}
              </div>
            )}
            <div className="composer-bar">
              <div className="composer-tools">
                <button
                  className="composer-tool"
                  onClick={() => fileRef.current?.click()}
                  title={t("attach.add")}
                  aria-label={t("attach.add")}
                  disabled={state.busy["upload"]}
                >
                  {state.busy["upload"] ? <span className="spinner" /> : <Icon name="paperclip" size={17} />}
                </button>
                <button
                  className={`composer-tool mic ${recording ? "recording" : ""}`}
                  onClick={() => void toggleMic()}
                  disabled={state.transcribing || requesting}
                  title={recording ? t("voice.stopListening") : t("simple.mic")}
                  aria-label={recording ? t("voice.stopListening") : t("simple.mic")}
                >
                  {requesting ? <span className="spinner" /> : recording ? <span className="mic-square" /> : <Icon name="mic" size={17} />}
                </button>
                <button
                  className={`composer-tool voice-mode ${handsFree ? "on" : ""}`}
                  onClick={() => void toggleHandsFree()}
                  title={handsFree ? t("voice.handsFreeOff") : t("voice.handsFreeOn")}
                  aria-label={handsFree ? t("voice.handsFreeOff") : t("voice.handsFreeOn")}
                  aria-pressed={handsFree}
                  disabled={requesting}
                >
                  {requesting ? <span className="spinner" /> : <Icon name="voice" size={17} />}
                </button>
                <button
                  className={`composer-tool cursor ${cursorOn ? "on" : ""}`}
                  onClick={() => void actions.toggleCursorMode(!cursorOn)}
                  title={t("cursor.toggle")}
                  aria-label={t("cursor.toggle")}
                  aria-pressed={cursorOn}
                  disabled={state.busy["cursor"]}
                >
                  {state.busy["cursor"] ? (
                    <span className="spinner" />
                  ) : (
                    <svg width="17" height="17" viewBox="0 0 24 24" aria-hidden="true">
                      <path d="M5 3l14 8-6 1.6L9.6 20 5 3z" fill="currentColor" />
                    </svg>
                  )}
                </button>
              </div>
              <div className="composer-end">
                <span className="composer-hint">{t("home.hintSend")}</span>
                {modelFull && (
                  <span className="composer-model" title={modelFull}>
                    <span className="model-dot" aria-hidden="true" />
                    {shortModel(modelFull)}
                  </span>
                )}
                {busy || stream ? (
                  <button
                    className="input-stop"
                    onClick={() => void actions.stopTurn()}
                    title={t("home.stop")}
                    aria-label={t("home.stop")}
                  >
                    <span />
                  </button>
                ) : (
                  <button
                    className="input-send"
                    onClick={() => send()}
                    disabled={!draft.trim()}
                    title={t("action.send")}
                    aria-label={t("action.send")}
                  >
                    <Icon name="arrowUp" size={17} />
                  </button>
                )}
              </div>
            </div>
          </div>
          {busyNow && (
            <div className="composer-status" role="status" aria-live="polite">
              <span className="pulse-dot" />
              <span className="composer-status-text">{status || t("home.working")}</span>
              {elapsed > 0 && <span className="composer-status-time">{elapsed}s</span>}
            </div>
          )}
        </div>
      </div>

      {preview && (
        <Portal>
          <ArtifactPreview artifact={preview} onClose={() => setPreview(null)} />
        </Portal>
      )}

      <Portal>
        <WorkspacePicker open={workspaceOpen} onClose={() => setWorkspaceOpen(false)} />
      </Portal>

      <Portal>{voiceRoomOpen && <VoiceRoom onClose={() => setVoiceRoomOpen(false)} />}</Portal>

      <Portal>
        <Palette
          open={paletteOpen}
          onClose={() => setPaletteOpen(false)}
          commands={commands}
          placeholder={t("cmd.placeholder")}
        />
        <Shortcuts
          open={shortcutsOpen}
          onClose={() => setShortcutsOpen(false)}
          rows={[
            [chord("K"), t("cmd.palette")],
            [chord("N"), t("cmd.new")],
            [chord("R"), t("cmd.reasoningToggle")],
            ["Esc", t("cmd.stop")],
            ["?", t("cmd.shortcuts")],
            ["Enter", t("cmd.send")],
            ["Shift+Enter", t("cmd.newline")],
          ]}
        />
      </Portal>
    </>
  );
}
