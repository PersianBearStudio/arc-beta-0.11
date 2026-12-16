import { useMemo } from "react";
import type { TraceStep } from "../lib/types";

/**
 * The live "thinking" panel.
 *
 * A turn spends most of its time before the first token of the answer: observing,
 * planning, running tools, verifying. A single pulsing dot said nothing about that.
 * This panel names the current activity, shows the exact step or plan it is working
 * on, and advances a phase rail — all with soft transitions so nothing pops in.
 *
 * Animations are opacity/colour only (no transforms): a composited transform layer is
 * what previously let message content paint above the fixed overlays.
 */

const ORDER = [
  "observe",
  "understand",
  "plan",
  "execute",
  "verify",
  "learn",
  "answer",
] as const;

const LABEL: Record<string, [en: string, fa: string]> = {
  observe: ["Looking at your screen", "در حال نگاه به صفحه"],
  understand: ["Reading the request", "در حال خواندن درخواست"],
  plan: ["Planning the steps", "در حال طراحی برنامه"],
  execute: ["Carrying out the steps", "در حال اجرای گام‌ها"],
  verify: ["Checking the result", "در حال بررسی نتیجه"],
  learn: ["Wrapping up", "در حال جمع‌بندی"],
  answer: ["Writing the answer", "در حال نوشتن پاسخ"],
};

const CHIP: Record<string, [en: string, fa: string]> = {
  observe: ["observe", "نگاه"],
  understand: ["understand", "فهم"],
  plan: ["plan", "برنامه"],
  execute: ["execute", "اجرا"],
  verify: ["verify", "بررسی"],
  learn: ["learn", "جمع‌بندی"],
  answer: ["answer", "پاسخ"],
};

function label(phase: string | null | undefined, lang: "en" | "fa"): string {
  const entry = LABEL[phase ?? "observe"] ?? LABEL.observe;
  return lang === "fa" ? entry[1] : entry[0];
}

function chip(phase: string, lang: "en" | "fa"): string {
  const entry = CHIP[phase] ?? [phase, phase];
  return lang === "fa" ? entry[1] : entry[0];
}

export function Thinking({
  phase,
  phases,
  steps,
  plan,
  elapsed,
  lang,
  note,
}: {
  phase: string | null;
  phases: string[];
  steps: TraceStep[];
  plan?: { rationale?: string } | null;
  elapsed: number;
  lang: "en" | "fa";
  note?: string;
}) {
  const running = useMemo(() => steps.find((step) => step.status === "running"), [steps]);
  const finished = steps.filter((step) => step.status === "done").length;
  const seen = new Set(phases.filter(Boolean));
  if (phase) seen.add(phase);

  const detail =
    running?.title || running?.description || plan?.rationale || note || "";
  const tool = running?.tool || "";

  return (
    <div className="thinking" role="status" aria-live="polite">
      <div className="think-head">
        <span className="think-dots" aria-hidden="true">
          <i />
          <i />
          <i />
        </span>
        <span className="think-activity" key={phase ?? "idle"}>
          {label(phase, lang)}
        </span>
        <span className="think-fill" />
        {steps.length > 0 && (
          <span className="think-count" title="steps">
            {finished}/{steps.length}
          </span>
        )}
        {elapsed > 0 && <span className="think-elapsed">{elapsed}s</span>}
      </div>

      {detail && (
        <div className="think-detail" key={detail.slice(0, 56)}>
          <span className="think-detail-text">{detail}</span>
          {tool && <code>{tool}</code>}
        </div>
      )}

      <div className="think-rail">
        {ORDER.map((item) => {
          const state = item === phase ? "active" : seen.has(item) ? "done" : "todo";
          return (
            <span key={item} className={`think-chip ${state}`}>
              {chip(item, lang)}
              {state === "done" && <b aria-hidden="true">✓</b>}
            </span>
          );
        })}
      </div>

      <div className="think-shimmer" aria-hidden="true" />
    </div>
  );
}