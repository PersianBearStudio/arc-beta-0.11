import { useEffect, useMemo, useRef, useState } from "react";
import { Badge, Empty, Icon, Spinner } from "../components/ui";
import { actions, useStore } from "../lib/store";
import { makeT } from "../lib/i18n";
import { relativeTime, shortId, truncate } from "../lib/format";

export function ChatView() {
  const state = useStore();
  const t = makeT(state.lang);
  const [draft, setDraft] = useState("");
  const logRef = useRef<HTMLDivElement>(null);

  const thinkingLabel = useMemo(() => {
    if (state.phase) return t(`state.${state.phase}`) === `state.${state.phase}` ? state.phase : t(`state.${state.phase}`);
    return t("state.thinking");
  }, [state.phase, t]);

  useEffect(() => {
    const node = logRef.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [state.messages.length, state.streaming]);

  const send = () => {
    const text = draft.trim();
    if (!text) return;
    setDraft("");
    void actions.send(text);
  };

  return (
    <div className="chat-wrap" style={{ height: "100%" }}>
      <div style={{ display: "grid", gridTemplateColumns: "250px 1fr", height: "100%", minHeight: 0 }}>
        <aside style={{ borderInlineEnd: "1px solid var(--line)", overflowY: "auto", padding: 12 }}>
          <div className="row" style={{ justifyContent: "space-between", marginBottom: 10 }}>
            <span className="label">{t("chat.sessions")}</span>
            <button className="btn ghost sm" onClick={() => void actions.newSession()} title={t("chat.new")}>
              <Icon name="plus" size={13} />
            </button>
          </div>
          {state.sessions.length === 0 && <div className="hint">—</div>}
          {state.sessions.map((session) => (
            <button
              key={session.id}
              className="nav-item"
              style={{ marginBottom: 2 }}
              aria-current={state.activeSessionId === session.id ? "page" : undefined}
              onClick={() => void actions.selectSession(session.id)}
            >
              <div style={{ minWidth: 0, flex: 1 }}>
                <div className="truncate" style={{ fontSize: 12.5 }}>{session.title || shortId(session.id)}</div>
                <div className="mono" style={{ fontSize: 10 }}>{session.message_count} · {relativeTime(session.updated_at)}</div>
              </div>
            </button>
          ))}
        </aside>

        <div className="chat-wrap">
          <div className="chat-log" ref={logRef}>
            {state.messages.length === 0 && !state.streaming && <Empty text={t("chat.empty")} glyph="chat" />}
            {state.messages.map((message) => {
              const isUser = message.role === "user";
              const isTool = message.role === "tool";
              if (isTool) return null;
              return (
                <div key={message.id} className={`msg ${isUser ? "me" : "arc"}`}>
                  <div className="msg-avatar">{isUser ? "YOU" : "ARC"}</div>
                  <div className="msg-body">
                    <div className="msg-role">
                      {isUser ? "you" : "a.r.c"}
                      {message.mission_id ? ` · mission ${shortId(message.mission_id, 6)}` : ""}
                      {message.model ? ` · ${message.model}` : ""}
                    </div>
                    <div className="bubble">{message.content}</div>
                  </div>
                </div>
              );
            })}

            {state.streaming && (
              <div className="msg arc">
                <div className="msg-avatar">ARC</div>
                <div className="msg-body">
                  <div className="msg-role">a.r.c · streaming</div>
                  <div className="bubble streaming">{state.streaming}</div>
                </div>
              </div>
            )}

            {state.isThinking && !state.streaming && (
              <div className="msg arc">
                <div className="msg-avatar">ARC</div>
                <div className="msg-body">
                  <div className="msg-role">{thinkingLabel}</div>
                  <div className="bubble" style={{ display: "flex", alignItems: "center", gap: 8 }}>
                    <Spinner />
                    <span className="hint">
                      {state.phase === "execute"
                        ? "running tools — approvals may be requested"
                        : "working through the mission"}
                    </span>
                  </div>
                </div>
              </div>
            )}
          </div>

          <div className="composer">
            <div className="composer-inner">
              <textarea
                value={draft}
                placeholder={t("chat.placeholder")}
                onChange={(event) => setDraft(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && !event.shiftKey) {
                    event.preventDefault();
                    send();
                  }
                }}
              />
              {state.isThinking ? (
                <button className="btn danger" onClick={() => void actions.stopTurn()} title={t("action.stop")}>
                  <Icon name="stop" size={14} />
                </button>
              ) : (
                <button className="btn primary" onClick={send} disabled={!draft.trim()}>
                  <Icon name="play" size={14} /> {t("action.send")}
                </button>
              )}
            </div>
            <div className="row" style={{ marginTop: 8, maxWidth: 960, marginInline: "auto", justifyContent: "space-between" }}>
              <div className="row">
                {state.phase && <Badge tone="violet">{state.phase}</Badge>}
                {state.approvals.length > 0 && (
                  <button className="chip warn" onClick={() => actions.setView("security")}>
                    {state.approvals.length} pending
                  </button>
                )}
              </div>
              <div className="hint">{truncate(state.health ? `${state.health.providers.join(", ")}` : "", 60)}</div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}