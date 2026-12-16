import { useMemo, useState } from "react";
import { Badge, Card, Empty, Icon, Modal, Spinner } from "../components/ui";
import { actions, useStore } from "../lib/store";
import { makeT } from "../lib/i18n";
import { prettyJson, relativeTime, shortId, truncate } from "../lib/format";
import type { ToolInfo } from "../lib/types";

export function ToolsView() {
  const state = useStore();
  const t = makeT(state.lang);
  const [filter, setFilter] = useState("");
  const [selected, setSelected] = useState<ToolInfo | null>(null);
  const [argsText, setArgsText] = useState("{}");
  const [result, setResult] = useState<any>(null);
  const [tab, setTab] = useState<"inventory" | "history">("inventory");

  const tools = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    const list = needle
      ? state.tools.filter(
          (tool) =>
            tool.name.includes(needle) ||
            tool.summary.toLowerCase().includes(needle) ||
            tool.tags.some((tag) => tag.includes(needle)),
        )
      : state.tools;
    return [...list].sort((a, b) => Number(b.available) - Number(a.available) || a.name.localeCompare(b.name));
  }, [state.tools, filter]);

  const openTool = (tool: ToolInfo) => {
    setSelected(tool);
    const required: string[] = (tool.parameters?.required as string[]) ?? [];
    const example: Record<string, unknown> = {};
    for (const key of required) example[key] = "";
    setArgsText(JSON.stringify(example, null, 2));
    setResult(null);
  };

  const run = async (dryRun: boolean) => {
    if (!selected) return;
    let parsed: Record<string, unknown>;
    try {
      parsed = JSON.parse(argsText || "{}");
    } catch (error) {
      setResult({ ok: false, error: `invalid JSON: ${String(error)}` });
      return;
    }
    const outcome = await actions.runTool(selected.name, parsed, dryRun);
    setResult(outcome);
    if (!dryRun) void actions.loadTools();
  };

  return (
    <div className="view">
      <Card
        title={t("nav.tools")}
        sub={`${state.tools.length} registered · ${state.tools.filter((tool) => tool.available).length} available · ${state.toolStats?.aggregate?.calls ?? 0} calls recorded`}
        actions={
          <div className="row">
            <button className={`btn sm ${tab === "inventory" ? "primary" : "ghost"}`} onClick={() => setTab("inventory")}>
              inventory
            </button>
            <button className={`btn sm ${tab === "history" ? "primary" : "ghost"}`} onClick={() => { setTab("history"); void actions.loadTools(); }}>
              history
            </button>
            <input className="input sm" style={{ width: 180, height: 30 }} placeholder="filter…" value={filter} onChange={(event) => setFilter(event.target.value)} />
          </div>
        }
        flush
      >
        {tab === "inventory" ? (
          tools.length === 0 ? (
            <Empty text="No tools match that filter." glyph="tools" />
          ) : (
            <div style={{ maxHeight: "62vh", overflowY: "auto" }}>
              <table className="table">
                <thead>
                  <tr>
                    <th>tool</th>
                    <th>purpose</th>
                    <th>risk</th>
                    <th>state</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {tools.map((tool) => (
                    <tr key={tool.name}>
                      <td className="mono" style={{ color: "var(--ink)" }}>{tool.name}</td>
                      <td className="truncate" style={{ maxWidth: 340 }}>{tool.summary}</td>
                      <td>
                        <Badge tone={tool.risk}>{tool.risk}</Badge>
                      </td>
                      <td>
                        {tool.available ? (
                          <Badge tone="ok">{tool.approval_required ? "approval" : "ready"}</Badge>
                        ) : (
                          <Badge tone="critical">blocked</Badge>
                        )}
                      </td>
                      <td>
                        <button className="btn ghost sm" onClick={() => openTool(tool)}>
                          open
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        ) : state.toolHistory.length === 0 ? (
          <Empty text="No tool calls recorded yet." glyph="reports" />
        ) : (
          <div style={{ maxHeight: "62vh", overflowY: "auto" }}>
            <table className="table">
              <thead>
                <tr>
                  <th>when</th>
                  <th>tool</th>
                  <th>risk</th>
                  <th>result</th>
                  <th>ms</th>
                  <th>mission</th>
                </tr>
              </thead>
              <tbody>
                {state.toolHistory.map((call) => (
                  <tr key={call.id}>
                    <td className="mono">{relativeTime(call.created_at)}</td>
                    <td className="mono" style={{ color: "var(--ink)" }}>{call.tool}</td>
                    <td><Badge tone={(call.risk as any) ?? "low"}>{call.risk}</Badge></td>
                    <td className="truncate" style={{ maxWidth: 320, color: call.ok ? "var(--ink-2)" : "#ffb3c4" }}>
                      {truncate(call.error || call.output || "—", 120)}
                    </td>
                    <td className="mono">{call.duration_ms?.toFixed(0)}</td>
                    <td className="mono">{shortId(call.mission_id, 6)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {selected && (
        <Modal title={`${selected.name}`} onClose={() => setSelected(null)} width={720}>
          <div className="row" style={{ marginBottom: 12 }}>
            <Badge tone={selected.risk}>{selected.risk}</Badge>
            <Badge tone="dim">{selected.reversibility}</Badge>
            {selected.requires.map((capability) => (
              <Badge key={capability} tone={state.policy?.capabilities?.[capability]?.enabled ? "ok" : "critical"}>
                {capability}
              </Badge>
            ))}
            <span className="hint">{selected.timeout_s}s timeout</span>
          </div>
          <p style={{ marginTop: 0, fontSize: 13, color: "var(--ink-2)" }}>{selected.summary}</p>

          <div className="field">
            <span className="label">{t("tool.args")}</span>
            <textarea className="textarea" value={argsText} onChange={(event) => setArgsText(event.target.value)} rows={8} />
          </div>

          <div className="row" style={{ marginTop: 12 }}>
            <button className="btn" onClick={() => void run(true)} disabled={Boolean(state.busy[`tool:${selected.name}`])}>
              {t("action.dryrun")}
            </button>
            <button className="btn primary" onClick={() => void run(false)} disabled={Boolean(state.busy[`tool:${selected.name}`]) || !selected.available}>
              {state.busy[`tool:${selected.name}`] ? <Spinner /> : <Icon name="play" size={14} />} {t("action.run")}
            </button>
            {selected.approval_required && <span className="hint">this tool will request your approval</span>}
          </div>

          {result && (
            <div style={{ marginTop: 14 }}>
              <div className="row">
                <Badge tone={result.ok ? "ok" : "critical"}>{result.ok ? "success" : "failure"}</Badge>
                <span className="mono">{result.duration_ms?.toFixed(0)}ms</span>
              </div>
              <pre className="step-result" style={{ maxHeight: 300, marginTop: 8 }}>
                {result.ok ? prettyJson(result.data && Object.keys(result.data).length ? result.data : result.output) : result.error}
              </pre>
            </div>
          )}
        </Modal>
      )}
    </div>
  );
}