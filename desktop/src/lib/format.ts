/** Formatting helpers. Times are local; ids are monospace and shortened. */

export function shortId(id: string | null | undefined, length = 8): string {
  if (!id) return "—";
  const cleaned = id.replace(/^(msn_|ses_|note_|apr_|tsk_|tc_|exp_|prj_|msg_)/, "");
  return cleaned.slice(0, length);
}

export function timeOfDay(epochSeconds: number | null | undefined): string {
  if (!epochSeconds) return "—";
  const date = new Date(epochSeconds * 1000);
  return date.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export function dateTime(epochSeconds: number | null | undefined): string {
  if (!epochSeconds) return "—";
  return new Date(epochSeconds * 1000).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/** Localised, compact "3m ago" label. */
export function relativeTime(epochSeconds: number | null | undefined, lang: "en" | "fa" = "en"): string {
  if (!epochSeconds) return "—";
  const delta = Date.now() / 1000 - epochSeconds;
  const fa = lang === "fa";
  if (delta < 10) return fa ? "هم‌اکنون" : "just now";
  if (delta < 60) return fa ? `${Math.floor(delta)} ثانیه پیش` : `${Math.floor(delta)}s ago`;
  if (delta < 3600) return fa ? `${Math.floor(delta / 60)} دقیقه پیش` : `${Math.floor(delta / 60)}m ago`;
  if (delta < 86400) return fa ? `${Math.floor(delta / 3600)} ساعت پیش` : `${Math.floor(delta / 3600)}h ago`;
  const days = Math.floor(delta / 86400);
  if (days < 30) return fa ? `${days} روز پیش` : `${days}d ago`;
  return new Date(epochSeconds * 1000).toLocaleDateString(fa ? "fa-IR" : undefined, {
    month: "short",
    day: "numeric",
  });
}

export function duration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "—";
  if (seconds < 1) return `${Math.round(seconds * 1000)}ms`;
  if (seconds < 60) return `${seconds.toFixed(1)}s`;
  const minutes = Math.floor(seconds / 60);
  const rest = Math.round(seconds % 60);
  return `${minutes}m${rest.toString().padStart(2, "0")}s`;
}

export function bytes(count: number | null | undefined): string {
  if (!count) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = count;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(unit === 0 ? 0 : 1)} ${units[unit]}`;
}

export function money(usd: number | null | undefined): string {
  if (!usd) return "$0";
  if (usd < 0.01) return `$${usd.toFixed(4)}`;
  return `$${usd.toFixed(2)}`;
}

export function truncate(text: string, limit = 120): string {
  if (!text) return "";
  return text.length <= limit ? text : `${text.slice(0, limit)}…`;
}

export function prettyJson(value: unknown): string {
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}
