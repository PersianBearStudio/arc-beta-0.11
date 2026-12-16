import { useEffect } from "react";
import { Badge, Card, Empty, Icon } from "../components/ui";
import { actions, useStore } from "../lib/store";
import { makeT } from "../lib/i18n";
import { dateTime, duration, money, shortId, truncate } from "../lib/format";

export function MissionsView() {
  const state = useStore();
  const t = makeT(state.lang);

  useEffect(() => {
    if (!state.selectedMissionId && state.missions.length > 0) {
      void actions.loadMissionDetail(state.missions[0].id, true);
    }
  }, [state.missions.length, state.selectedMissionId]);

  const detail = state.missionDetail;
  const mission = detail?.mission;

  return (
    <div className="view">
      <div className="grid" style={{ gridTemplateColumns: "minmax(280px, 0.85fr) minmax(0, 1.35fr)", alignItems: "start" }}>
        <Card title={t("nav.missions")} sub={`${state.missions.length} recorded`} flush>
          <div className="list" style={{ maxHeight: "68vh", overflowY: "auto" }}>
            {state.missions.length === 0 && <Empty text="No missions yet." glyph="missions" />}
            {state.missions.map((item) => (
              <button
                key={item.id}
                className="list-item"
                style={{
                  width: "100%",
                  textAlign: "start",
                  background: state.selectedMissionId === item.id ? "rgba(46,230,214,0.06)" : "none",
                  border: 0,
                  borderBottom: "1px solid rgba(140,232,226,0.055)",
                  color: "inherit",
                  cursor: "pointer",
                }}
                onClick={() => void actions.loadMissionDetail(item.id)}
              >
                <Badge tone={item.status === "completed" ? "ok" : item.status === "failed" ? "critical" : "warn"}>{item.status}</Badge>
                <div className="list-main">
                  <div className="list-title truncate">{item.goal}</div>
                  <div className="list-sub">
                    {shortId(item.id)} · {item.complexity} · {dateTime(item.created_at)}
                  </div>
                </div>
                {item.id in { [state.selectedMissionId ?? ""]: 1 } && <Icon name="check" size={14} />}
              </button>
            ))}
          </div>
        </Card>

        <div className="grid" style={{ gap: 16 }}>
          {!mission ? (
            <Card>
              <Empty text={t("mission.none")} glyph="missions" />
            </Card>
          ) : (
            <>
              <Card
                title={truncate(mission.goal, 90)}
                sub={`${shortId(mission.id)} · ${mission.kind} · ${mission.complexity}`}
                actions={
                  <div className="row">
                    {detail?.cancellable && (
                      <button className="btn sm danger" onClick={() => void actions.cancelMission(mission.id)}>
                        {t("action.stop")}
                      </button>
                    )}
                    {["running", "paused", "planning", "awaiting_approval"].includes(mission.status) && (
                      <button className="btn sm" onClick={() => void actions.resumeMission(mission.id)}>
                        {t("action.resume")}
                      </button>
                    )}
                    <button className="btn sm ghost" onClick={() => void actions.deleteMission(mission.id)}>
                      <Icon name="trash" size={13} />
                    </button>
                  </div>
                }
              >
                <div className="grid four" style={{ marginBottom: 12 }}>
                  <div>
                    <div className="label">status</div>
                    <div style={{ marginTop: 4 }}>
                      <Badge tone={mission.status === "completed" ? "ok" : mission.status === "failed" ? "critical" : "warn"}>
                        {mission.status}
                      </Badge>
                    </div>
                  </div>
                  <div>
                    <div className="label">steps done</div>
                    <div className="metric-value" style={{ fontSize: 18 }}>{detail?.progress?.done ?? 0}/{detail?.steps.length ?? 0}</div>
                  </div>
                  <div>
                    <div className="label">cost</div>
                    <div className="metric-value" style={{ fontSize: 18 }}>{money(mission.cost_usd)}</div>
                  </div>
                  <div>
                    <div className="label">duration</div>
                    <div className="metric-value" style={{ fontSize: 18 }}>
                      {mission.started_at && mission.finished_at ? duration(mission.finished_at - mission.started_at) : "—"}
                    </div>
                  </div>
                </div>

                {mission.rationale && (
                  <div style={{ marginBottom: 10 }}>
                    <div className="label">{t("mission.rationale")}</div>
                    <div style={{ fontSize: 12.5, color: "var(--ink-2)" }}>{mission.rationale}</div>
                  </div>
                )}
                {mission.error && (
                  <div className="step-result" style={{ borderColor: "rgba(251,92,125,0.35)", color: "#ffc2cf" }}>
                    {mission.error}
                  </div>
                )}
              </Card>

              <Card title={t("mission.steps")} sub={`${detail?.steps.length ?? 0} tasks · ${t("mission.progress")} ${JSON.stringify(detail?.progress ?? {})}`} flush>
                <div className="card-body">
                  <div className="timeline">
                    {(detail?.steps ?? []).map((step, index) => (
                      <div key={step.id} className="step" data-status={step.status}>
                        <div className="step-dot">{step.status === "done" ? "✓" : step.status === "failed" ? "!" : index + 1}</div>
                        <div>
                          <div className="row" style={{ gap: 8 }}>
                            <span className="step-title">{step.title}</span>
                            {step.tool && <span className="step-tool">{step.tool}</span>}
                            <Badge tone={step.status === "done" ? "ok" : step.status === "failed" ? "critical" : "dim"}>{step.status}</Badge>
                            {step.attempts > 1 && <Badge tone="warn">{step.attempts} attempts</Badge>}
                          </div>
                          {step.description && <div className="step-desc">{step.description}</div>}
                          {step.acceptance && <div className="step-desc">acceptance: {step.acceptance}</div>}
                          {step.result && <div className="step-result">{step.result}</div>}
                          {step.error && (
                            <div className="step-result" style={{ borderColor: "rgba(251,92,125,0.3)", color: "#ffc2cf" }}>
                              {step.error}
                            </div>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              </Card>
            </>
          )}
        </div>
      </div>
    </div>
  );
}