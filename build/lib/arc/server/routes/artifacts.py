"""Artifacts and uploads: the two ends of the file story.

**Out** — anything a tool produced (screenshots, generated files, logs) is recorded in
the database and can be listed, previewed and downloaded. Without this the agent's work
was a dead end: it could take a screenshot you could never see.

**In** — the user can attach files to a message. Text is inlined into the prompt;
images are handed to a vision-capable model.

Both paths are confined to the sandbox by the same policy that governs tools, so a
crafted id cannot be used to read an arbitrary path.
"""

from __future__ import annotations

import mimetypes
import shutil
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from arc.core.kernel import Kernel
from arc.server.deps import get_kernel
from arc.util import human_bytes, new_id, truncate

router = APIRouter(tags=["artifacts"])

#: Cap for uploads. Bigger files belong in the project, not in a prompt.
MAX_UPLOAD_BYTES = 24 * 1024 * 1024
#: How much of a text attachment is inlined into the model prompt.
TEXT_PREVIEW_CHARS = 40_000
#: Image extensions we are willing to hand to a vision model.
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}


def _artifacts_dir(kernel: Kernel) -> Path:
    path = kernel.settings.data_dir / "uploads"
    path.mkdir(parents=True, exist_ok=True)
    return path


# ---------------------------------------------------------------------------
# artifacts out
# ---------------------------------------------------------------------------


@router.get("/artifacts")
async def list_artifacts(
    limit: int = 50,
    mission_id: str | None = None,
    kernel: Kernel = Depends(get_kernel),
) -> dict[str, Any]:
    store = kernel.memory.store
    records = (
        store.artifacts_for_mission(mission_id)
        if mission_id
        else store.recent_artifacts(limit=max(1, min(limit, 200)))
    )
    rows: list[dict[str, Any]] = []
    for record in records:
        path = Path(record.path) if record.path else None
        exists = bool(path and path.exists())
        rows.append(
            {
                **record.to_dict(),
                "exists": exists,
                "size": path.stat().st_size if exists and path else 0,
                "size_human": human_bytes(path.stat().st_size) if exists and path else "",
                "is_image": bool(path and path.suffix.lower() in IMAGE_SUFFIXES),
                "url": f"/api/artifacts/{record.id}/file",
            }
        )
    return {"artifacts": rows, "count": len(rows)}


