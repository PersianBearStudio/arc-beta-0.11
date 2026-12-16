import { useState } from "react";
import { Badge, Card, Empty, Icon, Spinner } from "../components/ui";
import { actions, useStore } from "../lib/store";
import { makeT } from "../lib/i18n";
import { dateTime, shortId, truncate } from "../lib/format";

export function ProjectsView() {
  const state = useStore();
  const t = makeT(state.lang);
  const [path, setPath] = useState("");
  const [name, setName] = useState("");

  const add = () => {
    if (!path.trim()) return;
    void actions.addProject(path.trim(), name.trim());
    setPath("");
    setName("");
  };

  return (
    <div className="view">
      <Card title={t("nav.projects")} sub="Registered workspaces. Detection reads the manifests, it does not guess.">
        <div className="row">
          <input className="input" style={{ flex: 2 }} placeholder="C:\\Users\\you\\Downloads\\my-project" value={path} onChange={(event) => setPath(event.target.value)} />
          <input className="input" style={{ flex: 1 }} placeholder="name (optional)" value={name} onChange={(event) => setName(event.target.value)} />
          <button className="btn primary" onClick={add} disabled={!path.trim()}>
            <Icon name="plus" size={14} /> {t("action.add")}
          </button>
        </div>
        <p className="hint" style={{ marginTop: 8 }}>
          Paths must sit inside the sandbox roots shown in Security. The directory must exist.
        </p>
      </Card>

      {state.projects.length === 0 ? (
        <Card>
          <Empty text="No projects registered yet." glyph="projects" />
        </Card>
      ) : (
        <div className="grid two">
          {state.projects.map((project) => (
            <Card
              key={project.id}
              title={project.name}
              sub={`${shortId(project.id)} · ${project.kind || "not analysed"}`}
              actions={
                <div className="row">
                  <button className="btn sm" onClick={() => void actions.detectProject(project.id)} disabled={Boolean(state.busy[`detect:${project.id}`])}>
                    {state.busy[`detect:${project.id}`] ? <Spinner /> : <Icon name="search" size={13} />} analyse
                  </button>
                  <button className="btn sm ghost" onClick={() => void actions.removeProject(project.id)}>
                    <Icon name="trash" size={13} />
                  </button>
                </div>
              }
            >
              <div className="mono truncate" style={{ marginBottom: 10 }}>{project.path}</div>
              <div className="row">
                {(project.stack ?? []).length === 0 ? (
                  <Badge tone="dim">no stack detected</Badge>
                ) : (
                  project.stack.map((item) => <Badge key={item} tone="violet">{item}</Badge>)
                )}
              </div>
              {project.description && <p style={{ marginTop: 10, fontSize: 12.5, color: "var(--ink-2)" }}>{project.description}</p>}
              <div className="hint" style={{ marginTop: 10 }}>
                opened {dateTime(project.last_opened ?? project.updated_at)} · {truncate(JSON.stringify(project.meta ?? {}), 80)}
              </div>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}