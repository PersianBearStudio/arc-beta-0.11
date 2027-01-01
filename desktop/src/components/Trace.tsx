import { Fragment, useState } from "react";
import type { Trace } from "../lib/types";
import { api } from "../lib/api";
import { makeT, type T } from "../lib/i18n";
import { buildTimeline, toolIcon } from "../lib/timeline";
import { Icon } from "./ui";

/** Render a step's real arguments as a single, copy-pasteable line.
 *
 * The point is to show the *actual* call, not a paraphrase. A shell command
 * becomes `$ <command>`; anything else becomes `key=value` pairs. Long values
 * are clipped so one huge edit cannot push the rest of the log off screen.
 */
function renderArgs(args?: Record<string, any>): string {
  if (!args || Object.keys(args).length === 0) return "";
  const clip = (value: any) => {
    const text = typeof value === "string" ? value : JSON.stringify(value);
    return text.length > 600 ? `${text.slice(0, 600)}…` : text;
  };
  if (typeof args.command === "string") {
    const rest = Object.entries(args).filter(([key]) => key !== "command");
    const flags = rest.map(([key, value]) => `${key}=${clip(value)}`).join(" ");
    return `$ ${args.command}${flags ? `    ${flags}` : ""}`;
  }
  return Object.entries(args)
    .map(([key, value]) => `${key}=${clip(value)}`)
    .join("   ");
}

/** Long file payload written by a step, shown as a collapsible code block. */
function codeFromArgs(args?: Record<string, any>): string {
  if (!args) return "";
  for (const key of ["content", "new_string", "patch"]) {
    const value = args[key];
    if (typeof value === "string" && value.trim().length > 160) return value;
  }
  return "";
}

function phaseLabelT(phase: string, t: T): string {
  const key = `phase.${phase}`;
  const label = t(key);
  return label === key ? phase : label;
}

