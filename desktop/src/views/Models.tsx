import { useState } from "react";
import { Badge, Card, Empty, Icon, Spinner } from "../components/ui";
import { actions, useStore } from "../lib/store";
import { makeT } from "../lib/i18n";

export function ModelsView() {
  const state = useStore();
  const t = makeT(state.lang);
  const health = state.modelHealth;
  const healthByProvider: Record<string, any> = {};
  for (const row of health?.providers ?? []) healthByProvider[row.provider] = row;

  const nvidia = state.providerList.find((item: any) => item.kind === "nvidia");
  const detail = nvidia ? state.providerDetail[nvidia.id] : null;
  const probe = state.lastProbe;
  const [keyDraft, setKeyDraft] = useState("");
  const [effort, setEffort] = useState<string | null>(null);

  const secretName = detail?.credential_variable ?? "NVIDIA_API_KEY";
  const keyPresent = Boolean(detail?.has_credentials);
  const currentEffort = effort ?? detail?.reasoning_effort ?? "high";

  return (
    <div className="view">
      {nvidia && (
        <Card
          title="NVIDIA Nemotron"
          sub="Primary reasoning, vision and tool-calling brain."
          actions={
            <div className="row">
              <button
                className="btn sm"
                onClick={() => void actions.probeProvider(nvidia.id, false)}
                disabled={Boolean(state.busy[`probe:${nvidia.id}`])}
              >
                {state.busy[`probe:${nvidia.id}`] ? <Spinner /> : <Icon name="refresh" size={13} />} test connection
              </button>
              <button
                className="btn sm"
                onClick={() => void actions.probeProvider(nvidia.id, true)}
                disabled={Boolean(state.busy[`probe:${nvidia.id}`])}
              >
                test with prompt
              </button>
            </div>
          }
        >
          <div className="row" style={{ gap: 10, marginBottom: 14 }}>
            <Badge tone={keyPresent ? "ok" : "critical"}>{keyPresent ? "key configured" : "no key"}</Badge>
            <Badge tone="violet">{detail?.models?.[0]?.id ?? "—"}</Badge>
            <Badge tone={probe?.ok ? "ok" : probe ? "critical" : "dim"}>
              {probe ? (probe.ok ? `${Math.round(probe.latency_ms)}ms` : "unreachable") : "not probed"}
            </Badge>
            {probe?.chat?.usage && (
              <Badge tone="dim">
                {probe.chat.usage.prompt_tokens} in / {probe.chat.usage.completion_tokens} out
              </Badge>
            )}
            {detail?.credential_source && detail.credential_source !== "none" && (
              <span className="hint">key source: {detail.credential_source}</span>
            )}
          </div>

          <div className="grid two" style={{ gap: 14 }}>
            <div className="grid" style={{ gap: 10 }}>
              <div>
                <div className="label">endpoint</div>
                <div className="mono">{detail?.base_url}</div>
              </div>
              <div>
                <div className="label">serves roles</div>
                <div className="row" style={{ gap: 6, marginTop: 4 }}>
                  {Object.keys(detail?.roles ?? {}).length === 0 ? (
                    <Badge tone="dim">not routed</Badge>
                  ) : (
                    Object.keys(detail?.roles ?? {}).map((role) => (
                      <Badge key={role} tone="violet">{role}</Badge>
                    ))
                  )}
                </div>
              </div>
              <div>
                <div className="label">reasoning effort</div>
                <div className="row" style={{ gap: 6, marginTop: 6 }}>
                  {(detail?.reasoning_efforts_supported?.length ? detail.reasoning_efforts_supported : ["none", "low", "high"]).map(
                    (option: string) => (
                      <button
                        key={option}
                        className={`btn sm ${currentEffort === option ? "primary" : ""}`}
                        onClick={() => {
                          setEffort(option);
                          void actions.setReasoningEffort(nvidia.id, option);
                        }}
                      >
                        {option}
                      </button>
                    ),
                  )}
                </div>
                <div className="hint" style={{ marginTop: 6 }}>
                  Applied to reasoning, planning and agent steps. Cheap phases (understanding, verification)
                  always use low effort.
                </div>
              </div>
            </div>

            <div className="grid" style={{ gap: 10 }}>
              <div>
                <div className="label">API key</div>
                <div className="row" style={{ marginTop: 6 }}>
                  <input
                    className="input"
                    type="password"
                    autoComplete="off"
                    spellCheck={false}
                    placeholder={keyPresent ? "•••••••• (stored — replace to rotate)" : "paste NVIDIA_API_KEY"}
                    value={keyDraft}
                    onChange={(event) => setKeyDraft(event.target.value)}
                  />
                  <button
                    className="btn primary sm"
                    disabled={!keyDraft.trim() || Boolean(state.busy["secret"])}
                    onClick={() => {
                      void actions.saveSecret("nvidia", keyDraft).then(() => setKeyDraft(""));
                    }}
                  >
                    save
                  </button>
                </div>
                <div className="hint" style={{ marginTop: 6 }}>
                  Write-only. Stored in Windows DPAPI under your user account; this API cannot read it back.
                </div>
              </div>
              <div className="row">
                <button
                  className="btn sm ghost"
                  onClick={() => void actions.removeSecret("nvidia")}
                  disabled={!keyPresent}
                >
                  <Icon name="trash" size={12} /> remove key
                </button>
                <span className="hint">or set {secretName} in the environment</span>
              </div>
              {probe?.chat?.text && (
                <div className="step-result" style={{ maxHeight: 90 }}>
                  {probe.chat.text}
                </div>
              )}
              {probe?.chat?.reasoning_chars ? (
                <div className="hint">
                  {probe.chat.reasoning_chars} characters of reasoning were generated and withheld from the reply.
                </div>
              ) : null}
              {probe && !probe.ok && probe.error ? (
                <div className="step-result" style={{ borderColor: "rgba(251,92,125,0.35)", color: "#ffc2cf" }}>
                  {String(probe.error).slice(0, 300)}
                </div>
              ) : null}
            </div>
          </div>
        </Card>
      )}

      <Card
        title={t("nav.models")}
        sub="A role is a capability, not a vendor. The manager picks and fails over automatically."
        actions={
          <div className="row">
            <button className="btn sm" onClick={() => void actions.probeModels()} disabled={Boolean(state.busy["modelHealth"])}>
              {state.busy["modelHealth"] ? <Spinner /> : <Icon name="refresh" size={13} />} {t("action.probe")}
            </button>
            <button className="btn sm ghost" onClick={() => void actions.loadModels()}>
              reload
            </button>
          </div>
        }
        flush
      >
        {state.providers.length === 0 ? (
          <Empty text="No providers configured. Set ARC_PROVIDER__* in .env." glyph="models" />
        ) : (
          <div style={{ maxHeight: "48vh", overflowY: "auto" }}>
            <table className="table">
              <thead>
                <tr>
                  <th>provider</th>
                  <th>endpoint</th>
                  <th>models</th>
                  <th>credentials</th>
                  <th>health</th>
                </tr>
              </thead>
              <tbody>
                {state.providers.map((provider: any) => (
                  <tr key={provider.id}>
                    <td>
                      <div style={{ color: "var(--ink)" }}>{provider.label}</div>
                      <div className="mono">{provider.id} · {provider.kind}</div>
                    </td>
                    <td className="mono truncate" style={{ maxWidth: 250 }}>{provider.base_url}</td>
                    <td>
                      <div className="row" style={{ gap: 4 }}>
                        {provider.models.map((model: any) => (
                          <Badge key={model.id} tone={model.supports_vision ? "violet" : "dim"}>{model.id}</Badge>
                        ))}
                      </div>
                    </td>
                    <td>{provider.has_credentials ? <Badge tone="ok">set</Badge> : <Badge tone="dim">none</Badge>}</td>
                    <td>
                      {!provider.enabled ? (
                        <Badge tone="dim">disabled</Badge>
                      ) : healthByProvider[provider.id] ? (
                        healthByProvider[provider.id].ok ? (
                          <Badge tone="ok">{Math.round(healthByProvider[provider.id].latency_ms)}ms</Badge>
                        ) : (
                          <Badge tone="critical">unreachable</Badge>
                        )
                      ) : (
                        <Badge tone="dim">unprobed</Badge>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <div className="grid two">
        <Card title="Routing" sub="First candidate wins; the rest are the fallback chain.">
          {!state.routing ? (
            <Empty text="Routing not loaded." glyph="plan" />
          ) : (
            <div className="list" style={{ margin: "-16px" }}>
              {Object.entries(state.routing.roles ?? {}).map(([role, candidates]: [string, any]) => (
                <div key={role} className="list-item">
                  <Badge tone="violet">{role}</Badge>
                  <div className="list-main">
                    {candidates.length === 0 ? (
                      <span className="hint">no model serves this role</span>
                    ) : (
                      <div className="row" style={{ gap: 6 }}>
                        {candidates.map((candidate: any, index: number) => (
                          <Badge key={candidate.ref} tone={index === 0 ? "ok" : "dim"}>
                            {candidate.ref}
                          </Badge>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>

        <Card title="Health detail" sub={health ? `${health.usable_providers} usable` : "not probed yet"}>
          {!health ? (
            <Empty text="Probe the providers to see live latency." glyph="models" />
          ) : (
            <div className="list" style={{ margin: "-16px" }}>
              {(health.providers ?? []).map((row: any) => (
                <div key={row.provider} className="list-item">
                  <Badge tone={row.ok ? "ok" : row.enabled ? "critical" : "dim"}>
                    {row.ok ? "ok" : row.enabled ? "down" : "off"}
                  </Badge>
                  <div className="list-main">
                    <div className="list-title mono">{row.provider}</div>
                    <div className="list-sub truncate">
                      {row.note || `${row.models_available} models · ${Math.round(row.latency_ms || 0)}ms`}
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>
      </div>

      <Card title="How selection works" sub="Transparent, not magic.">
        <ul style={{ margin: 0, paddingInlineStart: 18, fontSize: 12.5, color: "var(--ink-2)", lineHeight: 1.9 }}>
          <li>Role → ordered candidates from the routing table, filtered by required capabilities (tools, vision, context size).</li>
          <li>The first candidate answers. On a terminal error the next is tried, and the switch is published to this UI.</li>
          <li>Transient failures (429, 5xx, timeout) retry with jittered backoff before falling over.</li>
          <li>If a parameter is rejected by the endpoint it is dropped and the call retried once.</li>
          <li>Prompts are trimmed to fit the model window; if they still do not fit, the call fails loudly.</li>
          <li>Reasoning tokens are generated but never rendered as the answer — only the final reply is shown.</li>
        </ul>
      </Card>
    </div>
  );
}