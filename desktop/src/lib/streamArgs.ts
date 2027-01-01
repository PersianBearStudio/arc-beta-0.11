/** Tolerant reader for tool-call arguments that are still streaming in.
 *
 * The model writes a JSON object token by token; the interesting part is one
 * string field (`content` for a file, `command` for a shell call…). These
 * helpers decode that string as far as it has arrived so the UI can show the
 * code being written live, not a wall of raw JSON.
 */

function decodeString(raw: string, start: number): string {
  let out = "";
  for (let i = start; i < raw.length; i += 1) {
    const ch = raw[i];
    if (ch === '"') break;
    if (ch !== "\\") {
      out += ch;
      continue;
    }
    const next = raw[i + 1];
    if (next === undefined) break;
    if (next === "n") { out += "\n"; i += 1; }
    else if (next === "t") { out += "\t"; i += 1; }
    else if (next === "r") { out += "\r"; i += 1; }
    else if (next === "b") { out += "\b"; i += 1; }
    else if (next === "f") { out += "\f"; i += 1; }
    else if (next === '"') { out += '"'; i += 1; }
    else if (next === "\\") { out += "\\"; i += 1; }
    else if (next === "/") { out += "/"; i += 1; }
    else if (next === "u") {
      const hex = raw.slice(i + 2, i + 6);
      if (hex.length < 4) break;
      if (/^[0-9a-fA-F]{4}$/.test(hex)) {
        out += String.fromCharCode(parseInt(hex, 16));
        i += 5;
      } else {
        i += 1;
      }
    } else {
      out += next;
      i += 1;
    }
  }
  return out;
}

export function partialField(raw: string, key: string): string | undefined {
  const needle = `"${key}"`;
  const at = raw.indexOf(needle);
  if (at < 0) return undefined;
  let i = at + needle.length;
  while (i < raw.length && /\s/.test(raw[i])) i += 1;
  if (raw[i] !== ":") return undefined;
  i += 1;
  while (i < raw.length && /\s/.test(raw[i])) i += 1;
  if (raw[i] !== '"') return undefined;
  return decodeString(raw, i + 1);
}

const TOOL_FIELDS: Record<string, string[]> = {
  fs_write: ["content", "text", "patch"],
  fs_edit: ["new_string", "new_str", "patch", "content"],
  edit: ["new_string", "new_str", "patch", "content"],
  code_apply_patch: ["patch", "input"],
  shell_run: ["command"],
  shell_run_cmd: ["command"],
};

export interface LiveArgView {
  path: string;
  text: string;
  kind: "code" | "command" | "text";
}

export function liveArgView(raw: string, tool: string): LiveArgView {
  const keys = TOOL_FIELDS[tool] ?? ["content", "command", "new_string", "text", "patch", "url", "query", "target"];
  let best = "";
  let bestKey = "";
  for (const key of keys) {
    const value = partialField(raw, key);
    if (value && value.length > best.length) {
      best = value;
      bestKey = key;
    }
  }
  const path = partialField(raw, "path") || partialField(raw, "file_path") || partialField(raw, "file") || "";
  if (!best) {
    const fallback = raw.replace(/^\{\s*/, "").replace(/\s*\}\s*$/, "").slice(0, 600);
    return { path, text: fallback, kind: "text" };
  }
  const kind: LiveArgView["kind"] = bestKey === "command" ? "command" : bestKey === "url" || bestKey === "query" || bestKey === "target" ? "text" : "code";
  return { path, text: best, kind };
}
