import { useEffect, useRef, useState } from "react";
import { Orb } from "../components/Orb";
import { Icon } from "../components/ui";
import { actions, useStore } from "../lib/store";
import { WavRecorder } from "../lib/recorder";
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
  const [recording, setRecording] = useState(false);
  const [requesting, setRequesting] = useState(false);
  const [level, setLevel] = useState(0);
  const [menu, setMenu] = useState(false);
  const [micError, setMicError] = useState<string | null>(null);
  const recorder = useRef<WavRecorder | null>(null);
  const logRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  const busy = state.isThinking || state.transcribing;
  const sttReady = state.voiceDevices?.stt?.local || state.voiceDevices?.stt?.api;

  useEffect(() => {
    recorder.current = new WavRecorder();
    void actions.loadVoice();
    inputRef.current?.focus();
    return () => recorder.current?.cancel();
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

  const toggleMic = async () => {
    const device = recorder.current;
    if (!device) return;
    if (recording) {
      setRecording(false);
      setLevel(0);
      try {
        const blob = await device.stop();
        await actions.transcribeAndSend(blob);
      } catch (error) {
        setMicError(String(error instanceof Error ? error.message : error));
      }
      return;
    }
    setMicError(null);
    setRequesting(true);
    try {
      // A permission prompt that is never answered must not look like a dead button.
      await Promise.race([
        device.start(setLevel),
        new Promise<void>((_, reject) =>
          setTimeout(() => reject(new Error("microphone permission was not granted")), 10_000),
        ),
      ]);
      setRecording(true);
    } catch (error) {
      device.cancel();
      setMicError(
        state.lang === "fa"
          ? "دسترسی به میکروفون ممکن نشد. در ویندوز → تنظیمات → حریم خصوصی → میکروفون اجازه بدهید، یا از جعبه متن استفاده کنید."
          : "Could not open the microphone. Allow microphone access in Windows → Settings → Privacy → Microphone, or type instead.",
      );
    } finally {
      setRequesting(false);
    }
  };

  const statusLabel = recording
    ? t("simple.listening")
    : requesting
      ? t("simple.requesting")
      : state.transcribing
        ? t("simple.transcribing")
        : state.isThinking
          ? t("simple.thinking")
          : state.voiceState === "speaking"
            ? t("simple.speaking")
            : t("state.idle");

  const orbState = recording
    ? "listening"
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
        {recording && (
          <div className="level-bars" aria-hidden="true">
            {[0, 1, 2, 3, 4, 5, 6].map((index) => (
              <i
                key={index}
                style={{ transform: `scaleY(${0.25 + Math.min(1, level * (1 + index * 0.22))})` }}
              />
            ))}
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
          className={`mic-btn ${recording ? "recording" : ""}`}
          onClick={() => void toggleMic()}
          disabled={state.transcribing || requesting}
          title={recording ? t("simple.stop") : t("simple.mic")}
          aria-label={recording ? t("simple.stop") : t("simple.mic")}
        >
          {requesting ? <span className="spinner" /> : recording ? <span className="mic-square" /> : <span className="mic-glyph">🎙</span>}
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