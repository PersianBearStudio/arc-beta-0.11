import type { TraceReasoning, TraceStep } from "./types";

/** A short, honest glyph for what a step is doing, derived from its tool name. */
export function toolIcon(tool: string | null | undefined): string {
  const name = (tool ?? "").toLowerCase();
  if (name.startsWith("shell")) return "terminal";
  if (name.startsWith("fs_")) return "file";
  if (name.startsWith("ui_") || name.includes("cursor")) return "monitor";
  if (name.startsWith("screen")) return "eye";
  if (name.startsWith("browser")) return "globe";
  if (name.startsWith("web")) return "search";
  if (name.startsWith("git")) return "code";
  if (name.startsWith("memory")) return "brain";
  if (name.startsWith("app_")) return "layers";
  if (name.startsWith("process")) return "activity";
  if (name.startsWith("notify")) return "chat";
  if (name.startsWith("schedule")) return "clock";
  if (name.startsWith("send_image")) return "image";
  if (name.startsWith("workspace")) return "folder";
  return "zap";
}

export function fmtMs(ms?: number): string {
  if (!ms) return "";
  if (ms < 1000) return `${Math.round(ms)}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

const PHASE_LABELS: Record<string, { fa: string; en: string }> = {
  observe: { fa: "مشاهده", en: "Observe" },
  understand: { fa: "درک درخواست", en: "Understand" },
  plan: { fa: "برنامه‌ریزی", en: "Plan" },
  execute: { fa: "اجرا", en: "Execute" },
  decide: { fa: "تصمیم", en: "Decide" },
  verify: { fa: "بررسی نتیجه", en: "Verify" },
  learn: { fa: "یادگیری", en: "Learn" },
  answer: { fa: "پاسخ", en: "Answer" },
};

export function phaseLabel(phase: string, fa: boolean): string {
  const entry = PHASE_LABELS[phase];
  if (entry) return fa ? entry.fa : entry.en;
  return phase;
}

export type TimelineItem =
  | { kind: "thought"; key: string; entry: TraceReasoning; index: number }
  | { kind: "step"; key: string; step: TraceStep; index: number };

/**
 * Interleave thoughts and steps in the order they happened.
 *
 * Each `decide` thought carries the index of the step it led to, so the panel can
 * show the model's thinking right above the action it produced — like a coding
 * agent's transcript. Understand/plan thoughts lead the flow; verify/answer
 * thoughts close it. Older traces without step indices fall back to
 * thoughts-then-steps.
 */
export function buildTimeline(reasoning: TraceReasoning[], steps: TraceStep[]): TimelineItem[] {
  const items: TimelineItem[] = [];
  const used = new Set<number>();
  const hasStepInfo = reasoning.some((entry) => typeof entry.step === "number");

  if (!hasStepInfo) {
    reasoning.forEach((entry, index) => {
      items.push({ kind: "thought", key: `t-${index}`, entry, index });
      used.add(index);
    });
    steps.forEach((step, index) => items.push({ kind: "step", key: `s-${index}`, step, index }));
    return items;
  }

  reasoning.forEach((entry, index) => {
    if (entry.phase === "understand" || entry.phase === "plan") {
      items.push({ kind: "thought", key: `t-${index}`, entry, index });
      used.add(index);
    }
  });

  steps.forEach((step, index) => {
    reasoning.forEach((entry, at) => {
      if (!used.has(at) && entry.step === index) {
        items.push({ kind: "thought", key: `t-${at}`, entry, index: at });
        used.add(at);
      }
    });
    items.push({ kind: "step", key: `s-${index}`, step, index });
  });

  reasoning.forEach((entry, index) => {
    if (!used.has(index)) {
      items.push({ kind: "thought", key: `t-${index}`, entry, index });
      used.add(index);
    }
  });
  return items;
}

/** One-line preview of a tool result for the live flow. */
export function previewResult(result?: string | null, limit = 180): string {
  const text = String(result ?? "").replace(/\s+/g, " ").trim();
  if (!text) return "";
  return text.length > limit ? `${text.slice(0, limit)}…` : text;
}
