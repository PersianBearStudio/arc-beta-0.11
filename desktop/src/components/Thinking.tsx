import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import type { Trace } from "../lib/types";
import { api } from "../lib/api";
import { buildTimeline, fmtMs, phaseLabel, previewResult, toolIcon } from "../lib/timeline";
import { Icon } from "./ui";

/**
 * The live "thinking" panel.
 *
 * Deliberately has no fixed pipeline. The old version drew seven stage pills —
 * observe, understand, plan, execute, verify, learn, answer — which was a lie: the
 * agent decides what to do at runtime and skips whole stages constantly, so the
 * rail showed "steps" that never happened and hid ones that did.
 *
 * This shows only what the agent actually did, in the order it did it:
 *   · an animated core that says "alive" at a glance,
 *   · the verbatim reasoning stream of every phase (understand, plan, decide,
 *     verify, answer) — nothing hidden,
 *   · each thought placed right above the step it produced,
 *   · the plan the model wrote, with every task's live status,
 *   · the real tool calls, with results and artifacts inline.
 */

/** Types text out at a readable pace even when it arrives in bursts. */
function Stream({ text }: { text: string }) {
  const [shown, setShown] = useState(text.length);
  const targetRef = useRef(text.length);
  const shownRef = useRef(shown);
  targetRef.current = text.length;
  shownRef.current = shown;

  useEffect(() => {
    let raf = 0;
    const tick = () => {
      const target = targetRef.current;
      const current = shownRef.current;
      if (current < target) {
        const backlog = target - current;
        const step = Math.max(2, Math.ceil(backlog / 6));
        const next = Math.min(target, current + step);
        shownRef.current = next;
        setShown(next);
      }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, []);

  return (
    <p className="think-stream-text">
      {text.slice(0, Math.min(shown, text.length))}
      <span className="think-caret" aria-hidden="true" />
    </p>
  );
}

/** What the agent is doing *right now*, from its own state — not from a script. */
function headline(trace: Trace, lang: "en" | "fa"): string {
  const fa = lang === "fa";
  const running = (trace.steps ?? []).find((step) => step.status === "running");
  if (running?.title) return running.title;
  const phases = (trace.phases ?? []).filter(Boolean);
  const phase = phases[phases.length - 1];
  if (phase === "plan") return fa ? "در حال برنامه‌ریزی" : "Planning the steps";
  if (phase === "understand") return fa ? "در حال درک درخواست" : "Understanding the request";
  if (phase === "verify") return fa ? "در حال بررسی نتیجه" : "Verifying the result";
  if (phase === "answer") return fa ? "در حال نوشتن پاسخ" : "Writing the answer";
  if (trace.plan?.rationale || (trace.plan?.tasks ?? []).length > 0) {
    return fa ? "در حال اجرای نقشه" : "Executing the plan";
  }
  if ((trace.reasoning ?? []).some((item) => item.text?.trim())) {
    return fa ? "در حال اندیشیدن" : "Thinking it through";
  }
  return fa ? "در حال بررسی" : "Working on it";
}

export function Thinking({
  trace,
  elapsed,
  lang,
  onArtifact,
}: {
  trace: Trace;
  elapsed: number;
  lang: "en" | "fa";
  onArtifact?: (artifact: { id?: string; kind: string; label: string; path: string }) => void;
}) {
  const fa = lang === "fa";
  const steps = trace.steps ?? [];
  const planTasks = (trace.plan?.tasks ?? []) as Array<Record<string, any>>;
  const done = steps.filter((step) => step.status === "done").length;
  const failed = steps.filter((step) => step.status === "failed").length;

  const reasoningEntries = useMemo(
    () => (trace.reasoning ?? []).filter((item) => item.text && item.text.trim()),
    [trace.reasoning],
  );
  const timeline = useMemo(() => buildTimeline(reasoningEntries, steps), [reasoningEntries, steps]);
  const reasoningLength = reasoningEntries.reduce((total, item) => total + item.text.length, 0);
  const flowRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const node = flowRef.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [reasoningLength, steps.length]);

  const planDone = planTasks.filter((task) => {
    const match = steps.find((step) => step.title === task.title);
    return match?.status === "done";
  }).length;
  const planPct = planTasks.length ? Math.round((planDone / planTasks.length) * 100) : 0;
  const phases = (trace.phases ?? []).filter(Boolean);
  const currentPhase = phases[phases.length - 1];
  const firstStepIndex = timeline.findIndex((item) => item.kind === "step");

  const looseArtifacts = (trace.artifacts ?? []).filter(
    (artifact) =>
      !steps.some((step) =>
        (step.artifacts ?? []).some(
          (item) => (item.id && item.id === artifact.id) || item.path === artifact.path,
        ),
      ),
  );

  const planCard =
    planTasks.length > 0 ? (
      <div className="think-plan">
        <div className="think-plan-head">
          <span className="think-plan-label">
            <Icon name="plan" size={13} />
            {fa ? "نقشه‌ی کار" : "Plan"}
          </span>
          <span className="think-plan-count">
            {planDone}/{planTasks.length}
          </span>
        </div>
        <div className="think-progress" aria-hidden="true">
          <i style={{ width: `${planPct}%` }} />
        </div>
        {trace.plan?.rationale && <p className="think-plan-rationale">{trace.plan.rationale}</p>}
        <ol className="think-steps">
          {planTasks.map((task, index) => {
            const match = steps.find((step) => step.title === task.title);
            const status = match?.status ?? "pending";
            return (
              <li key={`${task.title}-${index}`} className={`think-step ${status}`}>
                <span className="think-step-node" aria-hidden="true">
                  {status === "done" ? (
                    <Icon name="check" size={13} />
                  ) : status === "failed" ? (
                    <Icon name="close" size={13} />
                  ) : status === "running" ? (
                    <span className="think-step-spin" />
                  ) : (
                    <Icon name={toolIcon(task.tool)} size={13} />
                  )}
                </span>
                <div className="think-step-main">
                  <div className="think-step-line">
                    <span className="think-step-title">{task.title || task.tool || "…"}</span>
                    {task.tool && <code>{task.tool}</code>}
                  </div>
                </div>
              </li>
            );
          })}
        </ol>
      </div>
    ) : null;

  return (
    <div className="thinking" role="status" aria-live="polite">
      <div className="think-shimmer" aria-hidden="true" />

      <div className="think-head">
        <span className="think-orb" aria-hidden="true">
          <i />
          <i />
          <i />
        </span>

        <span
          className={`think-activity ${timeline.length === 0 ? "waiting" : ""}`}
          key={headline(trace, lang)}
        >
          {headline(trace, lang)}
        </span>

        {phases.length > 0 && (
          <span className="think-phases">
            {phases.map((phase) => (
              <span key={phase} className={`think-phase ${phase === currentPhase ? "on" : ""}`}>
                {phaseLabel(phase, fa)}
              </span>
            ))}
          </span>
        )}

        <span className="think-fill" />

        {steps.length > 0 && (
          <span className="think-count" title={fa ? "ابزارهای اجراشده" : "tools run"}>
            {done > 0 ? `${done}/${steps.length}` : steps.length}
            {failed > 0 && <b className="think-failed"> · {failed}!</b>}
          </span>
        )}
        {elapsed > 0 && (
          <span className="think-elapsed">
            <Icon name="clock" size={12} />
            {elapsed}s
          </span>
        )}
      </div>

      <div className="think-flow" ref={flowRef}>
        {timeline.length === 0 && (
          <div className="think-waiting">
            <span className="think-waiting-dots" aria-hidden="true">
              <i />
              <i />
              <i />
            </span>
            <span>{fa ? "مدل در حال فکر کردن است…" : "The model is thinking…"}</span>
            <span className="think-waiting-bar" aria-hidden="true" />
          </div>
        )}
        {timeline.map((item, position) => {
          if (item.kind === "thought") {
            const live = position === timeline.length - 1;
            return (
              <div key={item.key} className={`think-thought ${live ? "live" : ""}`}>
                <span className="think-thought-phase">{phaseLabel(item.entry.phase, fa)}</span>
                {live ? (
                  <Stream text={item.entry.text} />
                ) : (
                  <p className="think-stream-text">{item.entry.text}</p>
                )}
              </div>
            );
          }
          const step = item.step;
          const status = step.status || "pending";
          return (
            <Fragment key={item.key}>
              {position === firstStepIndex && planCard}
              <div className={`think-step ${status}`}>
                <span className="think-step-node" aria-hidden="true">
                  {status === "done" ? (
                    <Icon name="check" size={13} />
                  ) : status === "failed" ? (
                    <Icon name="close" size={13} />
                  ) : status === "running" ? (
                    <span className="think-step-spin" />
                  ) : (
                    <Icon name={toolIcon(step.tool)} size={13} />
                  )}
                </span>
                <div className="think-step-main">
                  <div className="think-step-line">
                    <span className="think-step-title">{step.title || step.tool}</span>
                    {step.tool && <code>{step.tool}</code>}
                    {step.duration_ms ? <span className="think-step-ms">{fmtMs(step.duration_ms)}</span> : null}
                  </div>
                  {step.error ? (
                    <div className="think-step-result bad">{step.error}</div>
                  ) : step.result ? (
                    <div className="think-step-result">{previewResult(step.result)}</div>
                  ) : null}
                  {(step.artifacts ?? []).length > 0 && (
                    <div className="think-step-artifacts">
                      {(step.artifacts ?? []).map((artifact, index) => (
                        <button
                          key={`${artifact.id ?? artifact.path}-${index}`}
                          className="think-artifact"
                          onClick={() => onArtifact?.(artifact)}
                          title={artifact.label || artifact.path}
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

      {looseArtifacts.length > 0 && (
        <div className="think-artifacts">
          {looseArtifacts.map((artifact, index) => (
            <button
              key={`${artifact.id ?? artifact.path}-${index}`}
              className="think-artifact"
              onClick={() => onArtifact?.(artifact)}
              title={artifact.label || artifact.path}
            >
              {artifact.id ? (
                <img src={api.artifactUrl(artifact.id, true)} alt={artifact.label || "image"} loading="lazy" />
              ) : (
                <span>{artifact.label}</span>
              )}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