@router.get("/artifacts/{artifact_id}")
async def artifact_detail(artifact_id: str, kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    record = _require_artifact(kernel, artifact_id)
    path = Path(record.path or "")
    return {
        **record.to_dict(),
        "exists": path.exists(),
        "size": path.stat().st_size if path.exists() else 0,
        "is_image": path.suffix.lower() in IMAGE_SUFFIXES,
        "url": f"/api/artifacts/{record.id}/file",
    }


@router.get("/artifacts/{artifact_id}/file")
async def artifact_file(
    artifact_id: str,
    thumb: bool = False,
    download: bool = False,
    kernel: Kernel = Depends(get_kernel),
) -> Response:
    record = _require_artifact(kernel, artifact_id)
    path = _authorised_path(kernel, record.path)
    if path is None:
        raise HTTPException(404, "the artifact file is missing or outside the sandbox")

    if thumb and path.suffix.lower() in IMAGE_SUFFIXES:
        data = _thumbnail(path)
        if data is not None:
            return Response(content=data, media_type="image/jpeg")

    media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    headers = {}
    if download:
        headers["Content-Disposition"] = f'attachment; filename="{path.name}"'
    return FileResponse(path, media_type=media_type, headers=headers)


def _require_artifact(kernel: Kernel, artifact_id: str) -> Any:
    rows = kernel.memory.store.db.query(
        "SELECT * FROM artifacts WHERE id = ?", (artifact_id,)
    )
    if not rows:
        raise HTTPException(404, "unknown artifact")
    from arc.memory.models import Artifact

    return Artifact.from_row(rows[0])


def _authorised_path(kernel: Kernel, raw: str | None) -> Path | None:
    if not raw:
        return None
    path = Path(raw).expanduser()
    if not path.exists() or not path.is_file():
        return None
    decision = kernel.policy.check_path(path, capability="fs.read")
    return path.resolve() if decision.allowed else None


def _thumbnail(path: Path, *, max_dim: int = 900) -> bytes | None:
    try:
        import io

        from PIL import Image

        with Image.open(path) as image:
            if max(image.size) > max_dim:
                ratio = max_dim / max(image.size)
                image = image.resize(
                    (max(1, int(image.width * ratio)), max(1, int(image.height * ratio))),
                    Image.LANCZOS,
                )
            buffer = io.BytesIO()
            image.convert("RGB").save(buffer, format="JPEG", quality=82)
            return buffer.getvalue()
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------------------
# uploads in
# ---------------------------------------------------------------------------


@router.post("/uploads")
async def upload(
    file: UploadFile = File(...),
    kernel: Kernel = Depends(get_kernel),
) -> dict[str, Any]:
    target_dir = _artifacts_dir(kernel)
    safe_name = _safe_name(file.filename or "upload.bin")
    destination = target_dir / f"{new_id('upl_')}_{safe_name}"

    written = 0
    try:
        with destination.open("wb") as handle:
            while True:
                chunk = await file.read(1024 * 256)
                if not chunk:
                    break
                written += len(chunk)
                if written > MAX_UPLOAD_BYTES:
                    handle.close()
                    destination.unlink(missing_ok=True)
                    raise HTTPException(413, "file is larger than the 24 MB upload limit")
                handle.write(chunk)
    except HTTPException:
        raise
    except OSError as exc:
        raise HTTPException(500, f"could not store the upload: {exc}") from exc

    context = _extract_context(destination)
    record = kernel.memory.store.add_artifact(
        "upload",
        path=str(destination),
        label=safe_name,
        meta={"mime": file.content_type or "", "size": written, "original_name": file.filename},
    )
    return {
        "id": record.id,
        "name": safe_name,
        "path": str(destination),
        "size": written,
        "size_human": human_bytes(written),
        "is_image": destination.suffix.lower() in IMAGE_SUFFIXES,
        "text_chars": len(context.get("text") or ""),
        "preview": truncate(context.get("text") or "", 400),
        "url": f"/api/artifacts/{record.id}/file",
    }


class AttachmentRef(BaseModel):
    id: str


@router.get("/uploads")
async def list_uploads(kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    rows = kernel.memory.store.db.query(
        "SELECT * FROM artifacts WHERE kind = 'upload' ORDER BY created_at DESC LIMIT 50"
    )
    from arc.memory.models import Artifact

    return {"uploads": [Artifact.from_row(row).to_dict() for row in rows]}


@router.delete("/uploads/{artifact_id}")
async def delete_upload(artifact_id: str, kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    record = _require_artifact(kernel, artifact_id)
    path = nullsafe_path(record.path)
    if path is not None and path.exists() and _authorised_path(kernel, record.path):
        try:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
        except OSError as exc:
            raise HTTPException(500, f"could not delete the file: {exc}") from exc
    kernel.memory.store.db.execute("DELETE FROM artifacts WHERE id = ?", (artifact_id,))
    return {"deleted": True, "id": artifact_id}


def nullsafe_path(raw: str | None) -> Path | None:
    try:
        return Path(raw).expanduser() if raw else None
    except (OSError, ValueError):
        return None


def _safe_name(name: str) -> str:
    cleaned = "".join(char for char in name if char.isalnum() or char in "._- ()")
    return (cleaned.strip() or "upload.bin")[:120]


def _extract_context(path: Path) -> dict[str, Any]:
    """Return a text preview for text-like files, nothing for the rest."""
    from arc.tools.filesystem import TEXT_EXTENSIONS, _is_probably_binary

    if path.suffix.lower() in IMAGE_SUFFIXES:
        return {"kind": "image"}
    if path.suffix.lower() not in TEXT_EXTENSIONS and _is_probably_binary(path):
        return {"kind": "binary"}
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {"kind": "binary"}
    return {"kind": "text", "text": truncate(text, TEXT_PREVIEW_CHARS)}


__all__ = ["router", "MAX_UPLOAD_BYTES", "IMAGE_SUFFIXES"]