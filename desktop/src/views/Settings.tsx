import { useEffect, useState } from "react";
import { Badge, Card, Field } from "../components/ui";
import { api } from "../lib/api";
import { actions, toast, useStore } from "../lib/store";
import { makeT } from "../lib/i18n";

export function SettingsView() {
  const state = useStore();
  const t = makeT(state.lang);
  const [settings, setSettings] = useState<any>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    api
      .settings()
      .then((value) => setSettings(value))
      .catch((error) => toast("err", String(error?.message ?? error)))
      .finally(() => setLoading(false));
  }, []);

  const patch = (body: Record<string, unknown>) => {
    void actions.patchSettings(body).then(() => {
      api.settings().then(setSettings).catch(() => undefined);
    });
  };

  if (loading || !settings) {
    return (
      <div className="view">
        <Card><div className="empty">{t("common.loading")}</div></Card>
      </div>
    );
  }

  const loop = settings.loop ?? {};
  const voice = settings.voice ?? {};
  const browser = settings.browser ?? {};
  const security = settings.security ?? {};

  return (
    <div className="view">
      <Card title="Runtime budget" sub="Ceilings that stop a mission running away. Enforced per mission.">
        <div className="grid three">
          <Field label={`max tool calls · ${loop.max_tool_calls}`}>
            <input
              type="range"
              min={5}
              max={300}
              value={loop.max_tool_calls}
              onChange={(event) => patch({ loop_max_tool_calls: Number(event.target.value) })}
            />
          </Field>
          <Field label={`max cost · $${loop.max_cost_usd}`}>
            <input
              type="range"
              min={0}
              max={10}
              step={0.1}
              value={loop.max_cost_usd}
              onChange={(event) => patch({ loop_max_cost_usd: Number(event.target.value) })}
            />
          </Field>
          <Field label={`max wall clock · ${Math.round(loop.max_wall_clock_s / 60)} min`}>
            <input
              type="range"
              min={60}
              max={7200}
              step={60}
              value={loop.max_wall_clock_s}
              onChange={(event) => patch({ loop_max_wall_clock_s: Number(event.target.value) })}
            />
          </Field>
        </div>
        <div className="grid three" style={{ marginTop: 14 }}>
          <Field label="plan iterations">
            <input className="input" readOnly value={loop.max_iterations} />
          </Field>
          <Field label="max plan tasks">
            <input className="input" readOnly value={loop.max_plan_tasks} />
          </Field>
          <Field label="max replans">
            <input className="input" readOnly value={loop.max_replans} />
          </Field>
        </div>
      </Card>

      <div className="grid two">
        <Card title="Voice" sub="Speech behaviour. Enabled does not mean available — the doctor tells the truth.">
          <div className="grid" style={{ gap: 12 }}>
            <div className="row" style={{ justifyContent: "space-between" }}>
              <span>voice enabled</span>
              <button className={`btn sm ${voice.enabled ? "primary" : ""}`} onClick={() => patch({ voice_enabled: !voice.enabled })}>
                {voice.enabled ? "on" : "off"}
              </button>
            </div>
            <div className="row" style={{ justifyContent: "space-between" }}>
              <span>continuous conversation</span>
              <button className={`btn sm ${voice.continuous ? "primary" : ""}`} onClick={() => patch({ voice_continuous: !voice.continuous })}>
                {voice.continuous ? "on" : "off"}
              </button>
            </div>
            <div className="row" style={{ justifyContent: "space-between" }}>
              <span>barge-in</span>
              <button className={`btn sm ${voice.barge_in ? "primary" : ""}`} onClick={() => patch({ voice_barge_in: !voice.barge_in })}>
                {voice.barge_in ? "on" : "off"}
              </button>
            </div>
            <Field label="wake word">
              <input
                className="input"
                defaultValue={voice.wake_word}
                onBlur={(event) => event.target.value !== voice.wake_word && patch({ voice_wake_word: event.target.value })}
              />
            </Field>
            <Field label="language">
              <input
                className="input"
                defaultValue={voice.language}
                onBlur={(event) => event.target.value !== voice.language && patch({ voice_language: event.target.value })}
              />
            </Field>
            <div className="row">
              <Badge tone="dim">stt: {voice.stt_engine}</Badge>
              <Badge tone="dim">tts: {voice.tts_engine}</Badge>
            </div>
          </div>
        </Card>

        <Card title="Behaviour" sub="Routing and browser posture.">
          <div className="grid" style={{ gap: 12 }}>
            <Field label="default role">
              <select className="select" defaultValue={settings.default_role} onChange={(event) => patch({ default_role: event.target.value })}>
                {["reasoning", "coding", "fast"].map((role) => (
                  <option key={role} value={role}>{role}</option>
                ))}
              </select>
            </Field>
            <Field label="log level">
              <select className="select" defaultValue={settings.log_level} onChange={(event) => patch({ log_level: event.target.value })}>
                {["DEBUG", "INFO", "WARNING", "ERROR"].map((level) => (
                  <option key={level} value={level}>{level}</option>
                ))}
              </select>
            </Field>
            <div className="row" style={{ justifyContent: "space-between" }}>
              <span>browser headless</span>
              <button className={`btn sm ${browser.headless ? "primary" : ""}`} onClick={() => patch({ browser_headless: !browser.headless })}>
                {browser.headless ? "on" : "off"}
              </button>
            </div>
            <div className="row" style={{ justifyContent: "space-between" }}>
              <span>allow cloud vision upload</span>
              <button
                className={`btn sm ${settings.vision?.allow_cloud_upload ? "primary" : ""}`}
                onClick={() => patch({ vision_allow_cloud_upload: !settings.vision?.allow_cloud_upload })}
              >
                {settings.vision?.allow_cloud_upload ? "on" : "off"}
              </button>
            </div>
            <div className="hint">
              When off, screenshots are never sent to a remote vision model; only a local endpoint may
              receive pixels. Turn this on only if you accept that screen content leaves the machine.
            </div>
            <div className="row" style={{ justifyContent: "space-between" }}>
              <span>auto-summarise sessions</span>
              <button
                className={`btn sm ${settings.memory?.auto_summarize ? "primary" : ""}`}
                onClick={() => patch({ auto_summarize: !settings.memory?.auto_summarize })}
              >
                {settings.memory?.auto_summarize ? "on" : "off"}
              </button>
            </div>
            <Badge tone={security.require_approval ? "ok" : "critical"}>
              approvals {security.require_approval ? "required" : "relaxed"}
            </Badge>
          </div>
        </Card>
      </div>

      <Card title="Security policy — read only" sub="Deliberately not editable from the UI or by the agent.">
        <div className="row">
          <Badge tone="high">threshold: {security.approval_threshold}</Badge>
          <Badge tone="dim">shell: {security.allow_shell ? "allowed" : "blocked"}</Badge>
          <Badge tone="dim">browser: {security.allow_browser ? "allowed" : "blocked"}</Badge>
          <Badge tone="dim">network: {security.allow_network ? "allowed" : "blocked"}</Badge>
          <Badge tone={security.allow_registry ? "warn" : "ok"}>registry: {security.allow_registry ? "allowed" : "blocked"}</Badge>
          <Badge tone={security.allow_self_modification ? "critical" : "ok"}>
            self-modification: {security.allow_self_modification ? "allowed" : "blocked"}
          </Badge>
        </div>
        <p className="hint" style={{ marginTop: 12 }}>
          Change policy by editing <code>config/arc.toml</code> and restarting. That friction is intentional:
          an autonomous agent must not be able to grant itself new powers.
        </p>
      </Card>

      <Card title="Paths" sub="Where state lives.">
        <div className="kv">
          <dt>data directory</dt><dd className="mono">{settings.data_dir}</dd>
          <dt>configuration</dt><dd className="mono">{settings.config_dir}</dd>
          <dt>API</dt><dd className="mono">http://{settings.host}:{settings.port}</dd>
          <dt>sandbox roots</dt><dd className="mono">{state.policy?.sandbox_roots?.join("  ·  ") ?? "—"}</dd>
        </div>
      </Card>
    </div>
  );
}