import { useState } from "react";
import { Orb } from "../components/Orb";
import { Badge, Bar, Card, Empty, Icon, PhaseStrip, Stat } from "../components/ui";
import { actions, useStore } from "../lib/store";
import { makeT } from "../lib/i18n";
import { dateTime, relativeTime, shortId, truncate } from "../lib/format";

const PHASES = ["observe", "understand", "plan", "execute", "verify", "learn"];

export function CommandCenter() {
  const state = useStore();
  const t = makeT(state.lang);
  const [draft, setDraft] = useState("");

  const capabilities = state.doctor?.capabilities ?? {};
  const ready = Object.values(capabilities).filter((capability) => capability.state === "ready").length;
  const total = Object.keys(capabilities).length;
  const activeMissions = state.missions.filter((mission) =>
    ["running", "planning", "verifying", "paused", "awaiting_approval"].includes(mission.status),
  );
  const completed = state.missions.filter((mission) => mission.status === "completed").length;
  const failed = state.missions.filter((mission) => mission.status === "failed").length;
  const successRate = completed + failed > 0 ? completed / (completed + failed) : 0;

  const launch = () => {
    const text = draft.trim();
    if (!text) return;
    setDraft("");
    void actions.send(text);
    actions.setView("chat");
  };

  return (
    <div className="view">
      <div className="grid two">
        <Card
          title="Core status"
          sub={state.health ? `${state.health.app} ${state.health.version} · ${state.connection}` : t("common.loading")}
          actions={
            <button className="btn sm" onClick={() => void actions.loadDoctor(true)}>
              <Icon name="refresh" size={13} /> probe
            </button>
          }
        >
          <div className="orb-stage">
            <Orb />
            <div className="orb-state">
              {state.isThinking ? t("state.thinking") : state.phase ? `${t("state.working")} · ${state.phase}` : t("state.idle")}
            </div>
          </div>
          <div style={{ marginTop: 14 }}>
            <PhaseStrip phases={PHASES} trace={state.phaseTrace} />
          </div>
        </Card>

        <div className="grid" style={{ gridTemplateRows: "auto auto" }}>
          <div className="grid two">
            <Card>
              <Stat value={ready} label="capabilities ready" hint={`${total} probed`} />
            </Card>
            <Card>
              <Stat value={`${Math.round(successRate * 100)}%`} label="mission success" hint={`${completed} ok / ${failed} failed`} />
            </Card>
            <Card>
              <Stat value={state.status?.tools ?? state.tools.length ?? 0} label="tools registered" hint={`${state.tools.filter((tool) => tool.available).length} available`} />
            </Card>
            <Card>
              <Stat value={state.approvals.length} label="awaiting approval" hint={state.approvals.length ? "needs a decision" : "clear"} />
            </Card>
          </div>

          <Card title="Give a mission" sub="Describe the outcome, not the steps — the planner will figure out the rest.">
            <div className="row" style={{ alignItems: "stretch" }}>
              <textarea
                className="input"
                style={{ flex: 1, minHeight: 74, fontFamily: "inherit", resize: "vertical" }}
                placeholder={t("chat.placeholder")}
                value={draft}
                onChange={(event) => setDraft(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && !event.shiftKey) {
                    event.preventDefault();
                    launch();
                  }
                }}
              />
              <button className="btn primary" onClick={launch} disabled={!draft.trim()} style={{ height: "auto" }}>
                <Icon name="play" size={14} /> {t("action.send")}
              </button>
            </div>
          </Card>
        </div>
      </div>

      {state.approvals.length > 0 && (
        <Card title={t("security.pending")} sub="Risky actions are held until you decide.">
          <div className="grid two">
            {state.approvals.map((approval) => (
              <div key={approval.id} className={`approval-card ${approval.risk === "critical" || approval.risk === "high" ? "high" : ""}`}>
                <div className="row" style={{ justifyContent: "space-between" }}>
                  <strong className="mono">{approval.tool}</strong>
                  <Badge tone={approval.risk}>{approval.risk}</Badge>
                </div>
                <div style={{ fontSize: 12.5 }}>{approval.summary}</div>
                <div className="row end">
                  <button className="btn sm danger" onClick={() => void actions.decideApproval(approval.id, false, "declined from command center")}>
                    {t("action.deny")}
                  </button>
                  <button className="btn sm primary" onClick={() => void actions.decideApproval(approval.id, true, "approved from command center")}>
                    {t("action.approve")}
                  </button>
                </div>
              </div>
            ))}
          </div>
        </Card>
      )}

      <div className="grid two">
        <Card title="Active missions" flush actions={<button className="btn ghost sm" onClick={() => actions.setView("missions")}>open</button>}>
          {activeMissions.length === 0 ? (
            <Empty text="Nothing is running." glyph="missions" />
          ) : (
            <div className="list">
              {activeMissions.map((mission) => (
                <div key={mission.id} className="list-item">
                  <span className="pulse-dot" />
                  <div className="list-main">
                    <div className="list-title truncate">{mission.goal}</div>
                    <div className="list-sub">
                      {mission.status} · {mission.complexity} · {relativeTime(mission.updated_at)}
                    </div>
                  </div>
                  <button className="btn ghost sm" onClick={() => { void actions.loadMissionDetail(mission.id); actions.setView("plan"); }}>
                    inspect
                  </button>
                </div>
              ))}
            </div>
          )}
        </Card>

        <Card title="Capability report" sub={state.doctor ? `generated ${relativeTime((state.doctor.generated_at ?? Date.now() / 1000))}` : t("common.loading")} flush>
          {Object.keys(capabilities).length === 0 ? (
            <Empty text="Run the doctor to probe this machine." glyph="reports" />
          ) : (
            <div className="list">
              {Object.entries(capabilities).map(([name, capability]) => (
                <div key={name} className="list-item">
                  <Badge tone={capability.state === "ready" ? "ok" : capability.state === "unconfigured" ? "dim" : capability.state === "missing_dependency" ? "critical" : "warn"}>
                    {capability.state === "ready" ? "✓" : capability.state === "unconfigured" ? "·" : capability.state === "missing_dependency" ? "✗" : "~"}
                  </Badge>
                  <div className="list-main">
                    <div className="list-title mono" style={{ fontSize: 12 }}>{name}</div>
                    <div className="list-sub truncate">{capability.detail || capability.hint}</div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>
      </div>

      <div className="grid two">
        <Card title="Activity" sub="Live stream of tool calls, phases and decisions." flush>
          {state.activity.length === 0 ? (
            <Empty text="No activity yet." glyph="command" />
          ) : (
            <div className="list">
              {state.activity.slice(0, 12).map((item) => (
                <div key={item.id} className="list-item">
                  <span className="mono" style={{ width: 58 }}>{relativeTime(item.ts)}</span>
                  <Badge tone={item.ok === undefined ? "dim" : item.ok ? "ok" : "critical"}>
                    {item.kind}
                  </Badge>
                  <div className="list-main">
                    <div className="list-title truncate">{truncate(item.title, 70)}</div>
                    {item.detail && <div className="list-sub truncate">{item.detail}</div>}
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>

        <Card title="Recent missions" flush actions={<button className="btn ghost sm" onClick={() => actions.setView("missions")}>all</button>}>
          {state.missions.length === 0 ? (
            <Empty text="No missions recorded." glyph="missions" />
          ) : (
            <div className="list">
              {state.missions.slice(0, 8).map((mission) => (
                <button
                  key={mission.id}
                  className="list-item"
                  style={{ background: "none", border: 0, width: "100%", textAlign: "start", color: "inherit", cursor: "pointer" }}
                  onClick={() => { void actions.loadMissionDetail(mission.id); actions.setView("missions"); }}
                >
                  <Badge tone={mission.status === "completed" ? "ok" : mission.status === "failed" ? "critical" : "warn"}>
                    {mission.status}
                  </Badge>
                  <div className="list-main">
                    <div className="list-title truncate">{mission.goal}</div>
                    <div className="list-sub">{shortId(mission.id)} · {dateTime(mission.created_at)}</div>
                  </div>
                </button>
              ))}
            </div>
          )}
        </Card>
      </div>

      <Card title="System" sub="Budgets and routing are enforced by the kernel, not by this UI.">
        <div className="grid four">
          <div>
            <div className="label">memory backend</div>
            <div style={{ marginTop: 4 }}><Badge tone="violet">{state.status?.memory?.mode ?? "—"}</Badge></div>
            <div className="hint" style={{ marginTop: 6 }}>{state.status?.memory?.note}</div>
          </div>
          <div>
            <div className="label">providers</div>
            <div className="mono" style={{ marginTop: 6 }}>{state.status?.providers?.join(", ") || "—"}</div>
          </div>
          <div>
            <div className="label">approval threshold</div>
            <div style={{ marginTop: 6 }}><Badge tone={state.policy?.approval_threshold === "high" ? "high" : "medium"}>{state.policy?.approval_threshold ?? "—"}</Badge></div>
          </div>
          <div>
            <div className="label">missions</div>
            <div className="metric-value" style={{ fontSize: 20 }}>{state.status?.active_missions ?? 0} active</div>
            <Bar value={successRate} />
          </div>
        </div>
      </Card>
    </div>
  );
}