import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Markdown } from "../components/Markdown";
import { ArtifactPreview } from "../components/ArtifactPreview";
import { DiffView } from "../components/DiffView";
import { Board } from "../components/Board";
import { Palette, Shortcuts, type Command } from "../components/Palette";
import { TraceView } from "../components/Trace";
import { Thinking } from "../components/Thinking";
import { WavRecorder } from "../lib/recorder";
import { actions, useStore } from "../lib/store";
import { makeT } from "../lib/i18n";
import type { Trace } from "../lib/types";

const SUGGESTIONS: Record<"en" | "fa", { title: string; prompt: string }[]> = {
  fa: [
    { title: "صفحه‌ام را ببین", prompt: "الان روی صفحه‌ام چه چیزی باز است؟" },
    { title: "دانلود را مرتب کن", prompt: "فایل‌های پوشه دانلود را دسته‌بندی کن و بگو چه کاری کردی" },
    { title: "یک فایل بساز", prompt: "یک فایل متنی به نام یادداشت.txt روی دسکتاپ بساز و داخلش بنویس: سلام" },
    { title: "خلاصه‌ام کن", prompt: "با توجه به حافظه‌ات، امروز چه کارهایی انجام دادیم؟" },
  ],
  en: [
    { title: "Look at my screen", prompt: "What is open on my screen right now?" },
    { title: "Tidy Downloads", prompt: "Sort the files in my Downloads folder and tell me what you did" },
    { title: "Create a file", prompt: "Create a text file called notes.txt on my Desktop containing: hello" },
    { title: "Catch me up", prompt: "From your memory, what did we work on today?" },
  ],
};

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

/**
 * Reveal the model's answer at a steady, human pace.
 *
 * The previous version wrapped the last N tokens of the string in spans whose React
 * keys shifted on every incoming token, so the whole tail unmounted and replayed its
 * fade ~every frame — it flickered instead of typing. This instead smooths however
 * fast tokens actually arrive into a character reveal that never trails far behind:
 * the deeper the backlog, the faster it catches up. Markdown is rendered live, so the
 * text that types out is already formatted and nothing "snaps" when the turn ends.
 */
