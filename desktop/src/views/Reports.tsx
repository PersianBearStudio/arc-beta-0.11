import { Badge, Card, Empty, Icon, Spinner, Stat } from "../components/ui";
import { actions, useStore } from "../lib/store";
import { makeT } from "../lib/i18n";
import { money, relativeTime, truncate } from "../lib/format";

export function ReportsView() {
  const state = useStore();
  const t = makeT(state.lang);
  const reports = state.reports;
  const errors = state.errors;
  const memory = reports?.memory;
  const tools = reports?.tools;
  const experiences = reports?.experiences ?? errors?.experience?.stats;
  const improvements: any[] = reports?.improvements ?? [];

  return (
    <div className="view">
      <div className="grid four">
        <Card><Stat value={memory?.missions ?? 0} label="missions" hint={`${memory?.missions_by_status?.completed ?? 0} completed`} /></Card>
        <Card><Stat value={tools?.aggregate?.calls ?? 0} label="tool calls" hint={`${Math.round((tools?.aggregate?.success_rate ?? 0) * 100)}% success`} /></Card>
        <Card><Stat value={experiences?.total ?? 0} label="experiences" hint={`${Math.round((experiences?.success_rate ?? 0) * 100)}% reusable success`} /></Card>
        <Card><Stat value={memory?.notes ?? 0} label="memories" hint={`${memory?.pending_approvals ?? 0} pending approvals`} /></Card>
      </div>

      <div className="grid two">
        <Card
          title="Improvement suggestions"
          sub="Derived from recorded failures, not invented."
          actions={
            <button className="btn sm ghost" onClick={() => void actions.loadReports()} disabled={Boolean(state.busy["reports"])}>
              {state.busy["reports"] ? <Spinner /> : <Icon name="refresh" size={13} />}
            </button>
          }
          flush
        >
          {improvements.length === 0 ? (
            <Empty text="No recurring problems detected yet." glyph="check" />
          ) : (
            <div className="list">
              {improvements.map((item, index) => (
                <div key={index} className="list-item">
                  <Badge tone={item.severity === "high" ? "critical" : "warn"}>{item.severity}</Badge>
                  <div className="list-main">
                    <div className="list-title">{item.title}</div>
                    <div className="list-sub">{item.suggested_fix}</div>
                    <div className="hint">seen {item.occurrences}× · {truncate(item.detail, 120)}</div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>

        <Card title="Recurring errors" sub="Signature-clustered so one bug does not look like ten." flush>
          {(errors?.recurring ?? []).length === 0 ? (
            <Empty text="No repeated failures." glyph="check" />
          ) : (
            <div className="list">
              {(errors?.recurring ?? []).map((pattern: any) => (
                <div key={pattern.id} className="list-item">
                  <Badge tone="critical">{pattern.occurrences}×</Badge>
                  <div className="list-main">
                    <div className="list-title mono">{pattern.tool ?? "unknown"} · {pattern.error_type ?? "error"}</div>
                    <div className="list-sub truncate">{pattern.message}</div>
                    <div className="hint">{pattern.resolution ? `resolved: ${pattern.resolution}` : `last seen ${relativeTime(pattern.last_seen)}`}</div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>
      </div>

      <div className="grid two">
        <Card title="Tool reliability" sub="From the audit trail." flush>
          {(tools?.tools ? Object.entries(tools.tools) : []).length === 0 ? (
            <Empty text="No tool calls yet." glyph="tools" />
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>tool</th>
                  <th>calls</th>
                  <th>success</th>
                  <th>avg ms</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries<any>(tools.tools)
                  .sort((a, b) => b[1].calls - a[1].calls)
                  .slice(0, 14)
                  .map(([name, stats]) => (
                    <tr key={name}>
                      <td className="mono" style={{ color: "var(--ink)" }}>{name}</td>
                      <td className="mono">{stats.calls}</td>
                      <td>
                        <Badge tone={stats.success_rate >= 0.8 ? "ok" : stats.success_rate >= 0.5 ? "warn" : "critical"}>
                          {Math.round(stats.success_rate * 100)}%
                        </Badge>
                      </td>
                      <td className="mono">{stats.avg_ms}</td>
                    </tr>
                  ))}
              </tbody>
            </table>
          )}
        </Card>

        <Card title="Learned strategies" sub="Reused on similar goals at planning time." flush>
          {(errors?.experience?.successful ?? []).length === 0 ? (
            <Empty text="Nothing learned yet." glyph="brain" />
          ) : (
            <div className="list">
              {(errors?.experience?.successful ?? []).slice(0, 10).map((experience: any) => (
                <div key={experience.id} className="list-item">
                  <Badge tone="ok">score {experience.score}</Badge>
                  <div className="list-main">
                    <div className="list-title truncate">{experience.goal}</div>
                    <div className="list-sub truncate">{experience.strategy}</div>
                    <div className="hint">used {experience.use_count}× · {money(experience.cost_usd)} · {experience.lessons}</div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>
      </div>

      <Card
        title="Machine report"
        sub="The same doctor output the CLI prints, with live probes."
        actions={
          <button className="btn sm" onClick={() => void actions.loadDoctor(true)} disabled={Boolean(state.busy["doctor"])}>
            {state.busy["doctor"] ? <Spinner /> : <Icon name="refresh" size={13} />} probe
          </button>
        }
      >
        {state.doctor ? (
          <div className="grid two">
            <div className="list" style={{ margin: 0 }}>
              {Object.entries(state.doctor.capabilities ?? {}).map(([name, capability]) => (
                <div key={name} className="list-item">
                  <Badge
                    tone={
                      capability.state === "ready"
                        ? "ok"
                        : capability.state === "unconfigured"
                          ? "dim"
                          : capability.state === "missing_dependency"
                            ? "critical"
                            : "warn"
                    }
                  >
                    {capability.label}
                  </Badge>
                  <div className="list-main">
                    <div className="list-title mono" style={{ fontSize: 12 }}>{name}</div>
                    <div className="list-sub truncate">{capability.detail || capability.hint}</div>
                  </div>
                </div>
              ))}
            </div>
            <div>
              <div className="label">next steps</div>
              <ul style={{ margin: "8px 0 0", paddingInlineStart: 18, fontSize: 12.5, lineHeight: 1.9, color: "var(--ink-2)" }}>
                {(state.doctor.suggestions ?? []).length === 0 ? <li>nothing outstanding</li> : null}
                {(state.doctor.suggestions ?? []).map((suggestion) => (
                  <li key={suggestion}>{suggestion}</li>
                ))}
              </ul>
              <div className="row" style={{ marginTop: 14 }}>
                <Badge tone={state.doctor.can_run_missions ? "ok" : "critical"}>
                  {state.doctor.can_run_missions ? "missions enabled" : "missions blocked"}
                </Badge>
                {state.doctor.database ? (
                  <span className="mono">db {state.doctor.database.integrity_ok ? "intact" : "problem"}</span>
                ) : null}
              </div>
            </div>
          </div>
        ) : (
          <Empty text={t("common.loading")} glyph="reports" />
        )}
      </Card>
    </div>
  );
}