import { useState } from "react";
import type { Trace } from "../lib/types";
import { makeT } from "../lib/i18n";

/** Render a step's real arguments as a single, copy-pasteable line.
 *
 * "مو به مو": the point is to show the *actual* call, not a paraphrase. A shell
 * command becomes `$ <command>`; anything else becomes `key=value` pairs. Long
 * values are clipped so one huge edit cannot push the rest of the log off screen.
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

/** Collapsible "what the agent did" block shown under an answer. */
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
  const hasContent =
    steps.length > 0 || phases.length > 0 || Boolean(trace.plan) || reasoning.length > 0;
  if (!hasContent && !live) return null;

  const statusLabel = live
    ? t("trace.working")
    : satisfied
      ? t("trace.done")
      : verdict
        ? verdict
        : t("trace.answered");

  return (
    <details
      className="trace"
      open={live || open}
      onToggle={(event) => setOpen((event.currentTarget as HTMLDetailsElement).open)}
    >
      <summary className="trace-head">
        <span className={`trace-dot ${live ? "live" : satisfied ? "ok" : verdict ? "bad" : ""}`} />
        <span className="trace-status">{statusLabel}</span>
        {steps.length > 0 && <span className="trace-meta">{steps.length} {t("trace.steps")}</span>}
        {trace.duration_s ? <span className="trace-meta">{trace.duration_s.toFixed(1)}s</span> : null}
        {trace.usage?.out ? (
          <span className="trace-meta">{trace.usage.out} {t("trace.tokens")}</span>
        ) : null}
        <span className="trace-caret" aria-hidden="true">
          ▾
        </span>
      </summary>

      <div className="trace-body">
        {showReasoning && reasoning.length > 0 && (
          <div className="trace-block">
            <div className="trace-label">{t("trace.reasoning")}</div>
            {reasoning.map((item, index) => (
              <div key={index} className="trace-reasoning">
                {item.text}
              </div>
            ))}
          </div>
        )}

        {trace.plan?.rationale && (
          <div className="trace-block">
            <div className="trace-label">{t("trace.plan")}</div>
            <div className="trace-text">{trace.plan.rationale}</div>
            {trace.plan.success_criteria && (
              <div className="trace-text dim">✓ {trace.plan.success_criteria}</div>
            )}
          </div>
        )}

        {phases.length > 0 && (
          <div className="trace-phases">
            {phases.map((phase) => (
              <span key={phase} className="trace-phase">
                {phase}
              </span>
            ))}
          </div>
        )}

        {steps.length > 0 && (
          <div className="trace-steps">
            {steps.map((step, index) => (
              <div key={`${step.title}-${index}`} className="trace-step" data-status={step.status}>
                <span className="trace-step-icon">
                  {step.status === "done" ? "✓" : step.status === "failed" ? "!" : step.status === "running" ? "›" : "·"}
                </span>
                <div className="trace-step-main">
                  <div className="trace-step-title">
                    {step.title}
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
                  {step.error && <div className="trace-step-error">{step.error}</div>}
                  {!step.error && step.result && (
                    <div className="trace-step-result">{step.result}</div>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}

        {trace.verdict?.reason && (
          <div className="trace-block">
            <div className="trace-label">{t("trace.verdict")}</div>
            <div className="trace-text">{trace.verdict.reason}</div>
          </div>
        )}

        {trace.artifacts && trace.artifacts.length > 0 && (
          <div className="trace-block">
            <div className="trace-label">{t("trace.artifacts")}</div>
            <div className="trace-artifacts">
              {trace.artifacts.map((artifact, index) =>
                onArtifact && artifact.id ? (
                  <button
                    key={index}
                    className="artifact-chip clickable"
                    title={artifact.path}
                    onClick={() => onArtifact(artifact)}
                  >
                    {artifact.kind === "screenshot" ? "🖼" : "📄"} {artifact.label}
                  </button>
                ) : (
                  <span key={index} className="artifact-chip" title={artifact.path}>
                    {artifact.kind === "screenshot" ? "🖼" : "📄"} {artifact.label}
                  </span>
                ),
              )}
            </div>
          </div>
        )}

        {trace.model && <div className="trace-model-line">{trace.model}</div>}
      </div>
    </details>
  );
}