function StreamingAnswer({ text, ready, onReady }: { text: string; ready: boolean; onReady: () => void }) {
  const [shown, setShown] = useState(0);
  const targetRef = useRef(text.length);
  const shownRef = useRef(shown);
  targetRef.current = text.length;
  shownRef.current = shown;

  useEffect(() => {
    let raf = 0;
    const tick = () => {
      const target = targetRef.current;
      const current = shownRef.current;
      if (current < target) {
        const backlog = target - current;
        // Exponential catch-up: gentle for a slow trickle, decisive for a burst, but
        // capped so a huge dump still visibly types instead of snapping.
        const speed = Math.min(30, Math.max(1, Math.ceil(backlog / 9)));
        const next = Math.min(target, current + speed);
        shownRef.current = next;
        setShown(next);
      }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, []);

  // When the answer is fully revealed *and* the stored row is waiting, hand over.
  useEffect(() => {
    if (ready && shown >= text.length) onReady();
  }, [ready, shown, text.length, onReady]);

  return <Markdown text={text.slice(0, Math.min(shown, text.length))} />;
}

function shortModel(id: string | undefined): string {
  if (!id) return "no model";
  return id.split("/").pop() ?? id;
}

/** Overlays live on <body>: inside the shell they would be clamped by its
 *  stacking context, which is how the palette ended up painted under the chat. */
function Portal({ children }: { children: React.ReactNode }) {
  return createPortal(children, document.body);
}

export function Home() {
  const state = useStore();
  const t = makeT(state.lang);
  const [draft, setDraft] = useState("");
  const [recording, setRecording] = useState(false);
  const [requesting, setRequesting] = useState(false);
  const [level, setLevel] = useState(0);
  const [micError, setMicError] = useState<string | null>(null);
  const [copied, setCopied] = useState<string | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const [pinned, setPinned] = useState(true);
  const [sheet, setSheet] = useState(false);
  const [history, setHistory] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [boardOpen, setBoardOpen] = useState(false);
  const [preview, setPreview] = useState<any | null>(null);
  const [dragging, setDragging] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const recorder = useRef<WavRecorder | null>(null);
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
  // Show the model that will actually answer: the one that just did, else the head of
  // the reasoning route. The old label showed the first configured model, which stopped
  // being the brain the moment routing changed.
  const model = useMemo(() => {
    const lead =
      state.routing?.roles?.reasoning?.[0]?.ref ?? state.routing?.reasoning?.[0];
    const active =
      lastTrace?.model ??
      lead ??
      state.providerList.find((p: any) => p.kind === "nvidia")?.models?.[0]?.id;
    return shortModel(active as string);
  }, [lastTrace, state.routing, state.providerList]);
  const cursorOn = Boolean(state.cursor?.enabled ?? state.appSettings?.cursor?.enabled);
  const lastAssistantId = useMemo(() => {
    for (let index = state.messages.length - 1; index >= 0; index -= 1) {
      if (state.messages[index].role === "assistant") return state.messages[index].id;
    }
    return null;
  }, [state.messages]);

  useEffect(() => {
    recorder.current = new WavRecorder();
    void actions.loadVoice();
    inputRef.current?.focus();
    return () => recorder.current?.cancel();
  }, []);

  useEffect(() => {
    const node = logRef.current;
    if (node && pinned) node.scrollTop = node.scrollHeight;
  }, [state.messages.length, stream, busy, pinned]);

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
        keys: "⌘N",
        group: t("cmd.group.session"),
        run: () => void actions.newSession(),
      },
      {
        id: "history",
        label: t("cmd.history"),
        keys: "⌘H",
        group: t("cmd.group.session"),
        run: () => setHistory(true),
      },
      {
        id: "reasoning",
        label: state.showReasoning ? t("cmd.reasoningOff") : t("cmd.reasoningOn"),
        keys: "⌘R",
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
        hint: state.appSettings?.vision?.allow_cloud_upload ? "on" : "off",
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
        run: () => setBoardOpen(true),
      },
      {
        id: "settings",
        label: t("home.settings"),
        group: t("cmd.group.view"),
        run: () => setSheet(true),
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
        keys: "esc",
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
    const sessions = state.sessions.slice(0, 8).map<Command>((session) => ({
      id: `session-${session.id}`,
      label: session.title || t("home.untitled"),
      hint: `${session.message_count}`,
      group: t("cmd.group.chats"),
      run: () => void actions.selectSession(session.id),
    }));
    return [...base, ...sessions];
  }, [state.showReasoning, state.speakReplies, state.appSettings, state.sessions, state.messages, lastTrace, busy, stream, t]);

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
      if (meta && event.key.toLowerCase() === "h") {
        event.preventDefault();
        setHistory(true);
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
        setHistory(false);
        setSheet(false);
        setBoardOpen(false);
      }
      if (event.key === "?" && !(event.target instanceof HTMLTextAreaElement)) {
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
    const device = recorder.current;
    if (!device) return;
    if (recording) {
      setRecording(false);
      setLevel(0);
      try {
        await actions.transcribeAndSend(await device.stop());
      } catch (error) {
        setMicError(String(error instanceof Error ? error.message : error));
      }
      return;
    }
    setMicError(null);
    setRequesting(true);
    try {
      await Promise.race([
        device.start(setLevel),
        new Promise<void>((_, reject) =>
          setTimeout(() => reject(new Error("microphone permission was not granted")), 10_000),
        ),
      ]);
      setRecording(true);
    } catch {
      device.cancel();
      setMicError(t("home.micError"));
    } finally {
      setRequesting(false);
    }
  };

  const status = recording
    ? t("simple.listening")
    : requesting
      ? t("simple.requesting")
      : state.transcribing
        ? t("simple.transcribing")
        : state.isThinking
          ? t("simple.thinking")
          : state.voiceState === "speaking"
            ? t("simple.speaking")
            : "";

  return (
    <div className="shell">
      <header className="shell-bar">
        <div className="shell-id">
          <span className={`shell-dot ${state.connection}`} />
          <span className="shell-name">arc</span>
          <span className="shell-sep">/</span>
          <span className="shell-model">{model}</span>
          {cursorOn && (
            <span className="shell-mode" title={t("home.cursorMode")}>
              ◎ cursor
            </span>
          )}
        </div>
        <div className="shell-actions">
          <button className="kbd" onClick={() => setPaletteOpen(true)} title={t("cmd.palette")}>
            ⌘K
          </button>
          <button
            className={`shell-icon ${state.unread > 0 ? "alert" : ""}`}
            onClick={() => setBoardOpen(true)}
            title={t("board.title")}
          >
            {state.unread > 0 ? `🔔${state.unread > 9 ? "9+" : state.unread}` : "🔔"}
          </button>
          <button className="shell-icon" onClick={() => setHistory(true)} title={t("home.history")}>
            ◷
          </button>
          <button className="shell-icon" onClick={() => setSheet(true)} title={t("home.settings")}>
            ⚙
          </button>
        </div>
      </header>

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
          <div className="welcome">
            <div className="welcome-mark" aria-hidden="true">arc</div>
            <h1 className="welcome-title">
              {greeting(state.lang)}
              <span className="welcome-cursor" />
            </h1>
            <p className="welcome-sub">{t("home.ask")}</p>
            <div className="welcome-grid">
              {SUGGESTIONS[state.lang].map((item) => (
                <button key={item.title} className="sug" onClick={() => send(item.prompt)}>
                  <span className="sug-title">{item.title}</span>
                  <span className="sug-prompt">{item.prompt}</span>
                </button>
              ))}
            </div>
            <div className="welcome-hint">
              <kbd>⌘K</kbd> {t("cmd.palette")} · <kbd>?</kbd> {t("cmd.shortcuts")}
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
                  <div className="msg-role">{mine ? "you" : "arc"}</div>
                  <div className="msg-body">
                    {!mine && trace && (
                      <TraceView
                        trace={trace}
                        defaultOpen={message.id === lastAssistantId}
                        showReasoning={state.showReasoning}
                        lang={state.lang}
                        onArtifact={setPreview}
                      />
                    )}
                    {mine ? (
                      <div className="msg-text">{message.content}</div>
                    ) : (
                      <div className="msg-text">
                        <Markdown text={message.content} />
                      </div>
                    )}
                    {!mine && message.content && (
                      <button
                        className="msg-copy"
                        onClick={() => {
                          void navigator.clipboard?.writeText(message.content);
                          setCopied(message.id);
                          window.setTimeout(() => setCopied(null), 1400);
                        }}
                      >
                        {copied === message.id ? t("home.copied") : t("home.copy")}
                      </button>
                    )}
                  </div>
                </article>
              );
            })}

            {stream && (
              <article className="msg msg-arc">
                <div className="msg-role">arc</div>
                <div className="msg-body">
                  <TraceView trace={state.liveTrace} live showReasoning={state.showReasoning} lang={state.lang} />
                  <div className="msg-text streaming">
                    <StreamingAnswer
                      text={stream}
                      ready={Boolean(state.pendingFinal)}
                      onReady={() => void actions.commitFinal()}
                    />
                    <span className="caret" aria-hidden="true" />
                  </div>
                </div>
              </article>
            )}

            {busy && !stream && (
              <article className="msg msg-arc">
                <div className="msg-role">arc</div>
                <div className="msg-body">
                  {state.isThinking ? (
                    <Thinking
                      phase={state.phase}
                      phases={state.liveTrace.phases ?? []}
                      steps={state.liveTrace.steps ?? []}
                      plan={state.liveTrace.plan}
                      elapsed={elapsed}
                      lang={state.lang}
                    />
                  ) : (
                    <div className="msg-working">
                      <span className="pulse-dot" />
                      <span>{status || t("simple.thinking")}</span>
                    </div>
                  )}
                  <TraceView trace={state.liveTrace} live showReasoning={state.showReasoning} lang={state.lang} />
                </div>
              </article>
            )}
          </div>
        )}
      </div>

      {state.approvals.length > 0 && (
        <div className="shell-consent">
          {state.approvals.map((approval) => (
            <div key={approval.id} className="consent">
              <div className="consent-text">
                <strong>{t("home.needsPermission")}</strong>
                <span>{approval.summary}</span>
                {approval.preview && <DiffView diff={approval.preview} />}
              </div>
              <div className="consent-actions">
                <button className="ghost-btn" onClick={() => void actions.decideApproval(approval.id, false, "declined")}>
                  {t("action.deny")}
                </button>
                <button className="solid-btn" onClick={() => void actions.decideApproval(approval.id, true, "approved")}>
                  {t("action.approve")}
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      <div className="shell-composer">
        {micError && <div className="shell-error">{micError}</div>}
        {state.attachments.length > 0 && (
          <div className="attach-row">
            {state.attachments.map((attachment: any) => (
              <span key={attachment.id} className="attach-chip" title={attachment.path}>
                {attachment.is_image ? "🖼" : "📄"} {attachment.name}
                <button onClick={() => actions.removeAttachment(attachment.id)} aria-label="remove">
                  ✕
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
        <div className={`input-shell ${recording ? "listening" : ""}`}>
          <button
            className={`input-cursor ${cursorOn ? "on" : ""}`}
            onClick={() => void actions.toggleCursorMode(!cursorOn)}
            title={t("cursor.toggle")}
            aria-pressed={cursorOn}
            disabled={state.busy["cursor"]}
          >
            {state.busy["cursor"] ? (
              <span className="spinner" />
            ) : (
              <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true">
                <path d="M5 3l14 8-6 1.6L9.6 20 5 3z" fill="currentColor" />
              </svg>
            )}
          </button>
          <button
            className="input-attach"
            onClick={() => fileRef.current?.click()}
            title={t("attach.add")}
            disabled={state.busy["upload"]}
          >
            {state.busy["upload"] ? <span className="spinner" /> : "📎"}
          </button>
          <button
            className={`input-mic ${recording ? "recording" : ""}`}
            onClick={() => void toggleMic()}
            disabled={state.transcribing || requesting}
            aria-label={recording ? t("simple.stop") : t("simple.mic")}
          >
            {requesting ? <span className="spinner" /> : recording ? <span className="mic-square" /> : "🎙"}
          </button>
          <textarea
            ref={inputRef}
            rows={1}
            value={draft}
            placeholder={t("home.placeholder")}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                send();
              }
            }}
          />
          {recording ? (
            <div className="input-levels" aria-hidden="true">
              {[0, 1, 2, 3, 4].map((index) => (
                <i key={index} style={{ transform: `scaleY(${0.2 + Math.min(1, level * (1 + index * 0.3))})` }} />
              ))}
            </div>
          ) : (
            <button className="input-send" onClick={() => send()} disabled={!draft.trim() || busy} aria-label={t("action.send")}>
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                <path d="M4 12l16-8-6 8 6 8-16-8z" fill="currentColor" />
              </svg>
            </button>
          )}
        </div>

        <div className="statusline">
          <span className="status-item">{model}</span>
          <span className="status-sep">·</span>
          <span className="status-item">
            {lastTrace?.usage?.out ? `${lastTrace.usage.out} out` : "0 out"}
          </span>
          {lastTrace?.duration_s ? (
            <>
              <span className="status-sep">·</span>
              <span className="status-item">{lastTrace.duration_s.toFixed(0)}s</span>
            </>
          ) : null}
          <span className="status-fill" />
          {(busy || stream) && (
            <>
              <span className="status-live">{state.phase ?? "working"}…</span>
              <span className="status-item">{elapsed}s</span>
              <button className="status-stop" onClick={() => void actions.stopTurn()}>
                esc
              </button>
            </>
          )}
          {!busy && !stream && (
            <button className="status-stop" onClick={() => setShortcutsOpen(true)}>
              ?
            </button>
          )}
        </div>
      </div>

      <Portal>
        <Board open={boardOpen} onClose={() => setBoardOpen(false)} />
      </Portal>

      {preview && (
        <Portal>
          <ArtifactPreview artifact={preview} onClose={() => setPreview(null)} />
        </Portal>
      )}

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
            ["⌘K", t("cmd.palette")],
            ["⌘N", t("cmd.new")],
            ["⌘H", t("cmd.history")],
            ["⌘R", t("cmd.reasoningToggle")],
            ["esc", t("cmd.stop")],
            ["?", t("cmd.shortcuts")],
            ["enter", t("cmd.send")],
            ["shift+enter", t("cmd.newline")],
          ]}
        />
      </Portal>

      {history && (
        <Portal>
          <div className="drawer-backdrop" onClick={() => setHistory(false)}>
          <aside className="drawer" onClick={(event) => event.stopPropagation()} role="dialog">
            <div className="drawer-head">
              <span>{t("home.history")}</span>
              <button className="drawer-new" onClick={() => { void actions.newSession(); setHistory(false); }}>
                ＋ {t("home.newChat")}
              </button>
            </div>
            <div className="drawer-list">
              {state.sessions.length === 0 && <div className="drawer-empty">{t("home.noChats")}</div>}
              {state.sessions.map((session) => (
                <div key={session.id} className={`drawer-item ${state.activeSessionId === session.id ? "active" : ""}`}>
                  <button
                    className="drawer-main"
                    onClick={() => { void actions.selectSession(session.id); setHistory(false); }}
                  >
                    <span className="drawer-title">{session.title || t("home.untitled")}</span>
                    <span className="drawer-sub">
                      {session.message_count} · {new Date(session.updated_at * 1000).toLocaleDateString()}
                    </span>
                  </button>
                  <button
                    className="drawer-more"
                    title={t("home.rename")}
                    onClick={() => {
                      const title = window.prompt(t("home.rename"), session.title || "");
                      if (title && title.trim()) void actions.renameSession(session.id, title.trim());
                    }}
                  >
                    ✎
                  </button>
                  <button
                    className="drawer-more"
                    title={t("action.delete")}
                    onClick={() => { if (window.confirm(t("home.deleteConfirm"))) void actions.removeSession(session.id); }}
                  >
                    🗑
                  </button>
                </div>
              ))}
            </div>
          </aside>
        </div>
        </Portal>
      )}

      {sheet && (
        <Portal>
          <div className="sheet-backdrop" onClick={() => setSheet(false)}>
          <div className="sheet" onClick={(event) => event.stopPropagation()} role="dialog" aria-modal="true">
            <div className="sheet-grip" />
            <h2 className="sheet-title">{t("home.settings")}</h2>

            <div className="sheet-row">
              <span>{t("home.language")}</span>
              <div className="seg">
                <button className={state.lang === "fa" ? "active" : ""} onClick={() => actions.setLang("fa")}>فارسی</button>
                <button className={state.lang === "en" ? "active" : ""} onClick={() => actions.setLang("en")}>English</button>
              </div>
            </div>
            <div className="sheet-row">
              <span>{t("home.spokenReplies")}</span>
              <button
                className={`switch ${state.speakReplies ? "on" : ""}`}
                onClick={() => actions.setSpeakReplies(!state.speakReplies)}
                aria-pressed={state.speakReplies}
              ><i /></button>
            </div>
            <div className="sheet-row">
              <span>{t("home.showReasoning")}</span>
              <button
                className={`switch ${state.showReasoning ? "on" : ""}`}
                onClick={() => actions.setShowReasoning(!state.showReasoning)}
                aria-pressed={state.showReasoning}
              ><i /></button>
            </div>
            <div className="sheet-row">
              <span>{t("home.vision")}</span>
              <button
                className={`switch ${state.appSettings?.vision?.allow_cloud_upload ? "on" : ""}`}
                onClick={() =>
                  void actions.patchSettings({ vision_allow_cloud_upload: !state.appSettings?.vision?.allow_cloud_upload })
                }
              ><i /></button>
            </div>
            <p className="sheet-note">{t("home.visionNote")}</p>
            <div className="sheet-row">
              <span>{t("home.cursorMode")}</span>
              <button
                className={`switch ${cursorOn ? "on" : ""}`}
                onClick={() => void actions.toggleCursorMode(!cursorOn)}
                aria-pressed={cursorOn}
              ><i /></button>
            </div>
            <p className="sheet-note">{t("home.cursorNote")}</p>
            <div className="sheet-row">
              <span>{t("home.voiceInput")}</span>
              <span className="sheet-value">{state.voiceDevices?.stt?.local ? t("home.ready") : t("home.unavailable")}</span>
            </div>
            <div className="sheet-row">
              <span>{t("home.model")}</span>
              <span className="sheet-value mono">{model}</span>
            </div>
            <button className="sheet-action" onClick={() => { void actions.newSession(); setSheet(false); }}>
              {t("home.newConversation")}
            </button>
            <p className="sheet-note">{t("home.privacyNote")}</p>
          </div>
          </div>
        </Portal>
      )}
    </div>
  );
}