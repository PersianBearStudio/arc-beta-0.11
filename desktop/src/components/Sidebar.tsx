import { actions, useStore } from "../lib/store";
import { makeT } from "../lib/i18n";
import { BrandMark } from "./Orb";
import { Icon } from "./ui";
import type { ViewId } from "../lib/types";

interface NavEntry {
  id: ViewId;
  glyph: string;
  labelKey: string;
  badge?: number;
}

interface NavGroup {
  labelKey: string;
  entries: NavEntry[];
}

export function Sidebar() {
  const state = useStore();
  const t = makeT(state.lang);

  const running = state.missions.filter((mission) =>
    ["running", "planning", "verifying", "paused", "awaiting_approval"].includes(mission.status),
  ).length;

  const groups: NavGroup[] = [
    {
      labelKey: "nav.overview",
      entries: [
        { id: "command", glyph: "command", labelKey: "nav.command" },
        { id: "chat", glyph: "chat", labelKey: "nav.chat" },
        { id: "voice", glyph: "voice", labelKey: "nav.voice" },
      ],
    },
    {
      labelKey: "nav.assist",
      entries: [
        { id: "missions", glyph: "missions", labelKey: "nav.missions", badge: running || undefined },
        { id: "plan", glyph: "plan", labelKey: "nav.plan" },
        { id: "tools", glyph: "tools", labelKey: "nav.tools" },
      ],
    },
    {
      labelKey: "nav.intelligence",
      entries: [
        { id: "memory", glyph: "memory", labelKey: "nav.memory" },
        { id: "models", glyph: "models", labelKey: "nav.models" },
      ],
    },
    {
      labelKey: "nav.control",
      entries: [
        { id: "security", glyph: "security", labelKey: "nav.security", badge: state.approvals.length || undefined },
        { id: "projects", glyph: "projects", labelKey: "nav.projects" },
        { id: "reports", glyph: "reports", labelKey: "nav.reports" },
        { id: "settings", glyph: "settings", labelKey: "nav.settings" },
      ],
    },
  ];

  return (
    <aside className="sidebar" aria-label="primary">
      <div className="brand">
        <BrandMark />
        <div>
          <div className="brand-name">A.R.C</div>
          <div className="brand-sub">{t("app.tagline")}</div>
        </div>
      </div>

      {groups.map((group, index) => (
        <nav className="nav-group" key={index} aria-label={group.labelKey}>
          {index > 0 && <div className="nav-label">{t(group.labelKey)}</div>}
          {group.entries.map((entry) => (
            <button
              key={entry.id}
              className="nav-item"
              aria-current={state.view === entry.id ? "page" : undefined}
              onClick={() => actions.setView(entry.id)}
              title={t(entry.labelKey)}
            >
              <Icon name={entry.glyph} />
              <span>{t(entry.labelKey)}</span>
              {entry.badge ? <span className="nav-count">{entry.badge}</span> : null}
            </button>
          ))}
        </nav>
      ))}

      <div className="sidebar-foot">
        <div className="conn">
          <span className={`conn-dot ${state.connection}`} />
          <span>{t(`conn.${state.connection}`)}</span>
        </div>
        <div className="row" style={{ justifyContent: "space-between" }}>
          <span className="mono">{state.health ? `v${state.health.version}` : "—"}</span>
          <button
            className="btn ghost sm"
            onClick={() => actions.setLang(state.lang === "en" ? "fa" : "en")}
            title="switch language"
          >
            {state.lang === "en" ? "فا" : "EN"}
          </button>
        </div>
      </div>
    </aside>
  );
}