/** Collapsible "what the agent did" block shown above an answer. */
export function TraceView({
  trace,
  live = false,
  defaultOpen = false,
  showReasoning,
  lang,
  onArtifact,
}: {
  trace: Trace | undefined;
  live?: boolean;
  defaultOpen?: boolean;
  showReasoning: boolean;
  lang: "en" | "fa";
  onArtifact?: (artifact: { id?: string; kind: string; label: string; path: string }) => void;
}) {
  const [open, setOpen] = useState(live || defaultOpen);
  const t = makeT(lang);
  if (!trace) return null;

  const steps = trace.steps ?? [];
  const phases = (trace.phases ?? []).filter(Boolean);
  const reasoning = (trace.reasoning ?? []).filter((item) => item.text?.trim());
  const verdict = trace.verdict?.kind;
  const satisfied = verdict === "satisfied";
  const planTasks = (trace.plan?.tasks ?? []) as Array<Record<string, any>>;
  const hasContent =
    steps.length > 0 || phases.length > 0 || Boolean(trace.plan) || reasoning.length > 0;
  if (!hasContent && !live) return null;

  const verdictKey = verdict ? `verdict.${verdict}` : "";
  const verdictText = verdictKey ? t(verdictKey) : "";
  const statusLabel = live
    ? t("trace.working")
    : verdict
      ? verdictText === verdictKey
        ? verdict
        : verdictText
      : t("trace.answered");

  const planDone = planTasks.filter((task) => {
    const match = steps.find((step) => step.title === task.title);
    return match?.status === "done";
  }).length;
  const planPct = planTasks.length ? Math.round((planDone / planTasks.length) * 100) : 0;

  const timeline = buildTimeline(reasoning, steps);
  const visible = showReasoning ? timeline : timeline.filter((item) => item.kind === "step");
  const firstStepIndex = visible.findIndex((item) => item.kind === "step");

  const planCard =
    trace.plan?.rationale || planTasks.length > 0 ? (
      <div className="trace-plan-card">
        {trace.plan?.rationale && <p className="trace-plan-rationale">{trace.plan.rationale}</p>}
        {trace.plan?.success_criteria && (
          <div className="trace-plan-criteria">
            <Icon name="checkCircle" size={13} />
            <span>{trace.plan.success_criteria}</span>
          </div>
        )}
        {planTasks.length > 0 && (
          <>
            <div className="trace-plan-progress" aria-hidden="true">
              <i style={{ width: `${planPct}%` }} />
            </div>
            <ol className="trace-plan-tasks">
              {planTasks.map((task: any, index: number) => {
                const match = steps.find((step) => step.title === task.title);
                const status = match?.status ?? "pending";
                return (
                  <li key={index} className={`trace-plan-task ${status}`}>
                    <span className="trace-plan-glyph" aria-hidden="true">
                      {status === "done" ? (
                        <Icon name="check" size={12} />
                      ) : status === "failed" ? (
                        <Icon name="close" size={12} />
                      ) : status === "running" ? (
                        <span className="think-step-spin" />
                      ) : (
                        <Icon name={toolIcon(task.tool)} size={12} />
                      )}
                    </span>
                    <span className="trace-plan-title">{task.title || task.tool || "…"}</span>
                    {task.tool && <code>{task.tool}</code>}
                  </li>
                );
              })}
            </ol>
          </>
        )}
      </div>
    ) : null;

  return (
    <details
      className={`trace ${live ? "live" : ""}`}
      open={live || open}
      onToggle={(event) => setOpen((event.currentTarget as HTMLDetailsElement).open)}
    >
      <summary className="trace-head">
        <span
          className={`trace-orb ${live ? "live" : satisfied ? "ok" : verdict ? "bad" : ""}`}
          aria-hidden="true"
        >
          <i />
        </span>
        <span className="trace-status">{statusLabel}</span>
        {steps.length > 0 && (
          <span className="trace-dots" aria-hidden="true">
            {steps.slice(0, 8).map((step, index) => (
              <i key={step.id ?? `${index}`} className={`trace-dot ${step.status}`} />
            ))}
            {steps.length > 8 && <em>+{steps.length - 8}</em>}
          </span>
        )}
        <span className="trace-stats">
          {steps.length > 0 && (
            <span className="trace-stat">
              <Icon name="layers" size={12} />
              {steps.length} {t("trace.steps")}
            </span>
          )}
          {trace.duration_s ? (
            <span className="trace-stat">
              <Icon name="clock" size={12} />
              {trace.duration_s.toFixed(1)}s
            </span>
          ) : null}
          {trace.usage?.out ? (
            <span className="trace-stat">
              <Icon name="zap" size={12} />
              {trace.usage.out} {t("trace.tokens")}
            </span>
          ) : null}
        </span>
        <span className="trace-caret" aria-hidden="true">
          <Icon name="chevron" size={14} />
        </span>
      </summary>

      <div className="trace-body">
        {visible.length > 0 && (
          <div className="trace-flow">
            {visible.map((item, position) => {
              if (item.kind === "thought") {
                return (
                  <div key={item.key} className="trace-thought">
                    <span className="trace-reasoning-phase">{phaseLabelT(item.entry.phase, t)}</span>
                    <p>{item.entry.text}</p>
                  </div>
                );
              }
              const step = item.step;
              return (
                <Fragment key={item.key}>
                  {position === firstStepIndex && planCard}
                  <div className="trace-step" data-status={step.status}>
                    <span className="trace-step-node" aria-hidden="true">
                      {step.status === "done" ? (
                        <Icon name="check" size={12} />
                      ) : step.status === "failed" ? (
                        <Icon name="close" size={12} />
                      ) : step.status === "running" ? (
                        <span className="think-step-spin" />
                      ) : (
                        <Icon name={toolIcon(step.tool)} size={12} />
                      )}
                    </span>
                    <div className="trace-step-main">
                      <div className="trace-step-title">
                        <span>{step.title}</span>
                        {step.tool && <code>{step.tool}</code>}
                        {step.status === "running" && <span className="trace-meta">{t("trace.running")}</span>}
                        {step.duration_ms ? (
                          <span className="trace-meta">{Math.round(step.duration_ms)}ms</span>
                        ) : null}
                        {step.attempts && step.attempts > 1 ? (
                          <span className="trace-meta">{step.attempts}×</span>
                        ) : null}
                      </div>
                      {step.description && step.description !== step.title && (
                        <div className="trace-step-desc">{step.description}</div>
                      )}
                      {renderArgs(step.args) && (
                        <div className="trace-step-args">{renderArgs(step.args)}</div>
                      )}
                      {codeFromArgs(step.args) && (
                        <details className="trace-step-code-wrap">
                          <summary>{lang === "fa" ? "نمایش کد نوشته‌شده" : "Show the written code"}</summary>
                          <pre className="trace-step-code">{codeFromArgs(step.args)}</pre>
                        </details>
                      )}
                      {step.error && <div className="trace-step-error">{step.error}</div>}
                      {!step.error && step.result && (
                        <div className="trace-step-result">{step.result}</div>
                      )}
                      {(step.artifacts ?? []).length > 0 && (
                        <div className="trace-step-artifacts">
                          {(step.artifacts ?? []).map((artifact, index) => (
                            <button
                              key={`${artifact.id ?? artifact.path}-${index}`}
                              className="trace-artifact-thumb"
                              title={artifact.label || artifact.path}
                              onClick={() => onArtifact?.(artifact)}
                            >
                              {artifact.id ? (
                                <img
                                  src={api.artifactUrl(artifact.id, true)}
                                  alt={artifact.label || "image"}
                                  loading="lazy"
                                />
                              ) : (
                                <span>{artifact.label}</span>
                              )}
                            </button>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>
                </Fragment>
              );
            })}
            {firstStepIndex === -1 && planCard}
          </div>
        )}

        {phases.length > 0 && (
          <div className="trace-phases">
            {phases.map((phase) => (
              <span key={phase} className="trace-phase">
                {phaseLabelT(phase, t)}
              </span>
            ))}
          </div>
        )}

        {trace.verdict?.reason && (
          <div className={`trace-verdict ${satisfied ? "ok" : verdict ? "bad" : ""}`}>
            <span className="trace-verdict-icon" aria-hidden="true">
              <Icon name={satisfied ? "checkCircle" : "alert"} size={15} />
            </span>
            <div>
              <div className="trace-verdict-label">
                {t("trace.verdict")} · {satisfied ? t("trace.verdictOk") : t("trace.verdictBad")}
              </div>
              <div className="trace-verdict-text">{trace.verdict.reason}</div>
            </div>
          </div>
        )}

        {trace.artifacts && trace.artifacts.length > 0 && (
          <section className="trace-section">
            <div className="trace-label">
              <Icon name="image" size={12} />
              {t("trace.artifacts")}
            </div>
            <div className="trace-artifacts">
              {trace.artifacts.map((artifact, index) => {
                const visual = artifact.kind === "screenshot" || artifact.kind === "image";
                if (visual && artifact.id) {
                  return (
                    <button
                      key={index}
                      className="trace-artifact-thumb"
                      title={artifact.label || artifact.path}
                      onClick={() => onArtifact?.(artifact)}
                    >
                      <img src={api.artifactUrl(artifact.id, true)} alt={artifact.label || "image"} loading="lazy" />
                      {artifact.label && <span>{artifact.label}</span>}
                    </button>
                  );
                }
                return onArtifact && artifact.id ? (
                  <button
                    key={index}
                    className="artifact-chip clickable"
                    title={artifact.path}
                    onClick={() => onArtifact(artifact)}
                  >
                    <Icon name={visual ? "image" : "file"} size={12} />
                    {artifact.label}
                  </button>
                ) : (
                  <span key={index} className="artifact-chip" title={artifact.path}>
                    <Icon name={visual ? "image" : "file"} size={12} />
                    {artifact.label}
                  </span>
                );
              })}
            </div>
          </section>
        )}

        {trace.model && (
          <div className="trace-model-line">
            <Icon name="cpu" size={12} />
            {trace.model}
          </div>
        )}
      </div>
    </details>
  );
}
