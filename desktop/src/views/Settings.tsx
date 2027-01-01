import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../lib/api";
import { actions, useStore } from "../lib/store";
import { makeT } from "../lib/i18n";
import { Icon } from "../components/ui";

/**
 * Model control surface.
 *
 * Four things live here because they answer one question — "is my agent thinking
 * with what I think it is?":
 *
 *   1. Profiles: a named intent (balanced, smart, fast, coding, private) that
 *      rewrites the whole routing table in one click.
 *   2. Per-role chains: which model leads reasoning, coding, fast and vision.
 *   3. Reasoning effort: the setting that decides whether answers arrive at all.
 *   4. Benchmark: proof, because this account carried 33 models of which a handful
 *      ever responded.
 */

interface Profile {
  id: string;
  label: { en: string; fa: string };
  summary: { en: string; fa: string };
  icon: string;
  needs_vision: boolean;
  models: string[];
  missing: string[];
  available: boolean;
  active: boolean;
}

interface CatalogModel {
  ref: string;
  id: string;
  label: string;
  quality: number;
  context_window: number;
  supports_vision: boolean;
  roles: string[];
}

interface Catalog {
  models: CatalogModel[];
  roles: Record<string, string[]>;
  role_names: string[];
  efforts: string[];
  default_effort: string;
}

interface BenchRow {
  ref: string;
  ok: boolean;
  latency_ms: number;
  sample?: string;
  error?: string;
  empty_answer?: boolean;
}

const PROFILE_GLYPH: Record<string, string> = {
  balance: "◐",
  brain: "◆",
  bolt: "⚡",
  code: "‹›",
  shield: "◈",
};

const ROLE_KEYS: Record<string, { name: string; hint: string }> = {
  reasoning: { name: "models.roleReasoning", hint: "models.roleReasoningHint" },
  coding: { name: "models.roleCoding", hint: "models.roleCodingHint" },
  fast: { name: "models.roleFast", hint: "models.roleFastHint" },
  vision: { name: "models.roleVision", hint: "models.roleVisionHint" },
};

const EFFORT_KEYS: Record<string, string> = {
  none: "models.effortNone",
  low: "models.effortLow",
  high: "models.effortHigh",
};

function shortRef(ref: string): string {
  return ref.split("/").filter(Boolean).pop() ?? ref;
}

