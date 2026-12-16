import { useEffect, useMemo, useRef, useState } from "react";

export interface Command {
  id: string;
  label: string;
  hint?: string;
  keys?: string;
  group?: string;
  run: () => void;
}

/**
 * Command palette (Ctrl/Cmd-K). Everything in the app is reachable from here, which
 * is what makes a dense interface feel fast instead of cluttered.
 */
export function Palette({
  open,
  onClose,
  commands,
  placeholder,
}: {
  open: boolean;
  onClose: () => void;
  commands: Command[];
  placeholder: string;
}) {
  const [query, setQuery] = useState("");
  const [cursor, setCursor] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle) return commands;
    return commands.filter((command) =>
      `${command.label} ${command.hint ?? ""} ${command.group ?? ""}`.toLowerCase().includes(needle),
    );
  }, [commands, query]);

  useEffect(() => {
    if (!open) return;
    setQuery("");
    setCursor(0);
    const timer = window.setTimeout(() => inputRef.current?.focus(), 30);
    return () => window.clearTimeout(timer);
  }, [open]);

  useEffect(() => setCursor(0), [query]);

  if (!open) return null;

  const choose = (command: Command | undefined) => {
    if (!command) return;
    onClose();
    command.run();
  };

  let lastGroup = "";

  return (
    <div className="palette-backdrop" onMouseDown={onClose}>
      <div className="palette" onMouseDown={(event) => event.stopPropagation()} role="dialog" aria-modal="true">
        <input
          ref={inputRef}
          className="palette-input"
          value={query}
          placeholder={placeholder}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Escape") {
              event.preventDefault();
              onClose();
            } else if (event.key === "ArrowDown") {
              event.preventDefault();
              setCursor((current) => Math.min(filtered.length - 1, current + 1));
            } else if (event.key === "ArrowUp") {
              event.preventDefault();
              setCursor((current) => Math.max(0, current - 1));
            } else if (event.key === "Enter") {
              event.preventDefault();
              choose(filtered[cursor]);
            }
          }}
        />
        <div className="palette-list">
          {filtered.length === 0 && <div className="palette-empty">—</div>}
          {filtered.map((command, index) => {
            const header = command.group && command.group !== lastGroup ? command.group : null;
            lastGroup = command.group ?? lastGroup;
            return (
              <div key={command.id}>
                {header && <div className="palette-group">{header}</div>}
                <button
                  className={`palette-item ${index === cursor ? "active" : ""}`}
                  onMouseEnter={() => setCursor(index)}
                  onClick={() => choose(command)}
                >
                  <span className="palette-label">{command.label}</span>
                  {command.hint && <span className="palette-hint">{command.hint}</span>}
                  {command.keys && <kbd>{command.keys}</kbd>}
                </button>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}

/** Keyboard cheat-sheet. */
export function Shortcuts({ open, onClose, rows }: { open: boolean; onClose: () => void; rows: Array<[string, string]> }) {
  useEffect(() => {
    if (!open) return;
    const handler = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [open, onClose]);

  if (!open) return null;
  return (
    <div className="palette-backdrop" onMouseDown={onClose}>
      <div className="palette shortcuts" onMouseDown={(event) => event.stopPropagation()} role="dialog">
        <div className="palette-group">keyboard</div>
        {rows.map(([keys, label]) => (
          <div key={keys} className="shortcut-row">
            <kbd>{keys}</kbd>
            <span>{label}</span>
          </div>
        ))}
      </div>
    </div>
  );
}