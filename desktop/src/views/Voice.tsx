import { useEffect, useMemo, useRef, useState } from "react";
import { Orb } from "../components/Orb";
import { Icon, Spinner } from "../components/ui";
import { api } from "../lib/api";
import { actions, useStore } from "../lib/store";
import { defaultVoiceFor, useVoiceChat, voiceChat } from "../lib/voice";
import { makeT } from "../lib/i18n";

const WAVE_BARS = 44;

function orbStateFor(phase: string, thinking: boolean): string {
  if (phase === "connecting" || phase === "thinking" || thinking) return "thinking";
  if (phase === "speaking") return "speaking";
  if (phase === "hearing" || phase === "listening") return "listening";
  return "idle";
}

function sampleFor(voice: { lang: string; label?: string }): string {
  if (voice.lang === "en") return "Hi, I'm A.R.C. How can I help you today?";
  const name = voice.label || "آوا";
  return `سلام، من ${name} هستم. چطور می‌توانم کمکتان کنم؟`;
}

function Waveform({ level, active, phase }: { level: number; active: boolean; phase: string }) {
  const weights = useMemo(
    () =>
      Array.from({ length: WAVE_BARS }, (_, index) => {
        const center = 1 - Math.abs((index / (WAVE_BARS - 1)) * 2 - 1);
        return 0.3 + center * 0.7;
      }),
    [],
  );
  return (
    <div className="voice-wave" data-active={active ? "1" : "0"} data-phase={phase} aria-hidden="true">
      {weights.map((weight, index) => {
        const wobble = 0.62 + 0.38 * Math.sin(index * 1.73 + level * 22);
        const energy = Math.min(1, Math.pow(Math.max(0, level), 0.6) * 1.35);
        const scale = active ? 0.16 + energy * weight * wobble : 0.08 + 0.05 * Math.sin(index * 0.9);
        return <i key={index} style={{ transform: `scaleY(${Math.max(0.06, Math.min(1, scale)).toFixed(3)})` }} />;
      })}
    </div>
  );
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
  const [importOpen, setImportOpen] = useState(false);
  const [importLabel, setImportLabel] = useState("");
  const [importLang, setImportLang] = useState<"fa" | "en">(state.lang === "en" ? "en" : "fa");
  const [importGender, setImportGender] = useState<"Male" | "Female">("Male");
  const [importOnnx, setImportOnnx] = useState<File | null>(null);
  const [importConfig, setImportConfig] = useState<File | null>(null);
  const [importError, setImportError] = useState("");
  const [importing, setImporting] = useState(false);
  const chatRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    void actions.loadVoice();
    const timer = window.setInterval(() => void actions.loadVoice(), 2500);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    chatRef.current?.scrollTo({ top: chatRef.current.scrollHeight, behavior: "smooth" });
  }, [state.messages.length]);

  const languages: any[] = useMemo(() => status.languages ?? [], [status.languages]);
  const allVoices: any[] = useMemo(() => status.tts?.voices ?? [], [status.tts]);
  const lang = voice.lang;
  const voices = useMemo(() => allVoices.filter((item) => item.lang === lang), [allVoices, lang]);
  const activeVoice =
    voices.some((item) => item.id === voice.voice)
      ? voice.voice
      : state.voiceName && voices.some((item) => item.id === state.voiceName)
        ? state.voiceName
        : defaultVoiceFor(lang);
  const activeTts: any[] = status.downloading ?? [];
  const speaking = voice.speaking || voice.phase === "speaking";
  const working = voice.phase === "thinking" && voice.working;
  const narrating = !voice.active && Boolean(voice.step);
  const phase = voice.active ? voice.phase : speaking ? "speaking" : narrating ? "thinking" : "idle";
  const waveLevel = speaking ? Math.max(voice.outLevel, 0.04) : voice.level;
  const phaseLabel = voice.active
    ? t(`voice.phase.${working ? "working" : voice.phase}`)
    : speaking
      ? t("voice.phase.speaking")
      : narrating
        ? t(`voice.phase.${voice.working ? "working" : "thinking"}`)
        : t("state.idle");
  const partial = voice.partial || (speaking ? "" : voice.lastHeard);
  const stepLine = phase === "thinking" && !partial ? voice.step : "";
  const download = voice.downloading;
  const ttsBusy = activeTts.find((item) => item.kind === "tts");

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
    setTestText(code === "fa" ? "A.R.C آنلاین است و صدای شما را می‌شنود." : "A.R.C is online and listening.");
  };

  const selectVoice = (item: any) => {
    if (item.lang !== voice.lang) actions.setLang(item.lang);
    actions.setVoiceName(item.id);
  };

  const previewVoice = (item: any) => {
    selectVoice(item);
    voiceChat.setConfig({ lang: item.lang, voice: item.id, rate: voice.rate });
    voiceChat.speak(sampleFor(item));
  };

  const progressFor = (item: any) =>
    activeTts.find(
      (entry) =>
        entry.kind === "tts" &&
        (entry.voice === item.id || (item.engine === "tiny-ava" && (entry.voice === "tiny-ava" || entry.key === "tts:tiny-ava"))),
    );

  const submitImport = async () => {
    if (!importOnnx || !importConfig) {
      setImportError(t("voice.importNeedFiles"));
      return;
    }
    setImporting(true);
    setImportError("");
    try {
      const form = new FormData();
      form.append("label", importLabel.trim());
      form.append("lang", importLang);
      form.append("gender", importGender);
      form.append("description", t("voice.customVoice"));
      form.append("onnx", importOnnx, importOnnx.name);
      form.append("config", importConfig, importConfig.name);
      const result = await api.voiceImport(form);
      const created = result?.voice;
      if (created?.id) {
        if (created.lang !== voice.lang) actions.setLang(created.lang === "en" ? "en" : "fa");
        actions.setVoiceName(created.id);
      }
      setImportOpen(false);
      setImportLabel("");
      setImportOnnx(null);
      setImportConfig(null);
      await actions.loadVoice();
    } catch (error: any) {
      setImportError(`${t("voice.importFailed")}: ${error?.message || String(error)}`);
    } finally {
      setImporting(false);
    }
  };

  const removeVoice = async (item: any) => {
    if (!item.custom) return;
    try {
      await api.voiceDelete(item.id);
      await actions.loadVoice();
    } catch (error: any) {
      setImportError(`${t("voice.importFailed")}: ${error?.message || String(error)}`);
    }
  };

  const messages = state.messages.filter((message) => message.role === "user" || message.role === "assistant").slice(-14);

  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <aside className="drawer voice-drawer" onClick={(event) => event.stopPropagation()} role="dialog" aria-label={t("voice.title")}>
        <div className="drawer-head voice-drawer-head">
          <div className="voice-drawer-title">
            <span className="voice-drawer-glyph" aria-hidden="true">
              <Icon name="voice" size={16} />
            </span>
            <div>
              <span className="voice-drawer-name">{t("voice.title")}</span>
              <span className="voice-drawer-sub">{t("voice.subtitle")}</span>
            </div>
          </div>
          <button className="drawer-new" onClick={onClose} aria-label={t("action.close")}>
            ✕
          </button>
        </div>
        <div className="drawer-body voice-room">
          <div className="voice-grid">
            <section className="voice-hero" data-phase={phase} data-working={voice.working ? "1" : "0"}>
              <div className="voice-hero-bg" aria-hidden="true">
                <span className="voice-blob a" />
                <span className="voice-blob b" />
                <span className="voice-blob c" />
                <span className="voice-grid-lines" />
              </div>
              <header className="voice-hero-head">
                <span className="voice-pill" data-phase={phase}>
                  <i className="voice-pill-dot" aria-hidden="true" />
                  {phaseLabel}
                </span>
                <div className="voice-engine-chips">
                  <span className="voice-chip">
                    <Icon name="activity" size={12} />
                    TinyASR · {t("voice.local")}
                  </span>
                  <span className="voice-chip">
                    <Icon name="sparkles" size={12} />
                    tiny-ava v2 · {t("voice.local")}
                  </span>
                </div>
              </header>

              <div className="voice-orb-wrap">
                <div className="voice-orb-rings" aria-hidden="true">
                  <i />
                  <i />
                  <i />
                </div>
                <div className="voice-orb-glow" aria-hidden="true" />
                <Orb state={orbStateFor(voice.phase, state.isThinking)} size={238} />
              </div>

              <Waveform level={waveLevel} active={voice.active || speaking} phase={phase} />

              <div
                className={`voice-live-text ${voice.partial ? "live" : ""} ${phase === "thinking" ? "thinking" : ""} ${stepLine ? "working" : ""}`}
                dir="auto"
              >
                {phase === "thinking" && !partial && !stepLine ? (
                  <span className="voice-typing" aria-label={t("voice.phase.thinking")}>
                    <i />
                    <i />
                    <i />
                  </span>
                ) : (
                  partial || stepLine || (voice.active ? t("voice.transcriptHint") : t("voice.heroHint"))
                )}
              </div>

              {voice.steps.length > 0 && (
                <div className="voice-steps" aria-live="polite">
                  {voice.steps.slice(-4).map((step) => (
                    <span key={step.id} className={`voice-step ${step.state}`}>
                      <i className="voice-step-mark" aria-hidden="true">
                        {step.state === "done" ? <Icon name="check" size={11} /> : step.state === "failed" ? "!" : <em />}
                      </i>
                      <span className="voice-step-text" dir="auto">
                        {step.text}
                      </span>
                    </span>
                  ))}
                </div>
              )}

              {download && (
                <div className="voice-download">
                  <span className="voice-download-label">{t("voice.downloadingModel").replace("{file}", download.file || "model")}</span>
                  <div className="voice-download-bar">
                    <i style={{ width: `${Math.max(2, Math.min(100, download.percent || 0))}%` }} />
                  </div>
                  <span className="voice-download-pct">{Math.round(download.percent || 0)}%</span>
                </div>
              )}
              {ttsBusy && (
                <div className="voice-download">
                  <span className="voice-download-label">{t("voice.downloadingVoice")}</span>
                  <div className="voice-download-bar">
                    <i style={{ width: `${Math.max(2, Math.min(100, Number(ttsBusy.percent) || 0))}%` }} />
                  </div>
                  <span className="voice-download-pct">{Math.round(Number(ttsBusy.percent) || 0)}%</span>
                </div>
              )}
              {voice.error && <div className="voice-error">{voice.error}</div>}

              <div className="voice-actions">
                <button className={`voice-main-btn ${voice.active ? "live" : ""}`} onClick={toggle} disabled={requesting}>
                  {requesting ? <Spinner /> : <Icon name={voice.active ? "stop" : "mic"} size={18} />}
                  <span>{voice.active ? t("voice.end") : t("voice.start")}</span>
                </button>
                {voice.active && (
                  <button className="voice-ghost-btn" onClick={() => actions.finishVoice()} title={t("voice.finishHint")}>
                    <Icon name="send" size={15} />
                    {t("voice.finish")}
                  </button>
                )}
                {speaking && (
                  <button className="voice-ghost-btn danger" onClick={() => actions.stopSpeaking()}>
                    <Icon name="stop" size={14} />
                    {t("voice.stopSpeaking")}
                  </button>
                )}
              </div>
              <p className="voice-tip">{t("voice.tips")}</p>
            </section>

            <div className="voice-side">
              <section className="voice-panel">
                <header className="voice-panel-head">
                  <div>
                    <h3>{t("voice.settings")}</h3>
                    <p>{t("voice.settingsSub")}</p>
                  </div>
                  <div className="voice-lang-switch" role="tablist" aria-label={t("voice.language")}>
                    <button className={lang === "fa" ? "on" : ""} onClick={() => switchLanguage("fa")} role="tab" aria-selected={lang === "fa"}>
                      فارسی
                      {languages.find((item) => item.code === "fa")?.ready ? "" : " ↓"}
                    </button>
                    <button className={lang === "en" ? "on" : ""} onClick={() => switchLanguage("en")} role="tab" aria-selected={lang === "en"}>
                      English
                      {languages.find((item) => item.code === "en")?.ready ? "" : " ↓"}
                    </button>
                  </div>
                </header>

                <div className="voice-pick-head">
                  <span className="voice-pick-title">{t("voice.pickTitle")}</span>
                  <button
                    className={`btn ghost sm voice-add-btn ${importOpen ? "on" : ""}`}
                    onClick={() => {
                      setImportOpen((value) => !value);
                      setImportError("");
                      setImportLang(lang === "en" ? "en" : "fa");
                    }}
                    aria-expanded={importOpen}
                  >
                    <Icon name={importOpen ? "close" : "plus"} size={13} />
                    {t("voice.addVoice")}
                  </button>
                </div>
                {importOpen && (
                  <div className="voice-import">
                    <div className="voice-import-head">
                      <b>{t("voice.importTitle")}</b>
                      <em>{t("voice.importHint")}</em>
                    </div>
                    <div className="voice-import-grid">
                      <label>
                        <span>{t("voice.importLabel")}</span>
                        <input
                          className="input"
                          value={importLabel}
                          onChange={(event) => setImportLabel(event.target.value)}
                          placeholder={lang === "en" ? "My voice" : "صدای من"}
                          dir="auto"
                        />
                      </label>
                      <label>
                        <span>{t("voice.importLang")}</span>
                        <select className="input" value={importLang} onChange={(event) => setImportLang(event.target.value === "en" ? "en" : "fa")}>
                          <option value="fa">فارسی</option>
                          <option value="en">English</option>
                        </select>
                      </label>
                      <label>
                        <span>{t("voice.importGender")}</span>
                        <select className="input" value={importGender} onChange={(event) => setImportGender(event.target.value === "Female" ? "Female" : "Male")}>
                          <option value="Male">{t("voice.importMale")}</option>
                          <option value="Female">{t("voice.importFemale")}</option>
                        </select>
                      </label>
                      <label className="voice-import-file">
                        <span>{t("voice.importModel")}</span>
                        <input type="file" accept=".onnx" onChange={(event) => setImportOnnx(event.target.files?.[0] ?? null)} />
                        <em>{importOnnx ? importOnnx.name : "—"}</em>
                      </label>
                      <label className="voice-import-file">
                        <span>{t("voice.importConfig")}</span>
                        <input type="file" accept=".json,.onnx.json" onChange={(event) => setImportConfig(event.target.files?.[0] ?? null)} />
                        <em>{importConfig ? importConfig.name : "—"}</em>
                      </label>
                    </div>
                    {importError && <div className="voice-import-error">{importError}</div>}
                    <div className="voice-import-actions">
                      <button className="btn voice-test-btn" onClick={() => void submitImport()} disabled={importing}>
                        {importing ? <Spinner /> : <Icon name="plus" size={14} />}
                        {importing ? t("voice.importing") : t("voice.importSubmit")}
                      </button>
                      <button className="btn ghost" onClick={() => setImportOpen(false)} disabled={importing}>
                        {t("action.cancel")}
                      </button>
                    </div>
                  </div>
                )}
                <div className="voice-cards">
                  {voices.map((item) => {
                    const selected = activeVoice === item.id;
                    const progress = progressFor(item);
                    const downloaded = Boolean(item.downloaded) || Boolean(item.loaded);
                    return (
                      <div
                        key={item.id}
                        className={`voice-card ${selected ? "on" : ""} ${downloaded ? "ready" : ""} ${item.custom ? "custom" : ""}`}
                        onClick={() => selectVoice(item)}
                        onKeyDown={(event) => {
                          if (event.key === "Enter" || event.key === " ") {
                            event.preventDefault();
                            selectVoice(item);
                          }
                        }}
                        role="button"
                        tabIndex={0}
                        aria-pressed={selected}
                      >
                        <span className={`voice-avatar ${item.gender === "Female" ? "f" : "m"}`} aria-hidden="true">
                          {item.gender === "Female" ? "♀" : "♂"}
                        </span>
                        <span className="voice-card-main">
                          <span className="voice-card-name">
                            {item.label || item.name}
                            {item.quality === "high" && <em>HQ</em>}
                            {item.custom && <em className="custom">{t("voice.customBadge")}</em>}
                          </span>
                          <span className="voice-card-meta">
                            {progress
                              ? `${t("voice.downloadingVoice")} ${Math.round(Number(progress.percent) || 0)}%`
                              : downloaded
                                ? item.description || t("voice.voiceReady")
                                : t("voice.voiceDownload").replace("{mb}", String(item.size_mb || 60))}
                          </span>
                        </span>
                        <span className="voice-card-side">
                          {downloaded && !progress && (
                            <span className="voice-card-check" aria-hidden="true">
                              <Icon name="check" size={13} />
                            </span>
                          )}
                          {item.custom && (
                            <button
                              className="voice-card-del"
                              onClick={(event) => {
                                event.stopPropagation();
                                void removeVoice(item);
                              }}
                              title={t("voice.deleteVoice")}
                              aria-label={t("voice.deleteVoice")}
                            >
                              <Icon name="trash" size={13} />
                            </button>
                          )}
                          <button
                            className="voice-card-play"
                            onClick={(event) => {
                              event.stopPropagation();
                              previewVoice(item);
                            }}
                            title={t("voice.preview")}
                            aria-label={t("voice.preview")}
                          >
                            <Icon name="play" size={13} />
                          </button>
                        </span>
                        {progress && (
                          <span className="voice-card-progress" aria-hidden="true">
                            <i style={{ width: `${Math.max(2, Math.min(100, Number(progress.percent) || 0))}%` }} />
                          </span>
                        )}
                      </div>
                    );
                  })}
                </div>

                <div className="voice-slider-row">
                  <span className="voice-slider-label">{t("voice.rate")}</span>
                  <input
                    type="range"
                    min={75}
                    max={150}
                    step={5}
                    value={voice.rate}
                    onChange={(event) => actions.setVoiceRate(Number(event.target.value))}
                    aria-label={t("voice.rate")}
                  />
                  <span className="voice-slider-val">{Math.round(voice.rate)}%</span>
                </div>

                <div className="voice-test-row">
                  <input
                    className="input"
                    value={testText}
                    onChange={(event) => setTestText(event.target.value)}
                    placeholder={t("voice.testPlaceholder")}
                    dir="auto"
                  />
                  <button
                    className="btn voice-test-btn"
                    onClick={() => {
                      voiceChat.setConfig({ lang: voice.lang, voice: activeVoice, rate: voice.rate });
                      actions.voiceSpeak(testText);
                    }}
                    disabled={!testText.trim()}
                  >
                    <Icon name="play" size={14} />
                    {t("voice.speakTest")}
                  </button>
                </div>
                <div className="voice-toggle-row">
                  <span className="voice-toggle-copy">
                    <b>{t("voice.narrate")}</b>
                    <em>{t("voice.narrateSub")}</em>
                  </span>
                  <button
                    className={`switch ${state.voiceNarration ? "on" : ""}`}
                    onClick={() => actions.setVoiceNarration(!state.voiceNarration)}
                    aria-pressed={state.voiceNarration}
                    aria-label={t("voice.narrate")}
                  >
                    <i />
                  </button>
                </div>
                {voice.ttsFailed && <div className="voice-error">{t("voice.ttsFailed")}</div>}
              </section>

              <section className="voice-panel voice-convo">
                <header className="voice-panel-head">
                  <div>
                    <h3>{t("voice.conversation")}</h3>
                    <p>{t("voice.conversationSub")}</p>
                  </div>
                  <span className="voice-convo-count">{messages.length}</span>
                </header>
                <div className="voice-chat" ref={chatRef}>
                  {messages.length === 0 ? (
                    <div className="voice-chat-empty">{t("voice.conversationEmpty")}</div>
                  ) : (
                    messages.map((message) => (
                      <div key={message.id} className={`voice-bubble ${message.role === "user" ? "you" : "arc"}`}>
                        {message.role !== "user" && (
                          <span className="voice-bubble-avatar" aria-hidden="true">
                            A
                          </span>
                        )}
                        <div className="voice-bubble-body">
                          <span className="voice-bubble-who">{message.role === "user" ? t("app.you") : "A.R.C"}</span>
                          <span className="voice-bubble-text" dir="auto">
                            {message.content}
                          </span>
                        </div>
                      </div>
                    ))
                  )}
                </div>
              </section>

              <section className="voice-caps">
                <span className="voice-cap">
                  <b>{t("voice.stt")}</b>
                  <em>{status.stt?.local ? t("voice.onDevice") : t("voice.notReady")}</em>
                </span>
                <span className="voice-cap">
                  <b>{t("voice.tts")}</b>
                  <em>{status.tts?.engine ? `${status.tts.engine} · ${t("voice.local")}` : t("voice.notReady")}</em>
                </span>
                <span className="voice-cap">
                  <b>{t("voice.bargeIn")}</b>
                  <em>{status.barge_in ? t("voice.on") : t("voice.off")}</em>
                </span>
                <span className="voice-cap">
                  <b>{t("voice.endOfTurn")}</b>
                  <em>{t("voice.endOfTurnValue")}</em>
                </span>
                <span className="voice-cap voice-cap-model">
                  <b>{t("voice.model")}</b>
                  <em>
                    {t("voice.engineLine")
                      .replace("{engine}", String(status.stt?.engine || "tinyasr"))
                      .replace("{version}", String(status.version || status.stt?.version || "—"))}
                  </em>
                </span>
              </section>
            </div>
          </div>
        </div>
      </aside>
    </div>
  );
}
