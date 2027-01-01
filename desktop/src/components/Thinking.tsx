import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import type { LiveStatus, Trace } from "../lib/types";
import { api } from "../lib/api";
import { buildTimeline, fmtMs, phaseLabel, previewResult, toolIcon } from "../lib/timeline";
import { liveArgView } from "../lib/streamArgs";
import { Icon } from "./ui";

/**
 * The live "thinking" panel.
 *
 * Shows only what the agent actually did, in the order it did it — plus, while
 * it is waiting on the model, the real stage it is in (sent by the core's
 * `agent.status` events): connecting, sending the tools, waiting for the first
 * token, thinking, preparing a tool call, writing the answer, or falling back
 * to the next model. Nothing is faked: every label comes from an event or the
 * trace itself.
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

/** The code/command a running tool is writing, shown as it streams in. */
function LiveCode({ raw, tool, fa }: { raw: string; tool: string; fa: boolean }) {
  const view = useMemo(() => liveArgView(raw, tool), [raw, tool]);
  const codeRef = useRef<HTMLPreElement>(null);
  useEffect(() => {
    const node = codeRef.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [view.text]);
  const lines = view.text ? view.text.split("\n").length : 0;
  const chars = view.text.length;
  const tail = view.text.length > 6000 ? `…\n${view.text.slice(-6000)}` : view.text;
  const label =
    view.kind === "command"
      ? fa ? "در حال نوشتن دستور" : "Writing the command"
      : view.kind === "code"
        ? fa ? "در حال نوشتن کد" : "Writing code"
        : fa ? "در حال نوشتن" : "Writing";
  return (
    <div className="think-step-live">
      <div className="think-step-live-head">
        <span className="think-step-live-label">
          {label}
          {view.path ? ` · ${view.path}` : ""}
        </span>
        <span className="think-step-live-count">
          {chars.toLocaleString(fa ? "fa-IR" : "en-US")} {fa ? "کاراکتر" : "chars"} · {lines} {fa ? "خط" : "lines"}
        </span>
      </div>
      <pre ref={codeRef} className="think-step-code">
        {tail || "…"}
        <span className="think-caret" aria-hidden="true" />
      </pre>
    </div>
  );
}

type Tone = "prep" | "connect" | "wait" | "think" | "tool" | "write" | "warn" | "error";

interface StageInfo {
  key: string;
  tone: Tone;
  label: string;
  detail: string;
}

interface JourneyStep {
  key: string;
  label: string;
  state: "done" | "active" | "pending";
}

function prettyModel(value?: string | null): string {
  const raw = String(value ?? "").trim();
  if (!raw) return "";
  const parts = raw.split("/").filter(Boolean);
  const name = parts.length > 1 ? parts[parts.length - 1] : parts[0] ?? "";
  return name.length > 36 ? `${name.slice(0, 34)}…` : name;
}

function clip(value: unknown, limit = 120): string {
  const text = String(value ?? "").replace(/\s+/g, " ").trim();
  return text.length > limit ? `${text.slice(0, limit)}…` : text;
}

/** The agent's real, current activity: core status events first, then the trace itself. */
function deriveStage(
  trace: Trace,
  status: LiveStatus | null | undefined,
  streaming: boolean,
  fa: boolean,
): StageInfo {
  const steps = trace.steps ?? [];
  const running = [...steps].reverse().find((step) => step.status === "running");
  const phases = (trace.phases ?? []).filter(Boolean);
  const lastPhase = phases[phases.length - 1];
  const hasReasoning = (trace.reasoning ?? []).some((item) => item.text?.trim());
  const stage = String(status?.stage || "");
  const tool = status?.tool || running?.tool || "";
  const tools = typeof status?.tools === "number" && status.tools > 0 ? status.tools : 0;

  if (stage === "error") {
    return {
      key: "error",
      tone: "error",
      label: fa ? "خطای مدل" : "Model error",
      detail: clip(status?.error) || (fa ? "ارتباط با مدل ناموفق بود" : "The model call failed"),
    };
  }
  if (stage === "fallback") {
    const from = prettyModel(status?.from);
    const to = prettyModel(status?.to);
    return {
      key: "fallback",
      tone: "warn",
      label: fa ? "امتحان مدل بعدی" : "Trying the next model",
      detail: `${from || "?"} → ${to || "?"}`,
    };
  }
  if (stage === "retrying") {
    return {
      key: "retrying",
      tone: "warn",
      label: fa ? "تلاش دوباره" : "Retrying",
      detail: `${fa ? "تلاش" : "attempt"} ${status?.attempt ?? 2}${status?.detail ? ` · ${clip(status.detail, 80)}` : ""}`,
    };
  }
  if (stage === "continuing") {
    const outputLimit = String(status?.reason || "") === "output_limit";
    return {
      key: "continuing",
      tone: "warn",
      label: fa
        ? outputLimit
          ? "ادامه‌ی پاسخ پس از سقف توکن"
          : "ادامه‌ی پاسخ"
        : outputLimit
          ? "Continuing after the output limit"
          : "Continuing the response",
      detail: fa
        ? outputLimit
          ? "پاسخ به سقف توکن خورد؛ مدل ادامه می‌دهد…"
          : "مدل پاسخ قابل‌مشاهده‌ای نداد؛ دوباره ادامه می‌دهد…"
        : outputLimit
          ? "The answer hit the output token limit — continuing…"
          : "The model produced no visible output — continuing…",
    };
  }
  if (running) {
    const title = clip(running.title || running.tool || "", 70);
    return {
      key: "tool",
      tone: "tool",
      label: fa ? "در حال اجرای ابزار" : "Running a tool",
      detail: running.tool ? `${title} · ${running.tool}` : title,
    };
  }
  if (stage === "tool_call") {
    return {
      key: "tool_call",
      tone: "tool",
      label: fa ? "آماده‌سازی ابزار" : "Preparing a tool call",
      detail: tool
        ? `${fa ? "ابزار" : "tool"}: ${tool}`
        : fa
          ? "مدل در حال انتخاب ابزار است…"
          : "The model is choosing a tool…",
    };
  }
  if (stage === "writing" || streaming) {
    return {
      key: "writing",
      tone: "write",
      label: fa ? "در حال نوشتن پاسخ" : "Writing the answer",
      detail: fa ? "پاسخ در حال استریم است…" : "Streaming the answer…",
    };
  }
  if (stage === "thinking" || hasReasoning) {
    return {
      key: "thinking",
      tone: "think",
      label: fa ? "در حال اندیشیدن" : "Thinking it through",
      detail: fa ? "مدل دارد فکر می‌کند…" : "The model is thinking…",
    };
  }
  if (stage === "waiting") {
    return {
      key: "waiting",
      tone: "wait",
      label: fa ? "در انتظار پاسخ مدل" : "Waiting for the model",
      detail: fa ? "در انتظار اولین توکن…" : "Waiting for the first token…",
    };
  }
  if (stage === "connecting") {
    return {
      key: "connecting",
      tone: "connect",
      label: fa ? "اتصال به مدل" : "Connecting to the model",
      detail: tools
        ? fa
          ? `ارسال درخواست و ${tools} ابزار…`
          : `Sending the request and ${tools} tools…`
        : fa
          ? "در حال ارسال درخواست…"
          : "Sending the request…",
    };
  }
  if (lastPhase === "plan") {
    return { key: "plan", tone: "think", label: fa ? "در حال برنامه‌ریزی" : "Planning the steps", detail: fa ? "نوشتن نقشه‌ی کار…" : "Writing the plan…" };
  }
  if (lastPhase === "understand") {
    return { key: "understand", tone: "think", label: fa ? "در حال درک درخواست" : "Understanding the request", detail: fa ? "خواندن خواسته‌ی شما…" : "Reading your request…" };
  }
  if (lastPhase === "verify") {
    return { key: "verify", tone: "think", label: fa ? "در حال بررسی نتیجه" : "Verifying the result", detail: fa ? "کنترل خروجی…" : "Checking the outcome…" };
  }
  if (lastPhase === "answer") {
    return { key: "writing", tone: "write", label: fa ? "در حال نوشتن پاسخ" : "Writing the answer", detail: fa ? "پاسخ در حال استریم است…" : "Streaming the answer…" };
  }
  if (lastPhase === "decide" || lastPhase === "execute") {
    return {
      key: "waiting",
      tone: "wait",
      label: fa ? "مدل در حال فکر کردن است" : "The model is thinking",
      detail: fa ? "در انتظار اولین توکن…" : "Waiting for the first token…",
    };
  }
  return {
    key: "preparing",
    tone: "prep",
    label: fa ? "آماده‌سازی درخواست" : "Preparing the request",
    detail: tools
      ? fa
        ? `ارسال ${tools} ابزار به مدل…`
        : `Sending ${tools} tools to the model…`
      : fa
        ? "در حال آماده‌سازی…"
        : "Getting ready…",
  };
}

function deriveJourney(
  trace: Trace,
  status: LiveStatus | null | undefined,
  streaming: boolean,
  stage: StageInfo,
  fa: boolean,
): JourneyStep[] {
  const steps = trace.steps ?? [];
  const running = steps.some((step) => step.status === "running");
  const hasReasoning = (trace.reasoning ?? []).some((item) => item.text?.trim());
  const stageKey = String(status?.stage || "");
  const active = stage.key;

  const reachedModel =
    ["waiting", "thinking", "writing", "tool_call", "fallback", "retrying", "continuing"].includes(stageKey) ||
    hasReasoning ||
    steps.length > 0 ||
    streaming ||
    ["thinking", "writing", "tool", "tool_call"].includes(active);

  let thinkState: JourneyStep["state"] = "pending";
  if (["thinking", "waiting", "tool_call", "continuing"].includes(active)) thinkState = "active";
  else if (["writing", "tool"].includes(active) || steps.length > 0 || streaming) thinkState = "done";
  else if (hasReasoning) thinkState = "active";

  const items: JourneyStep[] = [
    {
      key: "connect",
      label: fa ? "اتصال و ارسال" : "Connect",
      state: reachedModel ? "done" : ["preparing", "connecting"].includes(active) ? "active" : "pending",
    },
    {
      key: "think",
      label: fa ? "اندیشیدن" : "Think",
      state: thinkState,
    },
  ];
  if (steps.length > 0) {
    items.push({
      key: "tools",
      label: fa ? "ابزارها" : "Tools",
      state: running ? "active" : "done",
    });
  }
  items.push({
    key: "answer",
    label: fa ? "پاسخ" : "Answer",
    state: streaming || active === "writing" ? "active" : "pending",
  });
  return items;
}

export function Thinking({
  trace,
  elapsed,
  lang,
  status,
  streaming = false,
  showReasoning = false,
  onArtifact,
}: {
  trace: Trace;
  elapsed: number;
  lang: "en" | "fa";
  status?: LiveStatus | null;
  streaming?: boolean;
  showReasoning?: boolean;
  onArtifact?: (artifact: { id?: string; kind: string; label: string; path: string }) => void;
}) {
  const fa = lang === "fa";
  const steps = trace.steps ?? [];
  const planTasks = (trace.plan?.tasks ?? []) as Array<Record<string, any>>;
  const done = steps.filter((step) => step.status === "done").length;
  const failed = steps.filter((step) => step.status === "failed").length;
  const stage = deriveStage(trace, status, streaming, fa);
  const journey = deriveJourney(trace, status, streaming, stage, fa);
  const modelName = prettyModel(status?.model || trace.model);
  const attempt = status?.attempt ?? 1;

  const reasoningEntries = useMemo(
    () => (trace.reasoning ?? []).filter((item) => item.text && item.text.trim()),
    [trace.reasoning],
  );
  const timeline = useMemo(() => {
    const all = buildTimeline(reasoningEntries, steps);
    return showReasoning ? all : all.filter((item) => item.kind === "step");
  }, [reasoningEntries, steps, showReasoning]);
  const reasoningLength = reasoningEntries.reduce((total, item) => total + item.text.length, 0);
  const streamLength = steps.reduce((total, step) => total + (step.stream?.length ?? 0), 0);
  const flowRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const node = flowRef.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [reasoningLength, steps.length, streamLength]);

  const planDone = planTasks.filter((task) => {
    const match = steps.find((step) => step.title === task.title);
    return match?.status === "done";
  }).length;
  const planPct = planTasks.length ? Math.round((planDone / planTasks.length) * 100) : 0;
  const phases = (trace.phases ?? []).filter(Boolean);
  const currentPhase = phases[phases.length - 1];
  const firstStepIndex = timeline.findIndex((item) => item.kind === "step");
  const waiting = timeline.length === 0;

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
    <div className={`thinking tone-${stage.tone}`} role="status" aria-live="polite" data-stage={stage.key}>
      <div className="think-shimmer" aria-hidden="true" />

      <div className="think-head">
        <span className="think-orb" aria-hidden="true">
          <i />
          <i />
          <i />
        </span>

        <span
          className={`think-activity ${waiting ? "waiting" : ""}`}
          key={stage.label}
        >
          {stage.label}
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

      <div className={`think-live tone-${stage.tone}`} data-stage={stage.key}>
        <div className="think-live-row">
          <span className="think-live-bars" aria-hidden="true">
            <i />
            <i />
            <i />
            <i />
          </span>
          <div className="think-live-copy">
            <span className="think-live-detail" key={stage.detail}>
              {stage.detail}
            </span>
          </div>
          <span className="think-live-chips">
            {modelName && (
              <span className="think-chip model" title={status?.ref || status?.model || trace.model || ""}>
                {modelName}
              </span>
            )}
            {attempt > 1 && (
              <span className="think-chip warn">{fa ? `تلاش ${attempt}` : `attempt ${attempt}`}</span>
            )}
          </span>
        </div>
        <div className="think-journey" aria-label={fa ? "مراحل کار" : "Progress"}>
          {journey.map((item) => (
            <span key={item.key} className={`think-journey-step ${item.state}`}>
              <i aria-hidden="true" />
              {item.label}
            </span>
          ))}
        </div>
      </div>

      <div className="think-flow" ref={flowRef}>
        {waiting && (
          <div className="think-waiting rich" aria-hidden="true">
            <span className="think-wave">
              {[0, 1, 2, 3, 4, 5, 6, 7, 8].map((index) => (
                <i key={index} style={{ animationDelay: `${index * 0.085}s` }} />
              ))}
            </span>
            <span className="think-waiting-bar" />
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
                  {status === "running" && (step.stream || (step.args && Object.keys(step.args).length > 0)) ? (
                    <LiveCode
                      raw={step.stream || JSON.stringify(step.args)}
                      tool={step.tool || ""}
                      fa={fa}
                    />
                  ) : null}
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
