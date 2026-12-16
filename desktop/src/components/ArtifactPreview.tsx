import { useEffect, useState } from "react";
import { bytes as humanBytes } from "../lib/format";

/** Preview for anything the agent produced: an image inline, text as text. */
export function ArtifactPreview({
  artifact,
  onClose,
}: {
  artifact: { id: string; kind: string; label: string; url?: string; is_image?: boolean; path?: string; size?: number };
  onClose: () => void;
}) {
  const [text, setText] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const url = artifact.url ?? `/api/artifacts/${artifact.id}/file`;

  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [onClose]);

  useEffect(() => {
    if (artifact.is_image) return;
    let cancelled = false;
    fetch(url)
      .then((response) => (response.ok ? response.text() : Promise.reject(new Error(`HTTP ${response.status}`))))
      .then((body) => {
        if (!cancelled) setText(body.slice(0, 60_000));
      })
      .catch((err) => {
        if (!cancelled) setError(String(err));
      });
    return () => {
      cancelled = true;
    };
  }, [url, artifact.is_image]);

  return (
    <div className="palette-backdrop" onMouseDown={onClose}>
      <div className="preview" onMouseDown={(event) => event.stopPropagation()} role="dialog">
        <div className="preview-head">
          <span className="preview-title">{artifact.label || artifact.kind}</span>
          <span className="preview-meta">{artifact.size ? humanBytes(artifact.size) : ""}</span>
          <a className="ghost-btn" href={`${url}?download=1`} download>
            download
          </a>
          <button className="ghost-btn" onClick={onClose}>
            ✕
          </button>
        </div>
        <div className="preview-body">
          {artifact.is_image ? (
            <img className="preview-image" src={url} alt={artifact.label} />
          ) : error ? (
            <div className="preview-error">{error}</div>
          ) : text === null ? (
            <div className="preview-loading">
              <span className="spinner" />
            </div>
          ) : (
            <pre className="preview-text">{text}</pre>
          )}
        </div>
        {artifact.path && <div className="preview-path">{artifact.path}</div>}
      </div>
    </div>
  );
}