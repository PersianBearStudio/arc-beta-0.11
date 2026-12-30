import { useMemo, useState } from "react";
import { Icon } from "./ui";
import { actions, useStore } from "../lib/store";
import { makeT } from "../lib/i18n";
import { chord } from "../lib/keys";
import { relativeTime } from "../lib/format";

/**
 * The rail: identity, the conversations worth returning to, and three destinations.
 * Empty sessions (created but never used) stay hidden so the list never fills with
 * "Untitled 0" rows.
 */
export function Sidebar({
  onOpenBoard,
  onOpenSettings,
  onNavigate,
  onClose,
}: {
  onOpenBoard: () => void;
  onOpenSettings: () => void;
  onNavigate: () => void;
  onClose: () => void;
}) {
  const state = useStore();
  const t = makeT(state.lang);
  const fa = state.lang === "fa";
  const [query, setQuery] = useState("");

  const sessions = useMemo(
    () =>
      state.sessions.filter(
        (session) => session.message_count > 0 || session.id === state.activeSessionId,
      ),
    [state.sessions, state.activeSessionId],
  );

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle) return sessions;
    return sessions.filter((session) =>
      (session.title || t("home.untitled")).toLowerCase().includes(needle),
    );
  }, [sessions, query, t]);

  const groups = useMemo(() => {
    const now = new Date();
    const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime() / 1000;
    const startOfYesterday = startOfToday - 86400;
    const buckets: { key: string; label: string; rows: typeof filtered }[] = [
      { key: "today", label: t("home.today"), rows: [] },
      { key: "yesterday", label: t("home.yesterday"), rows: [] },
      { key: "earlier", label: t("home.earlier"), rows: [] },
    ];
    for (const session of filtered) {
      const stamp = session.updated_at || session.created_at || 0;
      if (stamp >= startOfToday) buckets[0].rows.push(session);
      else if (stamp >= startOfYesterday) buckets[1].rows.push(session);
      else buckets[2].rows.push(session);
    }
    return buckets.filter((bucket) => bucket.rows.length > 0);
  }, [filtered, t]);

  const version = state.health?.version ? `v${state.health.version.split(".").slice(0, 2).join(".")}` : "v0.11";
  const modelName = useMemo(() => {
    const lead =
      state.routing?.roles?.reasoning?.[0]?.ref ??
      state.routing?.reasoning?.[0] ??
      state.providerList.find((p: any) => p.kind === "nvidia")?.models?.[0]?.id;
    const text = String(lead ?? "");
    return text.split("/").filter(Boolean).pop() ?? "";
  }, [state.routing, state.providerList]);

  const rename = (id: string, current: string) => {
    const title = window.prompt(t("home.rename"), current || "");
    if (title && title.trim()) void actions.renameSession(id, title.trim());
  };

  const remove = (id: string) => {
    if (window.confirm(t("home.deleteConfirm"))) void actions.removeSession(id);
  };

  return (
    <aside className="sidebar" aria-label={t("home.history")}>
      <div className="brand">
        <span className="brand-mark" aria-hidden="true">
          A
        </span>
        <div className="brand-text">
          <div className="brand-name">
            A.R.C <span className="brand-ver">{version}</span>
          </div>
          <div className="brand-sub">{t("app.tagline")}</div>
        </div>
        <button className="icon-btn sidebar-close" onClick={onClose} aria-label={fa ? "بستن" : "Close"}>
          <Icon name="close" size={16} />
        </button>
      </div>

      <button
        className="new-chat"
        onClick={() => {
          void actions.newSession();
          onNavigate();
        }}
      >
        <span className="new-chat-icon" aria-hidden="true">
          <Icon name="plus" size={15} />
        </span>
        <span>{t("home.newChat")}</span>
        <kbd>{chord("N")}</kbd>
      </button>

      <div className="rail-search">
        <Icon name="search" size={14} />
        <input
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder={t("home.searchChats")}
          aria-label={t("home.searchChats")}
          spellCheck={false}
        />
      </div>

      <div className="rail-list">
        {sessions.length === 0 && <div className="rail-empty">{t("home.noChats")}</div>}
        {sessions.length > 0 && filtered.length === 0 && (
          <div className="rail-empty">{t("home.noResults")}</div>
        )}
        {groups.map((group) => (
          <div key={group.key} className="rail-group">
            <div className="rail-group-label">{group.label}</div>
            {group.rows.map((session) => {
              const active = state.activeSessionId === session.id;
              const title = session.title || t("home.untitled");
              return (
                <div key={session.id} className={`session-row ${active ? "active" : ""}`}>
                  <button
                    className="session-main"
                    onClick={() => {
                      void actions.selectSession(session.id);
                      onNavigate();
                    }}
                    title={title}
                  >
                    <span className="session-title">{title}</span>
                    <span className="session-sub">
                      {session.message_count > 0
                        ? `${session.message_count} · ${relativeTime(session.updated_at, state.lang)}`
                        : t("home.newConversation")}
                    </span>
                  </button>
                  <button
                    className="session-action"
                    onClick={() => rename(session.id, session.title)}
                    title={t("home.rename")}
                    aria-label={t("home.rename")}
                  >
                    <Icon name="edit" size={13} />
                  </button>
                  <button
                    className="session-action danger"
                    onClick={() => remove(session.id)}
                    title={t("action.delete")}
                    aria-label={t("action.delete")}
                  >
                    <Icon name="trash" size={13} />
                  </button>
                </div>
              );
            })}
          </div>
        ))}
      </div>

      <div className="sidebar-foot">
        <div className={`rail-engine ${state.health?.engine === "rust" ? "rust" : ""}`}>
          <span className="rail-engine-badge" aria-hidden="true">
            <Icon name="zap" size={13} />
          </span>
          <div className="rail-engine-body">
            <div className="rail-engine-title">
              {state.health?.engine === "rust" ? t("home.engineRust") : t("home.enginePython")}
            </div>
            <div className="rail-engine-sub">
              {t("home.toolsReady").replace("{n}", String(state.health?.tools ?? 0))}
            </div>
          </div>
          <span className={`rail-engine-live ${state.connection}`} title={t(`conn.${state.connection}`)} />
        </div>
        <div className="rail-status" title={modelName || t("app.tagline")}>
          <span className={`shell-dot ${state.connection}`} />
          <span className="rail-status-text">{t(`conn.${state.connection}`)}</span>
          {modelName && <span className="rail-status-model">{modelName}</span>}
        </div>
        <button
          className={`nav-item ${state.view === "settings" ? "active" : ""}`}
          onClick={() => {
            actions.setView("settings");
            onNavigate();
          }}
        >
          <span className="nav-item-icon">
            <Icon name="brain" size={15} />
          </span>
          <span>{t("models.title")}</span>
        </button>
        <button
          className="nav-item"
          onClick={() => {
            onOpenBoard();
            onNavigate();
          }}
        >
          <span className="nav-item-icon">
            <Icon name="plan" size={15} />
          </span>
          <span>{t("board.schedules")}</span>
          {state.unread > 0 && (
            <span className="nav-count">{state.unread > 99 ? "99+" : state.unread}</span>
          )}
        </button>
        <button
          className="nav-item"
          onClick={() => {
            onOpenSettings();
            onNavigate();
          }}
        >
          <span className="nav-item-icon">
            <Icon name="settings" size={15} />
          </span>
          <span>{t("home.settings")}</span>
        </button>
      </div>
    </aside>
  );
}
