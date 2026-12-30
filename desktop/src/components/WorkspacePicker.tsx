import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../lib/api";
import { actions, useStore } from "../lib/store";
import { makeT } from "../lib/i18n";
import { Icon } from "./ui";

/**
 * Folder browser for the agent's working folder.
 *
 * The server lists only directories (`GET /api/fs/dirs`), so the picker can walk
 * the disk without exposing file contents. Confirming writes `workspace_dir`
 * through the settings API, which persists it to `config/arc.local.toml`.
 */
export function WorkspacePicker({ open, onClose }: { open: boolean; onClose: () => void }) {
  const state = useStore();
  const t = makeT(state.lang);
  const [path, setPath] = useState("");
  const [input, setInput] = useState("");
  const [data, setData] = useState<any | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  const load = useCallback(async (target?: string) => {
    setLoading(true);
    setError(null);
    try {
      const result = await api.listDirs(target);
      setData(result);
      setPath(result.path);
      setInput(result.path);
    } catch (err: any) {
      setError(String(err?.message || err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!open) return;
    const current = String(state.appSettings?.workspace_dir || "").trim();
    void load(current || undefined);
    const timer = window.setTimeout(() => inputRef.current?.focus(), 120);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  const segments = useMemo(() => {
    if (!path) return [] as { label: string; path: string }[];
    const parts = path.split(/[\\/]+/).filter(Boolean);
    const out: { label: string; path: string }[] = [];
    let acc = "";
    parts.forEach((part, index) => {
      if (index === 0 && /^[A-Za-z]:$/.test(part)) {
        acc = `${part}\\`;
        out.push({ label: part, path: acc });
      } else {
        acc = acc ? `${acc.replace(/[\\/]+$/, "")}\\${part}` : part;
        out.push({ label: part, path: acc });
      }
    });
    return out;
  }, [path]);

  const confirm = async () => {
    if (!path || saving) return;
    setSaving(true);
    const ok = await actions.setWorkspace(path);
    setSaving(false);
    if (ok) onClose();
  };

  const resetDefault = async () => {
    if (saving) return;
    setSaving(true);
    const ok = await actions.setWorkspace("");
    setSaving(false);
    if (ok) onClose();
  };

  if (!open) return null;

  const workspaceNow = String(state.appSettings?.workspace_dir || "").trim();
  const isDefault = !workspaceNow;

  return (
    <div className="ws-overlay" role="dialog" aria-modal="true" aria-label={t("ws.title")} onMouseDown={onClose}>
      <div className="ws-modal" onMouseDown={(event) => event.stopPropagation()}>
        <header className="ws-head">
          <span className="ws-head-icon" aria-hidden="true">
            <Icon name="folder" size={18} />
          </span>
          <div className="ws-head-text">
            <div className="ws-title">{t("ws.title")}</div>
            <div className="ws-sub">{t("ws.subtitle")}</div>
          </div>
          <button className="icon-btn" onClick={onClose} aria-label={t("ws.close")} title={t("ws.close")}>
            <Icon name="close" size={16} />
          </button>
        </header>

        <div className="ws-pathbar">
          <button
            className="ws-up"
            onClick={() => data?.parent && void load(data.parent)}
            disabled={!data?.parent || loading}
            title={t("ws.up")}
            aria-label={t("ws.up")}
          >
            <Icon name="arrow" size={15} />
          </button>
          <input
            ref={inputRef}
            className="ws-input"
            value={input}
            onChange={(event) => setInput(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                void load(input.trim() || undefined);
              }
            }}
            placeholder="C:\\Users\\…"
            spellCheck={false}
            dir="ltr"
          />
          <button className="ws-go" onClick={() => void load(input.trim() || undefined)} disabled={loading}>
            {t("ws.go")}
          </button>
        </div>

        {segments.length > 0 && (
          <div className="ws-crumbs" dir="ltr">
            {segments.map((segment, index) => (
              <span key={segment.path} className="ws-crumb-wrap">
                {index > 0 && <span className="ws-crumb-sep">/</span>}
                <button
                  className={`ws-crumb ${index === segments.length - 1 ? "on" : ""}`}
                  onClick={() => void load(segment.path)}
                >
                  {segment.label}
                </button>
              </span>
            ))}
          </div>
        )}

        <div className="ws-quick">
          <span className="ws-quick-label">{t("ws.quick")}</span>
          {(data?.quick ?? []).map((item: any) => (
            <button key={item.path} className="ws-chip" onClick={() => void load(item.path)} title={item.path}>
              <Icon name="folder" size={12} />
              {item.name}
            </button>
          ))}
          {(data?.drives ?? []).map((drive: string) => (
            <button key={drive} className="ws-chip mono" onClick={() => void load(drive)} title={drive}>
              {drive}
            </button>
          ))}
          <button
            className={`ws-chip ${isDefault ? "on" : ""}`}
            onClick={() => void load(undefined)}
            title={t("ws.default")}
          >
            <Icon name="sparkles" size={12} />
            {t("ws.default")}
          </button>
        </div>

        <div className="ws-list" role="listbox" aria-label={t("ws.title")}>
          {loading && (
            <div className="ws-state">
              <span className="spinner" />
              {t("ws.loading")}
            </div>
          )}
          {!loading && error && (
            <div className="ws-state bad">
              <Icon name="alert" size={15} />
              <span>
                {t("ws.error")}
                <br />
                <code>{error}</code>
              </span>
            </div>
          )}
          {!loading && !error && (data?.dirs ?? []).length === 0 && (
            <div className="ws-state">{t("ws.empty")}</div>
          )}
          {!loading &&
            !error &&
            (data?.dirs ?? []).map((dir: any) => (
              <button
                key={dir.path}
                className="ws-row"
                role="option"
                aria-selected={false}
                onClick={() => void load(dir.path)}
                title={dir.path}
              >
                <span className="ws-row-icon" aria-hidden="true">
                  <Icon name="folder" size={15} />
                </span>
                <span className="ws-row-name">{dir.name}</span>
                <span className="ws-row-go" aria-hidden="true">
                  <Icon name="chevron" size={13} />
                </span>
              </button>
            ))}
        </div>

        <footer className="ws-foot">
          <div className="ws-selected">
            <span className="ws-selected-label">{t("ws.selected")}</span>
            <code className="ws-selected-path" dir="ltr" title={path}>
              {path || "—"}
            </code>
          </div>
          <div className="ws-actions">
            <button className="ghost-btn" onClick={() => void resetDefault()} disabled={saving}>
              {t("ws.default")}
            </button>
            <button className="ghost-btn" onClick={onClose} disabled={saving}>
              {t("action.cancel")}
            </button>
            <button className="solid-btn ws-confirm" onClick={() => void confirm()} disabled={saving || !path}>
              {saving ? <span className="spinner" /> : <Icon name="check" size={14} />}
              {t("ws.select")}
            </button>
          </div>
        </footer>
      </div>
    </div>
  );
}
