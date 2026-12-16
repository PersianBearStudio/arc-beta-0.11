import { useStore } from "../lib/store";

/**
 * The core glyph. Its motion encodes state: calm rings when idle, fast rings while
 * thinking, a faster heartbeat while listening or speaking.
 */
export function Orb({ state, size = 220 }: { state?: string; size?: number }) {
  const store = useStore();
  const derived =
    state ??
    (store.voiceState !== "idle"
      ? store.voiceState
      : store.isThinking
        ? "thinking"
        : store.phase
          ? "working"
          : "idle");

  return (
    <div className="orb" data-state={derived} style={{ width: size, height: size }}>
      <svg viewBox="0 0 200 200" role="img" aria-label={`A.R.C core — ${derived}`}>
        <defs>
          <radialGradient id="arc-core" cx="50%" cy="50%" r="50%">
            <stop offset="0%" stopColor="#d8fffa" />
            <stop offset="38%" stopColor="#2ee6d6" />
            <stop offset="72%" stopColor="#1d8f9c" />
            <stop offset="100%" stopColor="#0b3b46" stopOpacity="0.2" />
          </radialGradient>
          <linearGradient id="arc-ring-a" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stopColor="#2ee6d6" stopOpacity="0.95" />
            <stop offset="55%" stopColor="#4fd0e8" stopOpacity="0.25" />
            <stop offset="100%" stopColor="#8b5cf6" stopOpacity="0.85" />
          </linearGradient>
          <linearGradient id="arc-ring-b" x1="1" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#8b5cf6" stopOpacity="0.9" />
            <stop offset="60%" stopColor="#8b5cf6" stopOpacity="0.1" />
            <stop offset="100%" stopColor="#2ee6d6" stopOpacity="0.7" />
          </linearGradient>
          <filter id="arc-glow" x="-60%" y="-60%" width="220%" height="220%">
            <feGaussianBlur stdDeviation="3.4" result="blur" />
            <feMerge>
              <feMergeNode in="blur" />
              <feMergeNode in="SourceGraphic" />
            </feMerge>
          </filter>
        </defs>

        <g className="ring-c" opacity="0.5">
          <circle cx="100" cy="100" r="88" fill="none" stroke="url(#arc-ring-a)" strokeWidth="0.6" strokeDasharray="1 7" />
        </g>

        <g className="ring-a">
          <circle
            cx="100"
            cy="100"
            r="74"
            fill="none"
            stroke="url(#arc-ring-a)"
            strokeWidth="1.6"
            strokeDasharray="118 42 26 60"
            strokeLinecap="round"
            filter="url(#arc-glow)"
          />
        </g>

        <g className="ring-b">
          <circle
            cx="100"
            cy="100"
            r="61"
            fill="none"
            stroke="url(#arc-ring-b)"
            strokeWidth="1.1"
            strokeDasharray="70 30 14 40"
            strokeLinecap="round"
          />
        </g>

        <g opacity="0.75">
          <circle cx="100" cy="26" r="1.6" fill="#2ee6d6" />
          <circle cx="174" cy="100" r="1.2" fill="#8b5cf6" />
          <circle cx="100" cy="174" r="1.2" fill="#4fd0e8" />
          <circle cx="26" cy="100" r="1.6" fill="#8b5cf6" />
        </g>

        <g className="core">
          <circle cx="100" cy="100" r="34" fill="url(#arc-core)" opacity="0.22" />
          <circle cx="100" cy="100" r="21" fill="url(#arc-core)" opacity="0.9" filter="url(#arc-glow)" />
          <circle cx="100" cy="100" r="9" fill="#eafffd" opacity="0.95" />
        </g>

        <circle cx="100" cy="100" r="46" fill="none" stroke="#2ee6d6" strokeWidth="0.4" opacity="0.28" />
      </svg>
    </div>
  );
}

export function BrandMark({ size = 34 }: { size?: number }) {
  return (
    <svg className="brand-mark" viewBox="0 0 40 40" width={size} height={size} aria-hidden="true">
      <defs>
        <linearGradient id="bm" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stopColor="#2ee6d6" />
          <stop offset="100%" stopColor="#8b5cf6" />
        </linearGradient>
      </defs>
      <circle cx="20" cy="20" r="17" fill="none" stroke="url(#bm)" strokeWidth="1.4" opacity="0.55" />
      <circle cx="20" cy="20" r="11" fill="none" stroke="url(#bm)" strokeWidth="1" opacity="0.35" strokeDasharray="3 4" />
      <circle cx="20" cy="20" r="5.4" fill="url(#bm)" />
      <circle cx="20" cy="20" r="2.1" fill="#041013" />
    </svg>
  );
}