import { useState } from "react";
import { Badge, Bar, Card, Empty, Field, Icon, Stat } from "../components/ui";
import { actions, useStore } from "../lib/store";
import { makeT } from "../lib/i18n";
import { relativeTime, truncate } from "../lib/format";

export function MemoryView() {
  const state = useStore();
  const t = makeT(state.lang);
  const [query, setQuery] = useState("");
  const [draft, setDraft] = useState("");
  const [kind, setKind] = useState("fact");
  const [title, setTitle] = useState("");
  const [salience, setSalience] = useState(6);
  const [prefKey, setPrefKey] = useState("");
  const [prefValue, setPrefValue] = useState("");

  const storage = state.memoryStats?.storage;
  const embeddings = state.memoryStats?.embeddings;
  const notes = state.notes;

  const add = () => {
    if (!draft.trim()) return;
    void actions.addNote({ content: draft.trim(), kind, title, salience: salience / 10 });
    setDraft("");
    setTitle("");
  };

  return (
    <div className="view">
      <div className="grid four">
        <Card><Stat value={notes.length} label="notes" hint="in working set" /></Card>
        <Card><Stat value={storage?.tables?.messages ?? 0} label="messages" hint="conversation turns" /></Card>
        <Card><Stat value={storage?.tables?.experiences ?? 0} label="experiences" hint="learned strategies" /></Card>
        <Card>
          <Stat
            value={embeddings?.dim ?? "—"}
            label="embedding dim"
            hint={embeddings?.semantic_quality === "semantic" ? "neural" : "lexical hashing"}
          />
        </Card>
      </div>

      <Card
        title={t("memory.search")}
        sub="Hybrid recall: BM25 keywords fused with vector similarity, then reranked."
        actions={
          <div className="row">
            <button className="btn sm" onClick={() => void actions.decayMemory()}>apply decay</button>
            <button className="btn sm ghost" onClick={() => void actions.loadMemory()}>
              <Icon name="refresh" size={13} />
            </button>
          </div>
        }
      >
        <div className="row">
          <input
            className="input"
            style={{ flex: 1 }}
            placeholder="e.g. which port does the server use?"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") void actions.searchMemory(query);
            }}
          />
          <button className="btn" onClick={() => void actions.searchMemory(query)}>
            <Icon name="search" size={14} /> {t("action.search")}
          </button>
        </div>
        {state.memoryHits.length > 0 && (
          <div className="list" style={{ marginTop: 12 }}>
            {state.memoryHits.map((hit) => (
              <div key={hit.note.id} className="list-item">
                <Badge tone="violet">{hit.note.kind}</Badge>
                <div className="list-main">
                  <div className="list-title">{hit.note.content}</div>
                  <div className="list-sub">
                    score {hit.score.toFixed(3)} · similarity {hit.similarity.toFixed(2)} · {hit.reasons.join(" ")}
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
        {embeddings && (
          <p className="hint" style={{ marginTop: 12 }}>
            {embeddings.note}
          </p>
        )}
      </Card>

      <div className="grid" style={{ gridTemplateColumns: "1.4fr 1fr", alignItems: "start" }}>
        <Card title={t("nav.memory")} sub={`${notes.length} notes`} flush>
          {notes.length === 0 ? (
            <Empty text={t("memory.empty")} glyph="memory" />
          ) : (
            <div style={{ maxHeight: "52vh", overflowY: "auto" }}>
              <table className="table">
                <thead>
                  <tr>
                    <th>note</th>
                    <th>{t("memory.salience")}</th>
                    <th>used</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {notes.map((note) => (
                    <tr key={note.id}>
                      <td>
                        <div className="row" style={{ gap: 6 }}>
                          <Badge tone="dim">{note.kind}</Badge>
                          {note.pinned ? <Badge tone="ok">pinned</Badge> : null}
                        </div>
                        <div style={{ marginTop: 4, color: "var(--ink)" }}>{truncate(note.content, 160)}</div>
                        <div className="mono">{relativeTime(note.updated_at)} · scope {note.scope}</div>
                      </td>
                      <td style={{ width: 90 }}>
                        <div className="mono">{note.salience.toFixed(2)}</div>
                        <Bar value={note.salience} />
                      </td>
                      <td className="mono">{note.use_count}</td>
                      <td>
                        <div className="row" style={{ gap: 4 }}>
                          <button className="btn ghost sm" title="pin" onClick={() => void actions.pinNote(note)}>
                            {note.pinned ? "★" : "☆"}
                          </button>
                          <button className="btn ghost sm" title="delete" onClick={() => void actions.deleteNote(note.id)}>
                            <Icon name="trash" size={12} />
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        <div className="grid" style={{ gap: 16 }}>
          <Card title={t("memory.add")} sub="Stored notes are deduplicated and reinforced.">
            <div className="grid" style={{ gap: 10 }}>
              <Field label="content">
                <textarea className="textarea" style={{ minHeight: 70 }} value={draft} onChange={(event) => setDraft(event.target.value)} />
              </Field>
              <div className="row">
                <select className="select" style={{ flex: 1 }} value={kind} onChange={(event) => setKind(event.target.value)}>
                  {["fact", "preference", "decision", "lesson", "project", "note"].map((option) => (
                    <option key={option} value={option}>{option}</option>
                  ))}
                </select>
                <input className="input" style={{ flex: 1 }} placeholder="title (optional)" value={title} onChange={(event) => setTitle(event.target.value)} />
              </div>
              <Field label={`salience · ${salience}`}>
                <input type="range" min={1} max={10} value={salience} onChange={(event) => setSalience(Number(event.target.value))} />
              </Field>
              <button className="btn primary" onClick={add} disabled={!draft.trim()}>
                <Icon name="plus" size={14} /> {t("action.add")}
              </button>
            </div>
          </Card>

          <Card title="Preferences" sub="Key/value facts the agent may consult." flush>
            {state.preferences.length === 0 ? (
              <Empty text="No preferences stored." glyph="settings" />
            ) : (
              <div className="list">
                {state.preferences.map((preference: any) => (
                  <div key={preference.key} className="list-item">
                    <div className="list-main">
                      <div className="list-title mono">{preference.key}</div>
                      <div className="list-sub">{String(preference.value)} · confidence {preference.confidence}</div>
                    </div>
                  </div>
                ))}
              </div>
            )}
            <div className="card-body">
              <div className="row">
                <input className="input" style={{ flex: 1 }} placeholder="key" value={prefKey} onChange={(event) => setPrefKey(event.target.value)} />
                <input className="input" style={{ flex: 1 }} placeholder="value" value={prefValue} onChange={(event) => setPrefValue(event.target.value)} />
                <button
                  className="btn sm"
                  disabled={!prefKey.trim()}
                  onClick={() => { void actions.setPreference(prefKey.trim(), prefValue); setPrefKey(""); setPrefValue(""); }}
                >
                  set
                </button>
              </div>
            </div>
          </Card>
        </div>
      </div>
    </div>
  );
}