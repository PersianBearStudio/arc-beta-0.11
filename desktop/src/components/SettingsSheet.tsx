import { useEffect, useState } from "react";
import { Icon } from "./ui";
import { actions, useStore } from "../lib/store";
import { makeT } from "../lib/i18n";

/** The small settings sheet: preferences that are not "which model" (that is the Models page). */
export function SettingsSheet({ onClose }: { onClose: () => void }) {
  const state = useStore();
  const t = makeT(state.lang);
  const fa = state.lang === "fa";

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const cursorOn = Boolean(state.cursor?.enabled ?? state.appSettings?.cursor?.enabled);
  const workspace = String(state.appSettings?.workspace_dir || "");
  const [folder, setFolder] = useState(workspace);
  useEffect(() => setFolder(workspace), [workspace]);
  const confirmFolder = () => {
    const value = folder.trim();
    if (!value) return;
    void actions.patchSettings({ workspace_dir: value });
  };
  const model =
    state.routing?.roles?.reasoning?.[0]?.ref ??
    state.routing?.reasoning?.[0] ??
    state.providerList.find((p: any) => p.kind === "nvidia")?.models?.[0]?.id ??
    (fa ? "مدلی نیست" : "no model");
  const shortModel = String(model).split("/").pop() ?? String(model);

  return (
    <div className="sheet-backdrop" onClick={onClose}>
      <div
        className="sheet"
        onClick={(event) => event.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-label={t("home.settings")}
      >
        <div className="sheet-grip" />
        <div className="sheet-head">
          <h2 className="sheet-title">{t("home.settings")}</h2>
          <button className="icon-btn" onClick={onClose} aria-label={fa ? "بستن" : "Close"}>
            <Icon name="close" size={16} />
          </button>
        </div>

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

        <div className="sheet-row">
          <span>{t("home.cursorMode")}</span>
          <button
            className={`switch ${cursorOn ? "on" : ""}`}
            onClick={() => void actions.toggleCursorMode(!cursorOn)}
            aria-pressed={cursorOn}
            aria-label={t("home.cursorMode")}
          >
            <i />
          </button>
        </div>
        <p className="sheet-note">{t("home.cursorNote")}</p>

        <div className="sheet-row sheet-row-folder">
          <span>{t("home.workspace")}</span>
          <div className="folder-edit">
            <input
              className="folder-input"
              value={folder}
              placeholder={fa ? "مسیر پوشه‌ی کار…" : "working folder path…"}
              onChange={(event) => setFolder(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter") confirmFolder();
              }}
              dir="ltr"
            />
            <button className="ghost-btn sm" onClick={confirmFolder} disabled={!folder.trim()}>
              {t("home.workspaceConfirm")}
            </button>
          </div>
        </div>
        <p className="sheet-note">{t("home.workspaceNote")}</p>

        <div className="sheet-row">
          <span>{t("home.voiceInput")}</span>
          <span className="sheet-value">
            {state.voiceDevices?.stt?.local ? t("home.ready") : t("home.unavailable")}
          </span>
        </div>
        <div className="sheet-row">
          <span>{t("home.model")}</span>
          <span className="sheet-value mono" title={String(model)}>
            {shortModel}
          </span>
        </div>

        <button
          className="sheet-action"
          onClick={() => {
            void actions.newSession();
            onClose();
          }}
        >
          {t("home.newConversation")}
        </button>
        <p className="sheet-note">{t("home.privacyNote")}</p>
      </div>
    </div>
  );
}
