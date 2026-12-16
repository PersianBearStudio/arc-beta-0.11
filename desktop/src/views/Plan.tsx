import { Badge, Card, Empty, Icon, PhaseStrip } from "../components/ui";
import { actions, useStore } from "../lib/store";
import { makeT } from "../lib/i18n";
import { shortId, truncate } from "../lib/format";

const PHASES = ["observe", "understand", "plan", "execute", "verify", "learn"];

export function PlanView() {
  const state = useStore();
  const t = makeT(state.lang);

  const mission = state.missionDetail?.mission;
  const steps = state.missionDetail?.steps ?? [];
  const plan = (state.plan as any) ?? mission?.plan ?? null;
  const tasks: any[] = Array.isArray(plan?.tasks) ? plan.tasks : steps;

  return (
    <div className="view">
      <Card
        title="Phase trace"
        sub="The kernel's six-phase loop for the current mission."
        actions={
          <button className="btn ghost sm" onClick={() => actions.setView("missions")}>
            choose mission
          </button>
        }
      >
        <PhaseStrip phases={PHASES} trace={state.phaseTrace.length ? state.phaseTrace : mission ? [mission.phase] : []} />
        <div className="row" style={{ marginTop: 12 }}>
          {mission ? (
            <>
              <Badge tone={mission.status === "completed" ? "ok" : mission.status === "failed" ? "critical" : "warn"}>
                {mission.status}
              </Badge>
              <span className="mono">{shortId(mission.id)}</span>
              <span className="hint truncate">{mission.goal}</span>
            </>
          ) : (
            <span className="hint">{t("mission.none")}</span>
          )}
        </div>
      </Card>

      <div className="grid two">
        <Card title="Rationale" sub="Why the planner chose this shape.">
          {plan?.rationale ? (
            <p style={{ margin: 0, fontSize: 13, color: "var(--ink-2)", lineHeight: 1.7 }}>{plan.rationale}</p>
          ) : (
            <Empty text="No rationale recorded for this plan." glyph="brain" />
          )}
        </Card>
        <Card title={t("mission.criteria")} sub="What verification holds the mission to.">
          {plan?.success_criteria ? (
            <p style={{ margin: 0, fontSize: 13, color: "var(--ink-2)", lineHeight: 1.7 }}>{plan.success_criteria}</p>
          ) : (
            <Empty text="No explicit criteria were declared." glyph="check" />
          )}
        </Card>
      </div>

      <Card title="Task graph" sub={`${tasks.length} node(s) · dependencies are shown as anchors`} flush>
        <div className="card-body">
          {tasks.length === 0 ? (
            <Empty text="No plan yet. Give the agent a mission to see its reasoning." glyph="plan" />
          ) : (
            <div className="timeline">
              {tasks.map((task, index) => {
                const status = task.status ?? "planned";
                const deps: number[] = Array.isArray(task.depends_on) ? task.depends_on : [];
                return (
                  <div key={task.id ?? index} className="step" data-status={status === "done" ? "done" : status === "failed" ? "failed" : status === "running" ? "running" : ""}>
                    <div className="step-dot">{status === "done" ? "✓" : status === "failed" ? "!" : index + 1}</div>
                    <div>
                      <div className="row" style={{ gap: 8 }}>
                        <span className="step-title">{task.title}</span>
                        {task.tool ? <span className="step-tool">{String(task.tool)}</span> : <Badge tone="violet">reasoning</Badge>}
                        {deps.length > 0 && <Badge tone="dim">after {deps.map((dep) => dep + 1).join(", ")}</Badge>}
                        <Badge tone={status === "done" ? "ok" : status === "failed" ? "critical" : "dim"}>{status}</Badge>
                      </div>
                      {task.description && <div className="step-desc">{task.description}</div>}
                      {task.acceptance && <div className="step-desc">✓ {task.acceptance}</div>}
                      {task.args && Object.keys(task.args).length > 0 && (
                        <div className="step-result">{truncate(JSON.stringify(task.args, null, 2), 400)}</div>
                      )}
                      {task.result && <div className="step-result">{truncate(String(task.result), 500)}</div>}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </Card>

      <Card title="Observations" sub="What the agent actually saw before planning." flush>
        {(state.missionDetail?.observations ?? []).length === 0 ? (
          <Empty text="No observations recorded." glyph="search" />
        ) : (
          <div className="list">
            {(state.missionDetail?.observations ?? []).map((observation: any) => (
              <div key={observation.id} className="list-item">
                <Badge tone="dim">{observation.kind}</Badge>
                <div className="list-main">
                  <div className="list-title truncate">{observation.summary}</div>
                </div>
                <Icon name="search" size={14} />
              </div>
            ))}
          </div>
        )}
      </Card>
    </div>
  );
}