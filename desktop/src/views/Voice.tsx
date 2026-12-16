import { useState } from "react";
import { Orb } from "../components/Orb";
import { Badge, Card, Icon, Spinner } from "../components/ui";
import { actions, useStore } from "../lib/store";
import { makeT } from "../lib/i18n";
import { relativeTime } from "../lib/format";

export function VoiceView() {
  const state = useStore();
  const t = makeT(state.lang);
  const [testText, setTestText] = useState("A.R.C is online and listening.");
  const voice = state.voice ?? {};
  const busy = Boolean(state.busy["voice"]);

  const transcripts = state.activity.filter((item) => item.title === "heard" || item.title === "answered").slice(0, 14);

  return (
    <div className="view">
      <div className="grid two">
        <Card title="Voice channel" sub={voice.enabled === false ? "voice is not initialised on the server" : `mode · ${state.voiceState}`}>
          <div className="orb-stage" style={{ minHeight: 300 }}>
            <Orb state={state.voiceState !== "idle" ? state.voiceState : undefined} size={240} />
            <div className="orb-state">{t(`state.${state.voiceState}`) === `state.${state.voiceState}` ? state.voiceState : t(`state.${state.voiceState}`)}</div>
          </div>
          <div className="row" style={{ marginTop: 16, justifyContent: "center" }}>
            <button className="btn primary" onClick={() => void actions.voiceListen()} disabled={busy}>
              {busy ? <Spinner /> : <Icon name="voice" size={15} />} listen once
            </button>
            <button className="btn" onClick={() => void actions.voiceContinuous(true)}>continuous on</button>
            <button className="btn" onClick={() => void actions.voiceContinuous(false)}>continuous off</button>
            <button className="btn danger" onClick={() => void actions.voiceStop()}>
              <Icon name="stop" size={14} /> interrupt
            </button>
          </div>
        </Card>

        <div className="grid" style={{ gridTemplateRows: "auto auto 1fr" }}>
          <Card title="Capabilities" sub="Reported by the kernel, not assumed by the UI.">
            <div className="kv">
              <dt>microphone</dt><dd>{voice.microphone ? <Badge tone="ok">available</Badge> : <Badge tone="critical">missing</Badge>}</dd>
              <dt>speech to text</dt><dd>{voice.stt ?? <Badge tone="dim">unconfigured</Badge>}</dd>
              <dt>text to speech</dt><dd>{voice.tts ?? <Badge tone="dim">unconfigured</Badge>}</dd>
              <dt>wake word</dt><dd className="mono">{voice.wake_word ?? "—"}</dd>
              <dt>barge-in</dt><dd>{voice.barge_in ? <Badge tone="ok">on</Badge> : <Badge tone="dim">off</Badge>}</dd>
            </div>
            <p className="hint" style={{ marginTop: 12 }}>
              Barge-in detects your voice by microphone energy, so with open speakers the assistant can interrupt
              itself. Use headphones, or turn barge-in off in Settings.
            </p>
          </Card>

          <Card title="Speak a line" sub="Exercises the TTS engine directly.">
            <div className="row">
              <input className="input" style={{ flex: 1 }} value={testText} onChange={(event) => setTestText(event.target.value)} />
              <button className="btn" onClick={() => void actions.voiceSpeak(testText)} disabled={!testText.trim()}>
                speak
              </button>
            </div>
          </Card>

          <Card title="Heard / spoken" flush>
            {transcripts.length === 0 ? (
              <div className="empty">Nothing transcribed yet.</div>
            ) : (
              <div className="list">
                {transcripts.map((item) => (
                  <div key={item.id} className="list-item">
                    <Badge tone={item.title === "heard" ? "violet" : "ok"}>{item.title}</Badge>
                    <div className="list-main">
                      <div className="list-title truncate">{item.detail}</div>
                      <div className="list-sub">{relativeTime(item.ts)}</div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </Card>
        </div>
      </div>
    </div>
  );
}