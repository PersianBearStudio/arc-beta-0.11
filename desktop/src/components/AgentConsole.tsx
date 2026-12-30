import { useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "./ui";
import { useStore } from "../lib/store";
import { makeT, type T } from "../lib/i18n";
import { relativeTime } from "../lib/format";

/**
 * The live activity column.
 *
 * It shows every phase, tool call and approval as it happens, so the agent's work
 * is auditable instead of a black box. It is closed by default: the conversation
 * gets the full width, and the header's pulse button opens the log when wanted.
 */

const KIND_GLYPH: Record<string, string> = {
  tool: "›",
  phase: "◇",
  mission: "◈",
  approval: "!",
  error: "×",
  info: "·",
};

function localTitle(title: string, t: T): string {
  const key = `phase.${title}`;
  const value = t(key);
  return value === key ? title : value;
}

export function AgentConsole({ open, onClose }: { open: boolean; onClose: () => void }) {
  const state = useStore();
  const t = makeT(state.lang);
  const listRef = useRef<HTMLDivElement>(null);
  const [pinned, setPinned] = useState(true);

  const items = useMemo(() => state.activity.slice(0, 150), [state.activity]);
  const busy = state.isThinking || Boolean(state.streaming);
  const toolCount = items.filter((item) => item.kind === "tool").length;

  useEffect(() => {
    const node = listRef.current;
    if (node && pinned) node.scrollTop = 0;
  }, [items.length, pinned, open]);

  return (
    <aside className={`console ${open ? "open" : ""}`} aria-label={t("console.title")} aria-hidden={!open}>
      {open && (
        <>
          <header className="console-head">
            <span className={`console-pulse ${busy ? "live" : ""}`} aria-hidden="true" />
            <span className="console-title">{t("console.title")}</span>
            <span className="console-state">{busy ? t("console.working") : t("console.idle")}</span>
            {toolCount > 0 && (
              <span className="console-count" title={t("console.tools")}>
                {toolCount}
              </span>
            )}
            <button className="icon-btn console-close" onClick={onClose} title={t("console.close")} aria-label={t("console.close")}>
              <Icon name="close" size={14} />
            </button>
          </header>

          <div
            className="console-list"
            ref={listRef}
            onScroll={() => setPinned((listRef.current?.scrollTop ?? 0) < 40)}
          >
            {items.length === 0 && <div className="console-empty">{t("console.empty")}</div>}
            {items.map((item) => {
              const kindKey = `kind.${item.kind}`;
              const kindLabel = t(kindKey);
              return (
                <div key={item.id} className={`console-row ${item.kind} ${item.ok === false ? "bad" : ""}`}>
                  <span className="console-glyph" aria-hidden="true">
                    {KIND_GLYPH[item.kind] ?? "·"}
                  </span>
                  <div className="console-main">
                    <div className="console-line">{localTitle(item.title, t)}</div>
                    {item.detail && <div className="console-detail">{item.detail}</div>}
                  </div>
                  <span className="console-time" title={kindLabel === kindKey ? item.kind : kindLabel}>
                    {relativeTime(item.ts, state.lang)}
                  </span>
                </div>
              );
            })}
          </div>

          {state.approvals.length > 0 && (
            <div className="console-approvals">
              {state.approvals.length} {t("console.waiting")}
            </div>
          )}
        </>
      )}
    </aside>
  );
}
