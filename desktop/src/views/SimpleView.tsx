import { useEffect, useRef, useState } from "react";
import { Orb } from "../components/Orb";
import { Icon } from "../components/ui";
import { actions, useStore } from "../lib/store";
import { useVoiceChat, voiceChat } from "../lib/voice";
import { makeT } from "../lib/i18n";

const EXAMPLES: Record<"en" | "fa", string[]> = {
  en: [
    "What is on my screen right now?",
    "List the five largest files in Downloads",
    "Open Notepad and type hello",
  ],
  fa: [
    "الان روی صفحه‌ام چه چیزی باز است؟",
    "پنج فایل بزرگ پوشه دانلود را نشان بده",
    "نوت‌پد را باز کن و سلام بنویس",
  ],
};

export function SimpleView({ onAdvanced }: { onAdvanced: () => void }) {
  const state = useStore();
  const t = makeT(state.lang);
  const [draft, setDraft] = useState("");
  const [requesting, setRequesting] = useState(false);
  const [menu, setMenu] = useState(false);
  const [micError, setMicError] = useState<string | null>(null);
  const voice = useVoiceChat();
  const recording = voice.active;
  const level = voice.level;
  const handsFree = voice.active && voice.handsFree;
  const logRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  const busy = state.isThinking || state.transcribing || voice.active;
  const sttReady = state.voiceDevices?.stt?.local || state.voiceDevices?.stt?.api;

  useEffect(() => {
    void actions.loadVoice();
    inputRef.current?.focus();
    return () => {
      if (voiceChat.getState().active) voiceChat.stop();
    };
  }, []);

  useEffect(() => {
    const node = logRef.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [state.messages.length, state.streaming, state.isThinking]);

  const send = () => {
    const text = draft.trim();
    if (!text) return;
    setDraft("");
    void actions.send(text);
  };

  const toggleMic = async (handsFreeMode = false) => {
    if (voice.active) {
      actions.stopVoice();
      return;
    }
    setMicError(null);
    setRequesting(true);
    try {
      await actions.startVoice({ handsFree: handsFreeMode });
      const snapshot = voiceChat.getState();
      if (snapshot.error) setMicError(snapshot.error);
    } finally {
      setRequesting(false);
    }
  };

  const statusLabel = requesting
    ? t("simple.requesting")
    : voice.active
      ? voice.phase === "connecting"
        ? voice.downloading
          ? t("voice.preparingModel").replace("{percent}", String(Math.round(voice.downloading.percent || 0)))
          : t("voice.connecting")
        : voice.phase === "thinking" && voice.step
          ? voice.step
          : voice.speaking || voice.phase === "speaking"
            ? t("simple.speaking")
            : voice.phase === "hearing" && voice.partial
              ? voice.partial
              : voice.phase === "thinking" && !state.isThinking
                ? t("simple.thinking")
                : handsFree
                  ? t("voice.listeningHandsFree")
                  : t("simple.listening")
      : state.transcribing
        ? t("simple.transcribing")
        : state.isThinking
          ? t("simple.thinking")
          : state.voiceState === "speaking"
            ? t("simple.speaking")
            : t("state.idle");

  const orbState = voice.active
    ? voice.phase === "connecting" || voice.phase === "thinking"
      ? "thinking"
      : voice.phase === "speaking" || voice.speaking
        ? "speaking"
        : "listening"
    : requesting
      ? "thinking"
      : state.transcribing
        ? "thinking"
        : state.isThinking
          ? "thinking"
          : state.voiceState === "speaking"
            ? "speaking"
            : "idle";

  const isEmpty = state.messages.length === 0 && !state.streaming;

  return (
    <div className="simple">
      <header className="simple-head">
        <div className="simple-brand">
          <span className="simple-dot" data-state={state.connection} />
          <span className="simple-name">A.R.C</span>
          <span className="simple-model">{state.providerList.find((p: any) => p.kind === "nvidia")?.models?.[0]?.id?.split("/").pop() ?? ""}</span>
        </div>
        <div className="simple-actions">
          <button
            className={`icon-btn ${state.speakReplies ? "on" : ""}`}
            title={state.speakReplies ? t("simple.speakOn") : t("simple.speakOff")}
            onClick={() => actions.setSpeakReplies(!state.speakReplies)}
          >
            {state.speakReplies ? "🔊" : "🔇"}
          </button>
          <button className="icon-btn" title="menu" onClick={() => setMenu(!menu)}>
            ⋯
          </button>
          {menu && (
            <div className="simple-menu" onMouseLeave={() => setMenu(false)}>
              <button
                onClick={() => {
                  actions.setLang(state.lang === "fa" ? "en" : "fa");
                  setMenu(false);
                }}
              >
                {state.lang === "fa" ? "English" : "فارسی"}
              </button>
              <button
                onClick={() => {
                  actions.setSpeakReplies(!state.speakReplies);
                  setMenu(false);
                }}
              >
                {state.speakReplies ? t("simple.speakOff") : t("simple.speakOn")}
              </button>
              <button
                onClick={() => {
                  setMenu(false);
                  onAdvanced();
                }}
              >
                {t("simple.advanced")} →
              </button>
              <div className="simple-menu-note">
                {sttReady ? t("simple.sttReady") : t("simple.sttMissing")}
              </div>
            </div>
          )}
        </div>
      </header>

      <div className="simple-orb">
        <Orb size={isEmpty ? 150 : 84} state={orbState} />
        <div className="simple-status">{statusLabel}</div>
        {(recording || voice.speaking || voice.phase === "speaking") && (
          <div className={`level-bars ${voice.speaking || voice.phase === "speaking" ? "speaking" : ""}`} aria-hidden="true">
            {[0, 1, 2, 3, 4, 5, 6].map((index) => {
              const live = voice.speaking || voice.phase === "speaking" ? Math.max(voice.outLevel, 0.05) : level;
              return <i key={index} style={{ transform: `scaleY(${0.25 + Math.min(1, live * (1 + index * 0.22))})` }} />;
            })}
          </div>
        )}
      </div>

      <div className="simple-log" ref={logRef}>
        {isEmpty && (
          <div className="simple-welcome">
            <p className="simple-greeting">{t("simple.greeting")}</p>
            <div className="simple-examples">
              {EXAMPLES[state.lang].map((example) => (
                <button
                  key={example}
                  className="example"
                  onClick={() => {
                    setDraft("");
                    void actions.send(example);
                  }}
                >
                  {example}
                </button>
              ))}
            </div>
          </div>
        )}

        {state.messages.map((message) => {
          if (message.role === "tool") return null;
          const mine = message.role === "user";
          return (
            <div key={message.id} className={`bubble-row ${mine ? "mine" : "theirs"}`}>
              <div className="bubble-simple">{message.content}</div>
            </div>
          );
        })}

        {state.streaming && (
          <div className="bubble-row theirs">
            <div className="bubble-simple streaming">{state.streaming}</div>
          </div>
        )}

        {busy && !state.streaming && (
          <div className="bubble-row theirs">
            <div className="bubble-simple thinking">
              <span className="dot" />
              <span className="dot" />
              <span className="dot" />
            </div>
          </div>
        )}
      </div>

      <div className="simple-composer">
        {micError && <div className="simple-error">{micError}</div>}
        <button
          className={`mic-btn ${recording ? "recording" : ""} ${voice.speaking && !recording ? "speaking" : ""}`}
          onClick={() => {
            if (voice.speaking && !recording) actions.stopSpeaking();
            else void toggleMic();
          }}
          disabled={state.transcribing || requesting}
          title={voice.speaking && !recording ? t("voice.stopSpeaking") : recording ? t("voice.stopListening") : t("simple.mic")}
          aria-label={voice.speaking && !recording ? t("voice.stopSpeaking") : recording ? t("voice.stopListening") : t("simple.mic")}
        >
          {requesting ? (
            <span className="spinner" />
          ) : recording || voice.speaking ? (
            <span className="mic-square" />
          ) : (
            <span className="mic-glyph">🎙</span>
          )}
        </button>
        <button
          className={`mic-btn voice-mode ${handsFree ? "recording" : ""}`}
          onClick={() => void toggleMic(true)}
          disabled={requesting}
          title={handsFree ? t("voice.handsFreeOff") : t("voice.handsFreeOn")}
          aria-label={handsFree ? t("voice.handsFreeOff") : t("voice.handsFreeOn")}
        >
          <span className="mic-glyph">🗣</span>
        </button>
        <textarea
          ref={inputRef}
          value={draft}
          placeholder={t("simple.placeholder")}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              send();
            }
          }}
          rows={1}
        />
        <button className="send-btn" onClick={send} disabled={!draft.trim() || busy} aria-label={t("action.send")}>
          <Icon name="play" size={16} />
        </button>
      </div>

      <footer className="simple-foot">
        <span>{state.lang === "fa" ? "همه‌چیز روی همین کامپیوتر اجرا می‌شود" : "Everything runs on this machine"}</span>
        {state.approvals.length > 0 && (
          <button className="simple-approval" onClick={onAdvanced}>
            {state.lang === "fa"
              ? `${state.approvals.length} کار نیاز به تأیید دارد`
              : `${state.approvals.length} action needs approval`}
          </button>
        )}
      </footer>
    </div>
  );
}