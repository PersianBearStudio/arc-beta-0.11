import { useState } from "react";
import { actions, useStore } from "../lib/store";
import { makeT } from "../lib/i18n";
import { relativeTime } from "../lib/format";

/**
 * The proactivity board: what the agent will do on its own, and what it wants to tell
 * you. One surface, because those two things are the same story.
 */
export function Board({ open, onClose }: { open: boolean; onClose: () => void }) {
  const state = useStore();
  const t = makeT(state.lang);
  const [prompt, setPrompt] = useState("");
  const [when, setWhen] = useState("");

  if (!open) return null;

  const create = () => {
    if (!prompt.trim() || !when.trim()) return;
    void actions.createSchedule(prompt.trim(), when.trim());
    setPrompt("");
    setWhen("");
  };

  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <aside className="drawer wide" onClick={(event) => event.stopPropagation()} role="dialog" aria-label={t("board.title")}>
        <div className="drawer-head">
          <span>{t("board.title")}</span>
          <button className="drawer-new" onClick={() => void actions.loadSchedules()}>
            ⟳
          </button>
        </div>

        <div className="drawer-body">
          <section className="board-section">
            <h3 className="board-h">{t("board.schedules")}</h3>
            <div className="board-form">
              <input
                className="board-input"
                placeholder={t("board.promptPlaceholder")}
                value={prompt}
                onChange={(event) => setPrompt(event.target.value)}
                onKeyDown={(event) => event.key === "Enter" && create()}
              />
              <input
                className="board-input small"
                placeholder={t("board.whenPlaceholder")}
                value={when}
                onChange={(event) => setWhen(event.target.value)}
                onKeyDown={(event) => event.key === "Enter" && create()}
              />
              <button className="solid-btn" onClick={create} disabled={!prompt.trim() || !when.trim()}>
                {t("board.add")}
              </button>
            </div>
            <p className="board-note">{t("board.whenHint")}</p>

            {state.schedules.length === 0 && <div className="board-empty">{t("board.noSchedules")}</div>}
            {state.schedules.map((schedule: any) => (
              <div key={schedule.id} className="board-row">
                <div className="board-main">
                  <div className="board-title">
                    <span className={`board-dot ${schedule.enabled ? "on" : "off"}`} />
                    {schedule.name}
                    <code>{schedule.when}</code>
                  </div>
                  <div className="board-sub">
                    {schedule.run_count > 0
                      ? `${t("board.last")}: ${schedule.last_status ?? "?"} · ${relativeTime(schedule.last_run_at, state.lang)}`
                      : t("board.neverRun")}
                    {schedule.next_run_at
                      ? ` · ${t("board.next")}: ${new Date(schedule.next_run_at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`
                      : ""}
                  </div>
                  {schedule.last_error && <div className="board-error">{schedule.last_error}</div>}
                </div>
                <div className="board-actions">
                  <button
                    className="ghost-btn"
                    disabled={Boolean(state.busy[`schedule:${schedule.id}`])}
                    onClick={() => void actions.runSchedule(schedule.id)}
                  >
                    {state.busy[`schedule:${schedule.id}`] ? "…" : t("board.runNow")}
                  </button>
                  <button
                    className="ghost-btn"
                    onClick={() => void actions.toggleSchedule(schedule.id, !schedule.enabled)}
                  >
                    {schedule.enabled ? t("board.pause") : t("board.resume")}
                  </button>
                  <button className="ghost-btn danger" onClick={() => void actions.deleteSchedule(schedule.id)}>
                    ✕
                  </button>
                </div>
              </div>
            ))}
          </section>

          <section className="board-section">
            <h3 className="board-h">
              {t("board.notifications")}
              {state.unread > 0 && (
                <button className="board-clear" onClick={() => void actions.markAllNotificationsRead()}>
                  {t("board.markAllRead")}
                </button>
              )}
            </h3>
            {state.notifications.length === 0 && (
              <div className="board-empty">{t("board.noNotifications")}</div>
            )}
            {state.notifications.map((notification: any) => (
              <div
                key={notification.id}
                className={`board-row notification ${notification.read ? "" : "unread"} ${notification.urgency}`}
              >
                <div className="board-main">
                  <div className="board-title">
                    {notification.urgency === "high" && <span className="board-warn">⚠</span>}
                    {notification.title}
                  </div>
                  {notification.body && <div className="board-body">{notification.body}</div>}
                  <div className="board-sub">{relativeTime(notification.created_at, state.lang)}</div>
                </div>
                <div className="board-actions">
                  {notification.session_id && (
                    <button
                      className="ghost-btn"
                      onClick={() => {
                        void actions.markNotificationRead(notification.id);
                        void actions.selectSession(notification.session_id);
                        onClose();
                      }}
                    >
                      {t("board.open")}
                    </button>
                  )}
                  <button className="ghost-btn danger" onClick={() => void actions.deleteNotification(notification.id)}>
                    ✕
                  </button>
                </div>
              </div>
            ))}
          </section>
        </div>
      </aside>
    </div>
  );
}