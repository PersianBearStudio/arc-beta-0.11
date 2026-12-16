import type { ReactNode } from "react";
import { useEffect } from "react";
import { useStore } from "../lib/store";
import type { Risk } from "../lib/types";

// --------------------------------------------------------------------------- icons

const PATHS: Record<string, string> = {
  command: "M12 3l7.5 4.3v9.4L12 21l-7.5-4.3V7.3L12 3zM12 8.4l-3.1 1.8v3.6L12 15.6l3.1-1.8v-3.6L12 8.4z",
  chat: "M4 5.5h16v10.2H9.4L5.6 19v-3.3H4V5.5z",
  voice: "M4 12h2m2 0h1m3 0h1m3 0h2m2 0h2M8 8v8m4-11v14m4-10v6",
  missions: "M4 7h16M4 12h16M4 17h10M18 15.5l2 2 3-3.5",
  plan: "M5 5v14M5 8h9l2-2M5 13h7l3 3h5",
  tools: "M14.5 4.5a4 4 0 015 5l-2.2 2.2-5-5L14.5 4.5zM12 7.2l-7 7L3 20l5.8-2 7-7",
  memory: "M4 7c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zm0 0v10c0 1.7 3.6 3 8 3s8-1.3 8-3V7M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3",
  models: "M8 8h8v8H8V8zM5 5h3v3H5V5zm11 0h3v3h-3V5zM5 16h3v3H5v-3zm11 0h3v3h-3v-3zM12 2v3M12 19v3M2 12h3M19 12h3",
  security: "M12 3l7 3v5.5c0 4.2-2.8 7.6-7 9.5-4.2-1.9-7-5.3-7-9.5V6l7-3zm-2.4 9.2l1.9 1.9 3.4-3.6",
  projects: "M3 7.5h6l1.6 2H21v9.5H3V7.5zM3 7V5h5l1.4 2",
  reports: "M4 20V4M4 20h16M8 16V11m4 5V7m4 9v-7",
  settings: "M12 15.2a3.2 3.2 0 100-6.4 3.2 3.2 0 000 6.4zM12 3v2.2M12 18.8V21M3 12h2.2M18.8 12H21M5.6 5.6l1.6 1.6M16.8 16.8l1.6 1.6M18.4 5.6l-1.6 1.6M7.2 16.8l-1.6 1.6",
  check: "M4 12.5l5 5L20 6.5",
  alert: "M12 4l9 16H3L12 4zm0 5v5m0 3v.5",
  spinner: "M12 3a9 9 0 109 9",
  plus: "M12 5v14M5 12h14",
  search: "M11 4a7 7 0 105.2 11.7L21 20.5M11 4a7 7 0 00-7 7",
  play: "M8 5l11 7-11 7V5z",
  stop: "M7 7h10v10H7z",
  refresh: "M20 12a8 8 0 11-2.3-5.7M20 4v5h-5",
  trash: "M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v6M14 11v6",
  brain: "M9 4a3 3 0 00-3 3v1a3 3 0 000 6v1a3 3 0 003 3h1V4H9zm6 0a3 3 0 013 3v1a3 3 0 010 6v1a3 3 0 01-3 3h-1V4h1z",
};

export function Icon({ name, size = 17 }: { name: string; size?: number }) {
  const path = PATHS[name] ?? PATHS.command;
  return (
    <svg
      className="nav-glyph"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={path} />
    </svg>
  );
}

// --------------------------------------------------------------------------- primitives

export function Card({
  title,
  sub,
  actions,
  children,
  flush,
  style,
}: {
  title?: ReactNode;
  sub?: ReactNode;
  actions?: ReactNode;
  children?: ReactNode;
  flush?: boolean;
  style?: React.CSSProperties;
}) {
  return (
    <section className="card" style={style}>
      {(title || actions) && (
        <header className="card-head">
          <div>
            {title && <div className="card-title">{title}</div>}
            {sub && <div className="card-sub">{sub}</div>}
          </div>
          {actions && <div className="card-actions">{actions}</div>}
        </header>
      )}
      <div className={`card-body${flush ? " flush" : ""}`}>{children}</div>
    </section>
  );
}

export function Badge({ tone, children }: { tone?: Risk | "ok" | "dim" | "violet" | "warn"; children: ReactNode }) {
  const cls =
    tone === "warn" ? "high" : tone === "medium" ? "medium" : tone === "critical" ? "critical" : tone === "high" ? "high" : tone === "low" ? "low" : tone === "ok" ? "ok" : tone === "violet" ? "violet" : "dim";
  return <span className={`badge ${cls}`}>{children}</span>;
}

export function Spinner() {
  return <span className="spinner" />;
}

export function Empty({ text, glyph = "command" }: { text: string; glyph?: string }) {
  return (
    <div className="empty">
      <div className="empty-glyph">
        <Icon name={glyph} size={40} />
      </div>
      <div>{text}</div>
    </div>
  );
}

export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="field">
      <span className="label">{label}</span>
      {children}
      {hint && <span className="hint">{hint}</span>}
    </label>
  );
}

export function PhaseStrip({ phases, trace }: { phases: string[]; trace: string[] }) {
  return (
    <div className="phase-strip">
      {phases.map((phase) => {
        const index = trace.indexOf(phase);
        const isLast = trace[trace.length - 1] === phase;
        const cls = isLast ? "active" : index >= 0 ? "done" : "";
        return (
          <span key={phase} className={`phase-pill ${cls}`}>
            {phase}
          </span>
        );
      })}
    </div>
  );
}

export function Modal({ title, onClose, children, width }: { title: string; onClose: () => void; children: ReactNode; width?: number }) {
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [onClose]);

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label={title} onClick={onClose}>
      <div className="modal" style={{ width }} onClick={(event) => event.stopPropagation()}>
        <header className="card-head">
          <div className="card-title">{title}</div>
          <div className="card-actions">
            <button className="btn ghost sm" onClick={onClose} aria-label="close">
              ✕
            </button>
          </div>
        </header>
        <div className="card-body">{children}</div>
      </div>
    </div>
  );
}

export function ToastLayer() {
  const { toast } = useStore();
  if (!toast) return null;
  return (
    <div className="toast-layer" role="status" aria-live="polite">
      <div className={`toast ${toast.kind === "ok" ? "ok" : toast.kind === "err" ? "err" : ""}`} key={toast.id}>
        <Icon name={toast.kind === "err" ? "alert" : toast.kind === "ok" ? "check" : "spinner"} size={15} />
        <span>{toast.text}</span>
      </div>
    </div>
  );
}

export function Stat({ value, label, hint }: { value: ReactNode; label: string; hint?: ReactNode }) {
  return (
    <div className="metric">
      <div className="metric-value">{value}</div>
      <div className="metric-label">{label}</div>
      {hint && <div className="metric-hint">{hint}</div>}
    </div>
  );
}

export function Bar({ value }: { value: number }) {
  const pct = Math.max(0, Math.min(100, value * 100));
  return (
    <div className="bar">
      <i style={{ width: `${pct}%` }} />
    </div>
  );
}