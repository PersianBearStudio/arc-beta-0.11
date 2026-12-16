"""Filesystem tools.

Every path crosses :meth:`SecurityPolicy.check_path` — both in ``precheck`` (so we
never ask a human to approve an action we would then refuse) and again inside
``run`` (defence in depth; a tool must not rely on the caller having checked).

Deletion is HIGH risk and irreversible. Moving is MEDIUM and reversible by moving
back. Reads are LOW but still confined to the sandbox: the agent does not roam the
disk.
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Any

from arc.security.policy import PolicyDecision
from arc.tools.base import (
    Tool,
    ToolContext,
    ToolResult,
    array_prop,
    bool_prop,
    int_prop,
    object_schema,
    string_prop,
)
from arc.types import Reversibility, Risk
from arc.util import human_bytes, truncate

MAX_READ_BYTES = 2 * 1024 * 1024
MAX_LIST_ENTRIES = 2_000
BINARY_SNIFF_BYTES = 8_192

TEXT_EXTENSIONS = {
    ".txt", ".md", ".py", ".js", ".ts", ".tsx", ".jsx", ".json", ".toml", ".yaml", ".yml",
    ".ini", ".cfg", ".conf", ".csv", ".tsv", ".log", ".xml", ".html", ".htm", ".css",
    ".scss", ".sql", ".ps1", ".sh", ".bat", ".cmd", ".c", ".h", ".cpp", ".hpp", ".cs",
    ".java", ".go", ".rs", ".rb", ".php", ".lua", ".kt", ".swift", ".env", ".gitignore",
}


def _resolve(ctx: ToolContext, path: str, *, capability: str) -> Path:
    """Resolve and authorise a path, raising ``PermissionError`` when refused.

    The policy check runs against the *final* path, after relative paths are anchored
    to the working directory. Checking the raw argument instead would validate one
    location and write to another.
    """
    candidate = Path(path).expanduser()
    if not candidate.is_absolute():
        candidate = ctx.workdir / candidate
    candidate = candidate.resolve()
    decision = ctx.policy.check_path(candidate, capability=capability)
    if not decision.allowed:
        raise PermissionError(decision.reason)
    return candidate


def _is_probably_binary(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            chunk = handle.read(BINARY_SNIFF_BYTES)
    except OSError:
        return False
    if not chunk:
        return False
    if b"\x00" in chunk:
        return True
    # Ratio of non-text bytes.
    text_bytes = sum(1 for byte in chunk if 9 <= byte <= 13 or 32 <= byte <= 126 or byte >= 128)
    return (len(chunk) - text_bytes) / len(chunk) > 0.25


def _entry(path: Path, base: Path) -> dict[str, Any]:
    try:
        stat = path.stat()
    except OSError as exc:
        return {"name": path.name, "error": str(exc)}
    try:
        relative = str(path.relative_to(base))
    except ValueError:
        relative = str(path)
    return {
        "name": path.name,
        "path": relative.replace("\\", "/"),
        "type": "dir" if path.is_dir() else "file",
        "size": stat.st_size,
        "size_human": human_bytes(stat.st_size),
        "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(stat.st_mtime)),
        "extension": path.suffix.lower(),
    }


class FsListTool(Tool):
    name = "fs_list"
    summary = "List a directory"
    description = (
        "List files and folders under a path. Use `pattern` (glob) and `recursive` to "
        "narrow. Returns names, sizes and modification times."
    )
    parameters = object_schema(
        {
            "path": string_prop("Directory to list. Defaults to the current working directory."),
            "pattern": string_prop("Glob pattern, e.g. '*.pdf'. Defaults to '*'."),
            "recursive": bool_prop("Recurse into subdirectories."),
            "include_hidden": bool_prop("Include dot-files and hidden entries."),
            "limit": int_prop("Maximum entries to return.", minimum=1, maximum=MAX_LIST_ENTRIES),
        },
        required=["path"],
    )
    risk = Risk.LOW
    requires = ["fs.read"]
    tags = ["filesystem", "read"]
    timeout_s = 30

    async def precheck(self, ctx: ToolContext, **kwargs: Any) -> PolicyDecision:
        path = kwargs.get("path", ".")
        return ctx.policy.check_path(
            Path(path).expanduser() if Path(path).expanduser().is_absolute() else ctx.workdir / path,
            capability="fs.read",
        )

    async def run(
        self,
        ctx: ToolContext,
        path: str = ".",
        pattern: str = "*",
        recursive: bool = False,
        include_hidden: bool = False,
        limit: int = 200,
        **_: Any,
    ) -> ToolResult:
        root = _resolve(ctx, path, capability="fs.read")
        if not root.exists():
            return ToolResult.failure(f"path does not exist: {root}")
        if not root.is_dir():
            return ToolResult.failure(f"not a directory: {root}")

        limit = max(1, min(int(limit), MAX_LIST_ENTRIES))
        entries: list[dict[str, Any]] = []
        truncated = False
        try:
            iterator = root.rglob(pattern) if recursive else root.glob(pattern)
            for item in iterator:
                if not include_hidden and any(part.startswith(".") for part in item.relative_to(root).parts):
                    continue
                entries.append(_entry(item, root))
                if len(entries) >= limit:
                    truncated = True
                    break
        except OSError as exc:
            return ToolResult.failure(f"cannot list {root}: {exc}")

        entries.sort(key=lambda item: (item.get("type") != "dir", item.get("name", "").lower()))
        directories = sum(1 for item in entries if item.get("type") == "dir")
        files = len(entries) - directories
        total_bytes = sum(int(item.get("size") or 0) for item in entries if item.get("type") == "file")

        lines = [f"{root}  ({directories} dirs, {files} files, {human_bytes(total_bytes)})"]
        for item in entries[:limit]:
            if item.get("error"):
                lines.append(f"  ! {item['name']}: {item['error']}")
                continue
            marker = "/" if item["type"] == "dir" else ""
            lines.append(
                f"  {item['modified']}  {item['size_human']:>9}  {item['path']}{marker}"
            )
        if truncated:
            lines.append(f"  … truncated at {limit} entries")

        return ToolResult.success(
            "\n".join(lines),
            data={
                "path": str(root),
                "entries": entries,
                "directories": directories,
                "files": files,
                "total_bytes": total_bytes,
                "truncated": truncated,
            },
        )


class FsReadTool(Tool):
    name = "fs_read"
    summary = "Read a text file"
    description = (
        "Read a UTF-8 text file. Use `offset`/`limit` for large files. Binary files are "
        "refused — use screen_ocr or the vision path for images."
    )
    parameters = object_schema(
        {
            "path": string_prop("File to read."),
            "offset": int_prop("Byte offset to start from.", minimum=0),
            "limit": int_prop("Maximum bytes to read.", minimum=1, maximum=MAX_READ_BYTES),
            "encoding": string_prop("Text encoding.", default="utf-8"),
        },
        required=["path"],
    )
    risk = Risk.LOW
    requires = ["fs.read"]
    tags = ["filesystem", "read"]
    timeout_s = 30

    async def precheck(self, ctx: ToolContext, **kwargs: Any) -> PolicyDecision:
        path = kwargs.get("path", "")
        return ctx.policy.check_path(
            Path(path) if Path(path).is_absolute() else ctx.workdir / path, capability="fs.read"
        )

    async def run(
        self,
        ctx: ToolContext,
        path: str,
        offset: int = 0,
        limit: int = 200_000,
        encoding: str = "utf-8",
        **_: Any,
    ) -> ToolResult:
        target = _resolve(ctx, path, capability="fs.read")
        if not target.exists():
            return ToolResult.failure(f"file does not exist: {target}")
        if target.is_dir():
            return ToolResult.failure(f"{target} is a directory — use fs_list")
        if _is_probably_binary(target) and target.suffix.lower() not in TEXT_EXTENSIONS:
            return ToolResult.failure(
                f"{target.name} looks like a binary file (no text content). "
                "Use screen_ocr for images or an appropriate parser."
            )
        limit = max(1, min(int(limit), MAX_READ_BYTES))
        try:
            size = target.stat().st_size
            with target.open("rb") as handle:
                handle.seek(max(0, int(offset)))
                raw = handle.read(limit)
        except OSError as exc:
            return ToolResult.failure(f"cannot read {target}: {exc}")

        try:
            text = raw.decode(encoding, errors="replace")
        except LookupError:
            text = raw.decode("utf-8", errors="replace")

        truncated = size > (offset + len(raw))
        header = f"# {target}  ({human_bytes(size)}, showing {len(raw)} bytes from offset {offset})"
        if truncated:
            header += "\n# … file continues"
        return ToolResult.success(
            f"{header}\n{text}",
            data={
                "path": str(target),
                "size": size,
                "bytes_read": len(raw),
                "truncated": truncated,
                "text": text,
            },
        )


class FsWriteTool(Tool):
    name = "fs_write"
    summary = "Create or modify a file"
    description = (
        "Write text to a file. `mode='overwrite'` replaces the file, `mode='append'` adds "
        "to the end. Creates parent directories when `create_dirs` is true."
    )
    parameters = object_schema(
        {
            "path": string_prop("File to write."),
            "content": string_prop("Text content."),
            "mode": string_prop("Write mode.", enum=["overwrite", "append"], default="overwrite"),
            "create_dirs": bool_prop("Create missing parent directories.", default=True),
            "encoding": string_prop("Text encoding.", default="utf-8"),
        },
        required=["path", "content"],
    )
    risk = Risk.MEDIUM
    reversibility = Reversibility.RECOVERABLE
    requires = ["fs.write"]
    tags = ["filesystem", "write"]
    timeout_s = 30

    async def precheck(self, ctx: ToolContext, **kwargs: Any) -> PolicyDecision:
        path = kwargs.get("path", "")
        full = Path(path) if Path(path).is_absolute() else ctx.workdir / path
        decision = ctx.policy.check_path(full, write=True, capability="fs.write")
        if not decision.allowed:
            return decision
        content = str(kwargs.get("content") or "")
        return ctx.policy.check_write_size(len(content.encode("utf-8", "replace")))

    def assess_risk(self, ctx: ToolContext | None, **kwargs: Any) -> Risk:
        """Creating a file is MEDIUM; clobbering an existing one is HIGH."""
        path = kwargs.get("path", "")
        if ctx is not None and path:
            full = Path(str(path)) if Path(str(path)).is_absolute() else ctx.workdir / str(path)
            try:
                if full.exists() and str(kwargs.get("mode", "overwrite")) == "overwrite":
                    return Risk.HIGH
            except OSError:
                pass
        return Risk.MEDIUM

    async def run(
        self,
        ctx: ToolContext,
        path: str,
        content: str,
        mode: str = "overwrite",
        create_dirs: bool = True,
        encoding: str = "utf-8",
        **_: Any,
    ) -> ToolResult:
        target = _resolve(ctx, path, capability="fs.write")
        payload = content.encode(encoding, errors="replace")
        size_decision = ctx.policy.check_write_size(len(payload))
        if not size_decision.allowed:
            return ToolResult.failure(size_decision.reason)
        try:
            if create_dirs:
                target.parent.mkdir(parents=True, exist_ok=True)
            existed = target.exists()
            previous_size = target.stat().st_size if existed else 0
            if mode == "append":
                with target.open("ab") as handle:
                    handle.write(payload)
            else:
                # Write via a temp file so a crash cannot leave a half-written file.
                from arc.util import atomic_write_text

                atomic_write_text(target, content, encoding=encoding)
        except OSError as exc:
            return ToolResult.failure(f"cannot write {target}: {exc}")

        action = "appended to" if mode == "append" else ("overwrote" if existed else "created")
        return ToolResult.success(
            f"{action} {target} ({len(payload)} bytes)",
            data={
                "path": str(target),
                "bytes": len(payload),
                "mode": mode,
                "existed_before": existed,
                "previous_size": previous_size,
            },
        )


class FsMkdirTool(Tool):
    name = "fs_mkdir"
    summary = "Create a directory"
    description = "Create a directory (and parents when needed)."
    parameters = object_schema(
        {"path": string_prop("Directory to create."), "parents": bool_prop("Create parents.", default=True)},
        required=["path"],
    )
    risk = Risk.MEDIUM
    reversibility = Reversibility.REVERSIBLE
    requires = ["fs.write"]
    tags = ["filesystem", "write"]

    async def precheck(self, ctx: ToolContext, **kwargs: Any) -> PolicyDecision:
        path = kwargs.get("path", "")
        full = Path(path) if Path(path).is_absolute() else ctx.workdir / path
        return ctx.policy.check_path(full, write=True, capability="fs.write")

    async def run(self, ctx: ToolContext, path: str, parents: bool = True, **_: Any) -> ToolResult:
        target = _resolve(ctx, path, capability="fs.write")
        try:
            target.mkdir(parents=parents, exist_ok=True)
        except OSError as exc:
            return ToolResult.failure(f"cannot create {target}: {exc}")
        return ToolResult.success(f"directory ready: {target}", data={"path": str(target)})


class FsMoveTool(Tool):
    name = "fs_move"
    summary = "Move or rename a file"
    description = "Move or rename a file or directory. Refuses to overwrite an existing destination unless `overwrite` is true."
    parameters = object_schema(
        {
            "source": string_prop("Existing path."),
            "destination": string_prop("New path."),
            "overwrite": bool_prop("Replace the destination if it exists.", default=False),
        },
        required=["source", "destination"],
    )
    risk = Risk.MEDIUM
    reversibility = Reversibility.REVERSIBLE
    requires = ["fs.write"]
    tags = ["filesystem", "write"]

    async def precheck(self, ctx: ToolContext, **kwargs: Any) -> PolicyDecision:
        for key in ("source", "destination"):
            raw = kwargs.get(key, "")
            full = Path(raw) if Path(raw).is_absolute() else ctx.workdir / raw
            decision = ctx.policy.check_path(full, write=True, capability="fs.write")
            if not decision.allowed:
                return decision
        return PolicyDecision(True, "", "fs.write", self.risk)

    def assess_risk(self, ctx: ToolContext | None, **kwargs: Any) -> Risk:
        """Moving over an existing destination destroys it; plain moves are MEDIUM."""
        if ctx is not None and kwargs.get("destination") and not kwargs.get("overwrite"):
            raw = str(kwargs.get("destination"))
            full = Path(raw) if Path(raw).is_absolute() else ctx.workdir / raw
            try:
                if full.exists():
                    return Risk.HIGH
            except OSError:
                pass
        return Risk.MEDIUM

    async def run(
        self, ctx: ToolContext, source: str, destination: str, overwrite: bool = False, **_: Any
    ) -> ToolResult:
        src = _resolve(ctx, source, capability="fs.write")
        dst = _resolve(ctx, destination, capability="fs.write")
        if not src.exists():
            return ToolResult.failure(f"source does not exist: {src}")
        if dst.exists() and not overwrite:
            return ToolResult.failure(
                f"destination already exists: {dst} (pass overwrite=true to replace it)"
            )
        try:
            if dst.exists() and dst.is_dir() and src.is_file():
                dst = dst / src.name
            dst.parent.mkdir(parents=True, exist_ok=True)
            if overwrite and dst.exists():
                if dst.is_dir() and not src.is_dir():
                    return ToolResult.failure(f"cannot overwrite directory {dst} with a file")
                if dst.is_file():
                    dst.unlink()
            shutil.move(str(src), str(dst))
        except OSError as exc:
            return ToolResult.failure(f"cannot move {src} -> {dst}: {exc}")
        return ToolResult.success(
            f"moved {src} -> {dst}", data={"source": str(src), "destination": str(dst)}
        )


class FsDeleteTool(Tool):
    name = "fs_delete"
    summary = "Delete files or directories"
    description = (
        "Permanently delete files or directories (high risk, irreversible). Prefer "
        "moving items to a 'trash' folder when the user has not explicitly asked for deletion."
    )
    parameters = object_schema(
        {
            "paths": array_prop("Files or directories to delete.", max_items=200),
            "recursive": bool_prop("Delete directories and their contents.", default=False),
            "confirm": bool_prop(
                "Must be true; a second explicit acknowledgement that data will be lost.",
                default=False,
            ),
        },
        required=["paths", "confirm"],
    )
    risk = Risk.HIGH
    reversibility = Reversibility.IRREVERSIBLE
    requires = ["fs.delete"]
    tags = ["filesystem", "destructive"]

    async def precheck(self, ctx: ToolContext, **kwargs: Any) -> PolicyDecision:
        paths = kwargs.get("paths") or []
        if not isinstance(paths, list):
            paths = [paths]
        if not kwargs.get("confirm"):
            return PolicyDecision(False, "fs_delete requires confirm=true", "fs.delete", self.risk)
        batch = ctx.policy.check_delete_batch(len(paths))
        if not batch.allowed:
            return batch
        for raw in paths:
            full = Path(str(raw)) if Path(str(raw)).is_absolute() else ctx.workdir / str(raw)
            decision = ctx.policy.check_path(full, write=True, capability="fs.delete")
            if not decision.allowed:
                return decision
        return PolicyDecision(True, "", "fs.delete", self.risk)

    async def run(
        self, ctx: ToolContext, paths: list[str], recursive: bool = False, confirm: bool = False, **_: Any
    ) -> ToolResult:
        if not confirm:
            return ToolResult.failure("refusing to delete without confirm=true")
        if not paths:
            return ToolResult.failure("no paths given")
        batch = ctx.policy.check_delete_batch(len(paths))
        if not batch.allowed:
            return ToolResult.failure(batch.reason)

        deleted: list[str] = []
        failed: list[dict[str, str]] = []
        for raw in paths:
            ctx.check_cancel()
            try:
                target = _resolve(ctx, str(raw), capability="fs.delete")
            except PermissionError as exc:
                failed.append({"path": str(raw), "error": str(exc)})
                continue
            try:
                if target.is_dir():
                    if recursive:
                        shutil.rmtree(target)
                    else:
                        target.rmdir()
                elif target.exists():
                    target.unlink()
                else:
                    failed.append({"path": str(target), "error": "does not exist"})
                    continue
                deleted.append(str(target))
            except OSError as exc:
                failed.append({"path": str(target), "error": str(exc)})

        lines = [f"deleted {len(deleted)} item(s)"]
        if failed:
            lines.append(f"{len(failed)} failed:")
            lines.extend(f"  {item['path']}: {item['error']}" for item in failed[:20])
        result = ToolResult.success(
            "\n".join(lines), data={"deleted": deleted, "failed": failed}
        )
        result.ok = bool(deleted) or not failed
        if not deleted and failed:
            result.error = "nothing could be deleted"
        return result


class FsSearchTool(Tool):
    name = "fs_search"
    summary = "Search files by name or content"
    description = (
        "Search a directory tree. `mode='name'` matches glob patterns; `mode='content'` "
        "searches text inside files. Skips binaries and huge files."
    )
    parameters = object_schema(
        {
            "query": string_prop("Text or glob to look for."),
            "path": string_prop("Directory to search.", default="."),
            "mode": string_prop("Search mode.", enum=["name", "content"], default="content"),
            "extensions": array_prop("Only consider these extensions, e.g. ['.py']."),
            "max_results": int_prop("Maximum matches.", minimum=1, maximum=500),
        },
        required=["query", "path"],
    )
    risk = Risk.LOW
    requires = ["fs.search"]
    tags = ["filesystem", "search"]
    timeout_s = 60

    async def precheck(self, ctx: ToolContext, **kwargs: Any) -> PolicyDecision:
        path = kwargs.get("path", ".")
        full = Path(path) if Path(path).is_absolute() else ctx.workdir / path
        return ctx.policy.check_path(full, capability="fs.search")

    async def run(
        self,
        ctx: ToolContext,
        query: str,
        path: str = ".",
        mode: str = "content",
        extensions: list[str] | None = None,
        max_results: int = 50,
        **_: Any,
    ) -> ToolResult:
        root = _resolve(ctx, path, capability="fs.search")
        if not root.exists():
            return ToolResult.failure(f"path does not exist: {root}")
        max_results = max(1, min(int(max_results), 500))
        extensions = {ext.lower() if ext.startswith(".") else f".{ext.lower()}" for ext in (extensions or [])}
        needle = query.strip()
        if not needle:
            return ToolResult.failure("query is empty")

        matches: list[dict[str, Any]] = []
        scanned = 0
        if mode == "name":
            lowered = needle.lower()
            for item in root.rglob("*"):
                ctx.check_cancel()
                if not item.is_file():
                    continue
                if extensions and item.suffix.lower() not in extensions:
                    continue
                if lowered in item.name.lower():
                    matches.append(_entry(item, root))
                    if len(matches) >= max_results:
                        break
        else:
            from arc.util import iter_files

            for item in iter_files(root, pattern="*", recursive=True, max_files=20_000):
                ctx.check_cancel()
                if extensions and item.suffix.lower() not in extensions:
                    continue
                if item.suffix.lower() not in TEXT_EXTENSIONS:
                    continue
                try:
                    if item.stat().st_size > 1_000_000:
                        continue
                    text = item.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                scanned += 1
                if needle in text:
                    index = text.find(needle)
                    line_number = text.count("\n", 0, index) + 1
                    start = max(0, text.rfind("\n", 0, index) + 1)
                    end = text.find("\n", index)
                    snippet = text[start : end if end != -1 else None].strip()
                    entry = _entry(item, root)
                    entry.update({"line": line_number, "snippet": truncate(snippet, 200)})
                    matches.append(entry)
                    if len(matches) >= max_results:
                        break

        lines = [f"{len(matches)} match(es) for {needle!r} in {root} ({scanned} files scanned)"]
        for match in matches:
            if match.get("line"):
                lines.append(f"  {match['path']}:{match['line']}: {match['snippet']}")
            else:
                lines.append(f"  {match['path']}")
        return ToolResult.success(
            "\n".join(lines),
            data={"matches": matches, "scanned": scanned, "root": str(root)},
        )


__all__ = [
    "FsListTool",
    "FsReadTool",
    "FsWriteTool",
    "FsMkdirTool",
    "FsMoveTool",
    "FsDeleteTool",
    "FsSearchTool",
    "_resolve",
    "_is_probably_binary",
    "TEXT_EXTENSIONS",
]