export function Settings({ onOpenSettings }: { onOpenSettings: () => void }) {
  const state = useStore();
  const t = makeT(state.lang);
  const fa = state.lang === "fa";

  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [active, setActive] = useState<string | null>(null);
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [effort, setEffort] = useState("none");
  const [busy, setBusy] = useState<string | null>(null);
  const [bench, setBench] = useState<BenchRow[] | null>(null);
  const [benchBusy, setBenchBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);

  const load = useCallback(async () => {
    try {
      const [profileBody, catalogBody] = await Promise.all([api.profiles(), api.modelCatalog()]);
      setProfiles(profileBody.profiles ?? []);
      setActive(profileBody.active ?? null);
      setCatalog({
        models: catalogBody.models ?? [],
        roles: catalogBody.roles ?? {},
        role_names: catalogBody.role_names ?? ["reasoning", "coding", "fast", "vision"],
        efforts: catalogBody.efforts ?? ["none", "low", "high"],
        default_effort: catalogBody.default_effort ?? "none",
      });
      setEffort(catalogBody.default_effort ?? "none");
      setError(null);
      setLoaded(true);
    } catch (err) {
      setError(String(err instanceof Error ? err.message : err));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const choose = async (id: string) => {
    setBusy(id);
    try {
      await api.applyProfile(id);
      await load();
    } catch (err) {
      setError(String(err instanceof Error ? err.message : err));
    } finally {
      setBusy(null);
    }
  };

  const setRole = async (role: string, ref: string, order: "lead" | "remove") => {
    if (!catalog) return;
    const current = catalog.roles[role] ?? [];
    const next =
      order === "lead"
        ? [ref, ...current.filter((item) => item !== ref)]
        : current.filter((item) => item !== ref);
    setBusy(`role:${role}`);
    try {
      await api.setRole(role, next);
      await load();
    } catch (err) {
      setError(String(err instanceof Error ? err.message : err));
    } finally {
      setBusy(null);
    }
  };

  const changeEffort = async (level: string) => {
    setBusy(`effort:${level}`);
    try {
      await api.setEffort(level);
      setEffort(level);
    } catch (err) {
      setError(String(err instanceof Error ? err.message : err));
    } finally {
      setBusy(null);
    }
  };

  const runBenchmark = async () => {
    setBenchBusy(true);
    setError(null);
    try {
      const body = await api.benchmark();
      setBench(body.results ?? []);
    } catch (err) {
      setError(String(err instanceof Error ? err.message : err));
    } finally {
      setBenchBusy(false);
    }
  };

  const current = useMemo(() => profiles.find((p) => p.id === active), [profiles, active]);
  const manualModels = useMemo(() => {
    const refs = new Set<string>();
    for (const role of catalog?.role_names ?? []) {
      for (const ref of catalog?.roles?.[role] ?? []) refs.add(ref);
    }
    return [...refs];
  }, [catalog]);
  const workingCount = bench ? bench.filter((row) => row.ok).length : null;
  const visionModels = useMemo(
    () => (catalog?.models ?? []).filter((model) => model.supports_vision),
    [catalog],
  );

  return (
    <>
      <header className="shell-bar">
        <div className="shell-id">
          <button
            className="icon-btn back-arrow"
            onClick={() => actions.setView("chat")}
            title={t("models.back")}
            aria-label={t("models.back")}
          >
            <Icon name="arrow" size={16} />
          </button>
          <span className="shell-title">{t("models.title")}</span>
        </div>
        <div className="shell-actions">
          <button className="ghost-btn sm" onClick={() => void load()}>
            {t("action.refresh")}
          </button>
          <button
            className="icon-btn"
            onClick={onOpenSettings}
            title={t("home.settings")}
            aria-label={t("home.settings")}
          >
            <Icon name="settings" size={16} />
          </button>
        </div>
      </header>

      <div className="page">
        <header className="page-head">
          <div>
            <h1 className="page-title">{t("models.title")}</h1>
            <p className="page-sub">{t("models.subtitle")}</p>
          </div>
        </header>

        {error && <div className="shell-error page-error">{error}</div>}

        {current && (
          <section className="card">
            <div className="card-head">
              <div>
                <div className="card-title">{t("models.activeProfile")}</div>
                <div className="card-sub">{fa ? current.label.fa : current.label.en}</div>
              </div>
              <div className="card-actions">
                <span className="badge ok">{t("models.active")}</span>
              </div>
            </div>
            <div className="card-body">
              <div className="chip-row">
                {current.models.map((ref) => (
                  <span key={ref} className="artifact-chip" title={ref}>
                    {shortRef(ref)}
                  </span>
                ))}
              </div>
            </div>
          </section>
        )}

        {!current && catalog && (
          <section className="card">
            <div className="card-head">
              <div>
                <div className="card-title">{t("models.activeProfile")}</div>
                <div className="card-sub">{t("models.manual")}</div>
              </div>
              <div className="card-actions">
                <span className="badge violet">{t("models.manualBadge")}</span>
              </div>
            </div>
            <div className="card-body">
              <div className="chip-row">
                {manualModels.map((ref) => (
                  <span key={ref} className="artifact-chip" title={ref}>
                    {shortRef(ref)}
                  </span>
                ))}
              </div>
            </div>
          </section>
        )}

        <h2 className="section-title">{t("models.profiles")}</h2>
        {!loaded && !error && <div className="page-loading">{t("common.loading")}</div>}
        <div className="profile-grid">
          {profiles.map((profile) => {
            const isActive = profile.id === active;
            const disabled = !profile.available || busy === profile.id;
            return (
              <button
                key={profile.id}
                className={`profile-card ${isActive ? "active" : ""} ${!profile.available ? "disabled" : ""}`}
                onClick={() => void choose(profile.id)}
                disabled={disabled || isActive}
              >
                <div className="profile-top">
                  <span className="profile-glyph" aria-hidden="true">
                    {PROFILE_GLYPH[profile.icon] ?? "◆"}
                  </span>
                  <span className="profile-name">{fa ? profile.label.fa : profile.label.en}</span>
                  {isActive && <span className="badge ok">{t("models.on")}</span>}
                  {profile.needs_vision && (
                    <span className="badge violet" title={t("models.needsVision")}>
                      👁
                    </span>
                  )}
                  {busy === profile.id && <span className="spinner" />}
                </div>
                <p className="profile-summary">{fa ? profile.summary.fa : profile.summary.en}</p>
                {!profile.available && (
                  <p className="profile-missing">
                    {t("models.notConfigured")}
                    {profile.missing.map(shortRef).join("، ")}
                  </p>
                )}
              </button>
            );
          })}
        </div>

        <h2 className="section-title">{t("models.modelPerRole")}</h2>
        <section className="card">
          <div className="card-body flush">
            {(catalog?.role_names ?? []).map((role) => {
              const keys = ROLE_KEYS[role];
              const chain = catalog?.roles?.[role] ?? [];
              const options = role === "vision" ? visionModels : catalog?.models ?? [];
              return (
                <div key={role} className="role-row">
                  <div className="role-head">
                    <span className="role-name">{keys ? t(keys.name) : role}</span>
                    <span className="role-hint">{keys ? t(keys.hint) : ""}</span>
                    {busy === `role:${role}` && <span className="spinner" />}
                  </div>
                  <div className="role-chain">
                    {chain.length === 0 && <span className="role-empty">{t("models.none")}</span>}
                    {chain.map((ref, index) => (
                      <span key={ref} className={`role-chip ${index === 0 ? "lead" : ""}`} title={ref}>
                        {index === 0 && <b aria-hidden="true">●</b>}
                        {shortRef(ref)}
                        <button
                          className="role-remove"
                          onClick={() => void setRole(role, ref, "remove")}
                          aria-label={t("action.delete")}
                          title={t("action.delete")}
                        >
                          ✕
                        </button>
                      </span>
                    ))}
                  </div>
                  <select
                    className="role-select"
                    value=""
                    onChange={(event) => {
                      if (event.target.value) void setRole(role, event.target.value, "lead");
                    }}
                    title={t("models.addTitle")}
                    aria-label={t("models.addTitle")}
                  >
                    <option value="">{t("models.addModel")}</option>
                    {options
                      .filter((model) => !chain.includes(model.ref))
                      .map((model) => (
                        <option key={model.ref} value={model.ref}>
                          {model.label}
                        </option>
                      ))}
                  </select>
                </div>
              );
            })}
          </div>
        </section>

        <h2 className="section-title">{t("models.effort")}</h2>
        <section className="card">
          <div className="card-body">
            <div className="sheet-row" style={{ borderBlockEnd: 0 }}>
              <span>{t("models.effortLabel")}</span>
              <div className="seg">
                {(catalog?.efforts ?? ["none", "low", "high"]).map((level) => (
                  <button
                    key={level}
                    className={effort === level ? "active" : ""}
                    onClick={() => void changeEffort(level)}
                    disabled={busy === `effort:${level}`}
                  >
                    {EFFORT_KEYS[level] ? t(EFFORT_KEYS[level]) : level}
                  </button>
                ))}
              </div>
            </div>
            <p className="sheet-note">{t("models.effortNote")}</p>
          </div>
        </section>

        <h2 className="section-title">{t("models.health")}</h2>
        <section className="card">
          <div className="card-head">
            <div>
              <div className="card-title">{t("models.liveBench")}</div>
              <div className="card-sub">
                {bench
                  ? t("models.benchResult")
                      .replace("{n}", String(workingCount ?? 0))
                      .replace("{total}", String(bench.length))
                  : t("models.benchSub")}
              </div>
            </div>
            <div className="card-actions">
              <button className="solid-btn" onClick={() => void runBenchmark()} disabled={benchBusy}>
                {benchBusy ? <span className="spinner" /> : t("models.benchRun")}
              </button>
            </div>
          </div>
          <div className="card-body flush">
            {bench === null && (
              <div className="empty">
                <div className="empty-glyph" aria-hidden="true">
                  <Icon name="activity" size={30} />
                </div>
                <div>{t("models.benchEmpty")}</div>
              </div>
            )}
            {bench?.map((row) => (
              <div key={row.ref} className="bench-row">
                <span className={`bench-dot ${row.ok ? "ok" : "bad"}`} aria-hidden="true" />
                <div className="bench-main">
                  <div className="bench-name">{shortRef(row.ref)}</div>
                  <div className="bench-meta">
                    {row.ok ? row.sample : row.error}
                    {row.empty_answer && t("models.emptyAnswer")}
                  </div>
                </div>
                <span className="bench-time">{row.latency_ms} ms</span>
              </div>
            ))}
          </div>
        </section>

        <h2 className="section-title">{t("models.prefs")}</h2>
        <section className="card">
          <div className="card-body">
            <div className="sheet-row">
              <span>{t("home.language")}</span>
              <div className="seg">
                <button className={state.lang === "fa" ? "active" : ""} onClick={() => actions.setLang("fa")}>
                  فارسی
                </button>
                <button className={state.lang === "en" ? "active" : ""} onClick={() => actions.setLang("en")}>
                  English
                </button>
              </div>
            </div>
            <div className="sheet-row">
              <span>{t("home.spokenReplies")}</span>
              <button
                className={`switch ${state.speakReplies ? "on" : ""}`}
                onClick={() => actions.setSpeakReplies(!state.speakReplies)}
                aria-pressed={state.speakReplies}
                aria-label={t("home.spokenReplies")}
              >
                <i />
              </button>
            </div>
            <div className="sheet-row">
              <span>{t("voice.narrate")}</span>
              <button
                className={`switch ${state.voiceNarration ? "on" : ""}`}
                onClick={() => actions.setVoiceNarration(!state.voiceNarration)}
                aria-pressed={state.voiceNarration}
                aria-label={t("voice.narrate")}
              >
                <i />
              </button>
            </div>
            <div className="sheet-row">
              <span>{t("home.showReasoning")}</span>
              <button
                className={`switch ${state.showReasoning ? "on" : ""}`}
                onClick={() => actions.setShowReasoning(!state.showReasoning)}
                aria-pressed={state.showReasoning}
                aria-label={t("home.showReasoning")}
              >
                <i />
              </button>
            </div>
            <div className="sheet-row">
              <span>{t("home.vision")}</span>
              <button
                className={`switch ${state.appSettings?.vision?.allow_cloud_upload ? "on" : ""}`}
                onClick={() =>
                  void actions.patchSettings({
                    vision_allow_cloud_upload: !state.appSettings?.vision?.allow_cloud_upload,
                  })
                }
                aria-label={t("home.vision")}
              >
                <i />
              </button>
            </div>
            <p className="sheet-note">{t("home.visionNote")}</p>
          </div>
        </section>
      </div>
    </>
  );
}
