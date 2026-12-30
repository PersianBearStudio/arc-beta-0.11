/**
 * Platform-correct key labels.
 *
 * The UI used to hard-code "⌘K" everywhere. On Windows — the primary platform of
 * this app — U+2318 is missing from the UI fonts and renders as a tofu box, so the
 * shortcut hint looked broken on the one system it was built for.
 */
const isMac =
  typeof navigator !== "undefined" && /mac|iphone|ipad/i.test(navigator.platform || navigator.userAgent);

/** The "command / control" modifier, spelled for the current platform. */
export const MOD = isMac ? "⌘" : "Ctrl";

/** "MOD+K" → "Ctrl+K" or "⌘K". */
export function chord(key: string): string {
  return `${MOD}+${key}`;
}
