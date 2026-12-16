import { useState } from "react";
import { Badge, Card, Empty, Icon } from "../components/ui";
import { actions, useStore } from "../lib/store";
import { makeT } from "../lib/i18n";
import { relativeTime, shortId, truncate } from "../lib/format";

export function SecurityView() {
  const state = useStore();
  const t = makeT(state.lang);
  const [reason, setReason] = useState("");
  const policy = state.policy;

  return (
    <div className="view">
      {state.approvals.length > 0 ? (
        <Card title={t("security.pending")} sub="Nothing runs until you decide. Ignoring the prompt means no.">
          <div className="grid two">
            {state.approvals.map((approval) => (
              <div key={approval.id} className={`approval-card ${approval.risk === "critical" || approval.risk === "high" ? "high" : ""}`}>
                <div className="row" style={{ justifyContent: "space-between" }}>
                  <strong className="mono">{approval.tool}</strong>
                  <Badge tone={approval.risk}>{approval.risk}</Badge>
                </div>
                <div style={{ fontSize: 12.5 }}>{approval.summary}</div>
                <pre className="step-result" style={{ maxHeight: 120 }}>
                  {truncate(JSON.stringify(approval.args, null, 2), 500)}
                </pre>
                <input
                  className="input"
                  placeholder="reason (optional)"
                  value={reason}
                  onChange={(event) => setReason(event.target.value)}
                />
                <div className="row end">
                  <button className="btn sm danger" onClick={() => void actions.decideApproval(approval.id, false, reason || "declined")}>
                    {t("action.deny")}
                  </button>
                  <button className="btn sm primary" onClick={() => void actions.decideApproval(approval.id, true, reason || "approved")}>
                    {t("action.approve")}
                  </button>
                </div>
                <div className="mono">requested {relativeTime(approval.requested_at)} · {shortId(approval.id)}</div>
              </div>
            ))}
          </div>
        </Card>
      ) : (
        <Card title={t("security.pending")} sub="Default deny: no answer means no.">
          <Empty text={t("security.none")} glyph="security" />
        </Card>
      )}

      <div className="grid" style={{ gridTemplateColumns: "1fr 1fr", alignItems: "start" }}>
        <Card title="Capabilities" sub="What the agent may and may not do." flush>
          <div style={{ maxHeight: "48vh", overflowY: "auto" }}>
            <table className="table">
              <thead>
                <tr>
                  <th>capability</th>
                  <th>granted</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(policy?.capabilities ?? {}).map(([key, value]) => (
                  <tr key={key}>
                    <td>
                      <div className="mono" style={{ color: "var(--ink)" }}>{key}</div>
                      <div className="hint">{value.description}</div>
                    </td>
                    <td>{value.enabled ? <Badge tone="ok">yes</Badge> : <Badge tone="critical">no</Badge>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>

        <div className="grid" style={{ gap: 16 }}>
          <Card title={t("security.invariants")} sub="Hard-coded, not configurable at runtime.">
            <ul style={{ margin: 0, paddingInlineStart: 18, fontSize: 12.5, lineHeight: 1.9, color: "var(--ink-2)" }}>
              {(policy?.invariants ?? []).map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </Card>

          <Card title="Limits" sub="Applied before any tool runs.">
            <div className="kv">
              <dt>approval threshold</dt><dd><Badge tone="high">{policy?.approval_threshold ?? "—"}</Badge></dd>
              <dt>max write</dt><dd className="mono">{policy?.limits?.max_write_bytes ?? "—"} bytes</dd>
              <dt>max delete batch</dt><dd className="mono">{policy?.limits?.max_delete_items ?? "—"}</dd>
              <dt>approval timeout</dt><dd className="mono">{policy?.limits?.approval_timeout_s ?? "—"}s</dd>
            </div>
          </Card>

          <Card title="Sandbox" sub="Reads are confined too, not just writes.">
            <div className="list" style={{ margin: "-16px" }}>
              {(policy?.sandbox_roots ?? []).map((root) => (
                <div key={root} className="list-item">
                  <Badge tone="ok">root</Badge>
                  <div className="list-main mono truncate">{root}</div>
                </div>
              ))}
              {(policy?.denied_commands ?? []).slice(0, 8).map((command) => (
                <div key={command} className="list-item">
                  <Badge tone="critical">blocked</Badge>
                  <div className="list-main mono truncate">{command}</div>
                </div>
              ))}
            </div>
          </Card>
        </div>
      </div>

      <Card
        title="Audit trail"
        sub="Every tool call, approved or not, with its outcome."
        actions={
          <button className="btn sm ghost" onClick={() => void actions.loadSecurity()}>
            <Icon name="refresh" size={13} />
          </button>
        }
        flush
      >
        {state.auditLog.length === 0 ? (
          <Empty text="No tool calls recorded yet." glyph="reports" />
        ) : (
          <div style={{ maxHeight: "46vh", overflowY: "auto" }}>
            <table className="table">
              <thead>
                <tr>
                  <th>when</th>
                  <th>tool</th>
                  <th>risk</th>
                  <th>approved</th>
                  <th>outcome</th>
                  <th>ms</th>
                </tr>
              </thead>
              <tbody>
                {state.auditLog.map((call: any) => (
                  <tr key={call.id}>
                    <td className="mono">{relativeTime(call.created_at)}</td>
                    <td className="mono" style={{ color: "var(--ink)" }}>{call.tool}</td>
                    <td><Badge tone={call.risk ?? "low"}>{call.risk}</Badge></td>
                    <td>
                      {call.approved === null || call.approved === undefined ? (
                        <Badge tone="dim">n/a</Badge>
                      ) : call.approved ? (
                        <Badge tone="ok">yes</Badge>
                      ) : (
                        <Badge tone="critical">no</Badge>
                      )}
                    </td>
                    <td className="truncate" style={{ maxWidth: 340, color: call.ok ? "var(--ink-2)" : "#ffb3c4" }}>
                      {truncate(call.error || call.output || "—", 110)}
                    </td>
                    <td className="mono">{call.duration_ms?.toFixed(0)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}