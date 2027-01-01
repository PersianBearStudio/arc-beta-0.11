import { useEffect, useMemo, useState } from "react";
import { Orb } from "../components/Orb";
import { Badge, Card, Icon, Spinner } from "../components/ui";
import { actions, useStore } from "../lib/store";
import { defaultVoiceFor, useVoiceChat, voiceChat } from "../lib/voice";
import { makeT } from "../lib/i18n";

function orbStateFor(phase: string, thinking: boolean): string {
  if (phase === "connecting" || phase === "thinking" || thinking) return "thinking";
  if (phase === "speaking") return "speaking";
  if (phase === "hearing" || phase === "listening") return "listening";
  return "idle";
}

export function VoiceRoom({ onClose }: { onClose?: () => void }) {
  const state = useStore();
  const t = makeT(state.lang);
  const voice = useVoiceChat();
  const status = state.voice ?? {};
  const [testText, setTestText] = useState(
    state.lang === "fa" ? "A.R.C آنلاین است و صدای شما را می‌شنود." : "A.R.C is online and listening.",
  );
  const [requesting, setRequesting] = useState(false);

  useEffect(() => {
    void actions.loadVoice();
    const timer = window.setInterval(() => void actions.loadVoice(), 8000);
    return () => window.clearInterval(timer);
  }, []);

  const languages: any[] = useMemo(() => status.languages ?? [], [status.languages]);
  const voices: any[] = useMemo(() => {
    const all: any[] = status.tts?.voices ?? [];
    const lang = voice.lang;
    const matching = all.filter((item) => item.lang === lang);
    return matching.length > 0 ? matching : all;
  }, [status.tts, voice.lang]);
  const activeVoice = voice.voice || state.voiceName || defaultVoiceFor(state.lang);
  const model = languages.find((item) => item.code === voice.lang);

  const start = async (handsFree: boolean) => {
    setRequesting(true);
    try {
      await actions.startVoice({ handsFree });
    } finally {
      setRequesting(false);
    }
  };

  const toggle = () => {
    if (voice.active) actions.stopVoice();
    else void start(true);
  };

  const switchLanguage = (code: "fa" | "en") => {
    actions.setLang(code);
    actions.setVoiceName(defaultVoiceFor(code));
  };

  const phaseLabel = voice.active
    ? t(`voice.phase.${voice.phase}`)
    : voice.speaking
      ? t("voice.phase.speaking")
      : t("state.idle");

  const messages = state.messages.filter((message) => message.role === "user" || message.role === "assistant").slice(-8);

  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <aside className="drawer voice-drawer" onClick={(event) => event.stopPropagation()} role="dialog" aria-label={t("voice.title")}>
        <div className="drawer-head">
          <span>{t("voice.title")}</span>
          <button className="drawer-new" onClick={onClose} aria-label={t("action.close")}>
            ✕
          </button>
        </div>
        <div className="drawer-body voice-room">
          <div className="voice-grid">
        <Card
          title={t("voice.title")}
          sub={
            voice.active
              ? voice.handsFree
                ? t("voice.modeHandsFree")
                : t("voice.modePushToTalk")
              : t("voice.subtitle")
          }
        >
          <div className="orb-stage voice-stage" style={{ minHeight: 320 }}>
            <div className="voice-aura" data-phase={voice.active ? voice.phase : "idle"} aria-hidden="true" />
            <Orb state={orbStateFor(voice.phase, state.isThinking)} size={230} />
            <div className="orb-state">{phaseLabel}</div>
            {voice.active && (
              <div className="voice-meter" aria-hidden="true">
                {[0, 1, 2, 3, 4, 5, 6, 7].map((index) => (
                  <i
                    key={index}
                    style={{
                      transform: `scaleY(${0.18 + Math.min(1, voice.level * (1 + index * 0.18))})`,
                      opacity: voice.phase === "speaking" ? 0.45 : 1,
                    }}
                  />
                ))}
              </div>
            )}
            <div className={`voice-transcript ${voice.partial ? "live" : ""}`}>
              {voice.partial || voice.lastHeard || t("voice.transcriptHint")}
            </div>
            {voice.downloading && (
              <div className="voice-download">
                <span>{t("voice.downloadingModel").replace("{file}", voice.downloading.file || "model")}</span>
                <div className="voice-download-bar">
                  <i style={{ width: `${Math.max(2, Math.min(100, voice.downloading.percent || 0))}%` }} />
                </div>
                <span className="voice-download-pct">{Math.round(voice.downloading.percent || 0)}%</span>
              </div>
            )}
            {voice.error && <div className="voice-error">{voice.error}</div>}
          </div>

          <div className="voice-actions">
            <button className={`btn primary voice-toggle ${voice.active ? "live" : ""}`} onClick={toggle} disabled={requesting}>
              {requesting ? <Spinner /> : <Icon name="voice" size={16} />}
              {voice.active ? t("voice.end") : t("voice.start")}
            </button>
            {voice.active && (
              <button className="btn" onClick={() => actions.finishVoice()} title={t("voice.finishHint")}>
                <Icon name="send" size={15} />
                {t("voice.finish")}
              </button>
            )}
            {voice.speaking && (
              <button className="btn danger" onClick={() => actions.stopSpeaking()}>
                <Icon name="stop" size={14} />
                {t("voice.stopSpeaking")}
              </button>
            )}
          </div>
          <p className="hint voice-hint">{t("voice.tips")}</p>
        </Card>

        <div className="grid" style={{ gridTemplateRows: "auto auto 1fr" }}>
          <Card title={t("voice.settings")} sub={t("voice.settingsSub")}>
            <div className="voice-options">
              <div className="voice-option-row">
                <span className="voice-option-label">{t("voice.language")}</span>
                <div className="voice-chips">
                  <button className={`chip-btn ${voice.lang === "fa" ? "on" : ""}`} onClick={() => switchLanguage("fa")}>
                    فارسی
                    {languages.find((item) => item.code === "fa")?.ready ? "" : " ↓"}
                  </button>
                  <button className={`chip-btn ${voice.lang === "en" ? "on" : ""}`} onClick={() => switchLanguage("en")}>
                    English
                    {languages.find((item) => item.code === "en")?.ready ? "" : " ↓"}
                  </button>
                </div>
              </div>
              <div className="voice-option-row">
                <span className="voice-option-label">{t("voice.voice")}</span>
                <div className="voice-chips">
                  {voices.map((item) => (
                    <button
                      key={item.id}
                      className={`chip-btn ${activeVoice === item.id ? "on" : ""}`}
                      onClick={() => actions.setVoiceName(item.id)}
                    >
                      {item.label || item.name}
                      {item.gender === "Female" ? " ♀" : item.gender === "Male" ? " ♂" : ""}
                    </button>
                  ))}
                </div>
              </div>
            </div>
            <div className="voice-model-line">
              <Badge tone={model?.ready ? "ok" : model?.loaded ? "violet" : "dim"}>
                {model?.ready ? t("voice.modelReady") : t("voice.modelOnDemand")}
              </Badge>
              <span className="voice-model-name">
                {t("voice.engineLine")
                  .replace("{engine}", String(status.stt?.engine || "tinyasr"))
                  .replace("{version}", String(status.version || status.stt?.version || "—"))}
              </span>
            </div>
          </Card>

          <Card title={t("voice.capabilities")} sub={t("voice.capabilitiesSub")}>
            <div className="kv">
              <dt>{t("voice.stt")}</dt>
              <dd>
                {status.stt?.local ? (
                  <Badge tone="ok">{t("voice.onDevice")}</Badge>
                ) : (
                  <Badge tone="dim">{t("voice.notReady")}</Badge>
                )}
              </dd>
              <dt>{t("voice.tts")}</dt>
              <dd>
                {status.tts?.engine ? (
                  <Badge tone="ok">{String(status.tts.engine)}</Badge>
                ) : (
                  <Badge tone="dim">{t("voice.notReady")}</Badge>
                )}
              </dd>
              <dt>{t("voice.bargeIn")}</dt>
              <dd>{status.barge_in ? <Badge tone="ok">{t("voice.on")}</Badge> : <Badge tone="dim">{t("voice.off")}</Badge>}</dd>
              <dt>{t("voice.endOfTurn")}</dt>
              <dd>
                <Badge tone="violet">{t("voice.endOfTurnValue")}</Badge>
              </dd>
            </div>
            <div className="row" style={{ marginTop: 12 }}>
              <input
                className="input"
                style={{ flex: 1 }}
                value={testText}
                onChange={(event) => setTestText(event.target.value)}
              />
              <button
                className="btn"
                onClick={() => {
                  voiceChat.setConfig({ lang: voice.lang, voice: activeVoice });
                  actions.voiceSpeak(testText);
                }}
                disabled={!testText.trim()}
              >
                {t("voice.speakTest")}
              </button>
            </div>
            {voice.ttsFailed && <div className="voice-error">{t("voice.ttsFailed")}</div>}
          </Card>

          <Card title={t("voice.conversation")} flush>
            {messages.length === 0 ? (
              <div className="empty">{t("voice.conversationEmpty")}</div>
            ) : (
              <div className="voice-log">
                {messages.map((message) => (
                  <div key={message.id} className={`voice-log-row ${message.role === "user" ? "you" : "arc"}`}>
                    <span className="voice-log-who">{message.role === "user" ? t("app.you") : "A.R.C"}</span>
                    <span className="voice-log-text">{message.content}</span>
                  </div>
                ))}
              </div>
            )}
          </Card>
        </div>
          </div>
        </div>
      </aside>
    </div>
  );
}
