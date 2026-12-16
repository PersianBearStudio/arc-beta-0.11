"""Development tools: project detection, symbol reading, patching, git.

Patching is deliberately exact-match rather than fuzzy: the tool refuses when the
anchor text does not appear exactly once. A code agent that silently patches the
wrong occurrence is worse than one that stops and says "the anchor moved".
"""

from __future__ import annotations

import ast
import json
import re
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
from arc.tools.filesystem import _resolve
from arc.tools.shell import _run_process
from arc.types import Reversibility, Risk
from arc.util import human_bytes, truncate

#: Manifest file -> (stack label, ecosystem)
MANIFESTS: dict[str, tuple[str, str]] = {
    "pyproject.toml": ("python", "python"),
    "requirements.txt": ("python", "python"),
    "setup.py": ("python", "python"),
    "package.json": ("node", "node"),
    "tsconfig.json": ("typescript", "node"),
    "Cargo.toml": ("rust", "rust"),
    "go.mod": ("go", "go"),
    "pom.xml": ("java", "java"),
    "build.gradle": ("java", "java"),
    "Gemfile": ("ruby", "ruby"),
    "composer.json": ("php", "php"),
    "CMakeLists.txt": ("cmake", "cpp"),
    "Makefile": ("make", "generic"),
    "docker-compose.yml": ("docker", "generic"),
    "justfile": ("just", "generic"),
    "cargo": ("rust", "rust"),
}

_CODE_EXTENSIONS = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".rs", ".go", ".java", ".kt", ".cs", ".c", ".h",
    ".cpp", ".hpp", ".rb", ".php", ".swift", ".lua", ".sh", ".ps1", ".sql",
}

_DEF_PATTERNS = {
    ".js": re.compile(r"^\s*(?:export\s+)?(?:async\s+)?function\s+(\w+)", re.MULTILINE),
    ".jsx": re.compile(r"^\s*(?:export\s+)?(?:async\s+)?function\s+(\w+)", re.MULTILINE),
    ".ts": re.compile(
        r"^\s*(?:export\s+)?(?:async\s+)?(?:function|class|interface|type|enum)\s+(\w+)", re.MULTILINE
    ),
    ".tsx": re.compile(
        r"^\s*(?:export\s+)?(?:async\s+)?(?:function|class|interface|type|enum)\s+(\w+)", re.MULTILINE
    ),
    ".go": re.compile(r"^func\s+(?:\([^)]*\)\s*)?(\w+)", re.MULTILINE),
    ".rs": re.compile(r"^\s*(?:pub\s+)?(?:async\s+)?(?:fn|struct|enum|trait|mod)\s+(\w+)", re.MULTILINE),
    ".java": re.compile(r"^\s*(?:public|private|protected)?\s*(?:static\s+)?(?:class|interface|enum|void|[\w<>]+)\s+(\w+)\s*\(", re.MULTILINE),
}


def _detect_stack(root: Path) -> dict[str, Any]:
    stacks: list[str] = []
    manifests: list[str] = []
    for manifest, (label, _ecosystem) in MANIFESTS.items():
        candidate = root / manifest
        if candidate.is_file():
            manifests.append(manifest)
            if label not in stacks:
                stacks.append(label)

    info: dict[str, Any] = {"stacks": stacks, "manifests": manifests}

    package_json = root / "package.json"
    if package_json.is_file():
        try:
            data = json.loads(package_json.read_text(encoding="utf-8"))
            info["name"] = data.get("name")
            info["scripts"] = list((data.get("scripts") or {}).keys())
            dependencies = {
                **(data.get("dependencies") or {}),
                **(data.get("devDependencies") or {}),
            }
            notable = [key for key in ("react", "vue", "svelte", "next", "@tauri-apps/api", "vite", "express") if key in dependencies]
            info["frameworks"] = notable
        except (OSError, json.JSONDecodeError):
            pass

    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        try:
            import tomllib

            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
            project = data.get("project") or {}
            info["name"] = info.get("name") or project.get("name")
            info["python_dependencies"] = list(project.get("dependencies") or [])[:20]
        except Exception:  # noqa: BLE001
            pass

    if (root / "src-tauri").is_dir():
        if "tauri" not in stacks:
            stacks.append("tauri")
    if (root / "src-tauri" / "tauri.conf.json").is_file():
        info["app_shell"] = "tauri"

    return info


def _counts(root: Path) -> dict[str, Any]:
    files = 0
    code_files = 0
    total_bytes = 0
    by_extension: dict[str, int] = {}
    for path in root.rglob("*"):
        if ".git" in path.parts or "node_modules" in path.parts or ".venv" in path.parts:
            continue
        if not path.is_file():
            continue
        files += 1
        try:
            total_bytes += path.stat().st_size
        except OSError:
            pass
        if path.suffix.lower() in _CODE_EXTENSIONS:
            code_files += 1
        extension = path.suffix.lower() or "(none)"
        by_extension[extension] = by_extension.get(extension, 0) + 1
        if files > 20_000:
            break
    top = sorted(by_extension.items(), key=lambda item: -item[1])[:10]
    return {
        "files": files,
        "code_files": code_files,
        "total_bytes": total_bytes,
        "top_extensions": [{"ext": ext, "count": count} for ext, count in top],
    }


async def _git(root: Path, *args: str, timeout: float = 30) -> tuple[int, str, str]:
    code, stdout, stderr, timed_out = await _run_process(
        ["git", *args], cwd=root, timeout=timeout
    )
    if timed_out:
        return -1, stdout, "git timed out"
    return code, stdout, stderr


class ProjectDetectTool(Tool):
    name = "project_detect"
    summary = "Analyse a project directory"
    description = (
        "Identify the technology stack, manifests, entry scripts, file counts, and git "
        "state of a directory. Use this before editing code in an unfamiliar project."
    )
    parameters = object_schema({"path": string_prop("Project root to inspect.", default=".")})
    risk = Risk.LOW
    requires = ["fs.read"]
    tags = ["development", "project"]
    timeout_s = 45

    async def precheck(self, ctx: ToolContext, **kwargs: Any) -> PolicyDecision:
        path = kwargs.get("path", ".")
        full = Path(path) if Path(path).is_absolute() else ctx.workdir / path
        return ctx.policy.check_path(full, capability="fs.read")

    async def run(self, ctx: ToolContext, path: str = ".", **_: Any) -> ToolResult:
        root = _resolve(ctx, path, capability="fs.read")
        if not root.is_dir():
            return ToolResult.failure(f"not a directory: {root}")

        info = _detect_stack(root)
        counts = _counts(root)
        git_info: dict[str, Any] = {}
        if (root / ".git").exists():
            code, branch, _ = await _git(root, "rev-parse", "--abbrev-ref", "HEAD")
            if code == 0:
                git_info["branch"] = branch.strip()
            code, status, _ = await _git(root, "status", "--porcelain")
            if code == 0:
                lines = [line for line in status.splitlines() if line.strip()]
                git_info["dirty_files"] = len(lines)
                git_info["changes"] = lines[:15]
            code, last, _ = await _git(root, "log", "-1", "--pretty=%h %s")
            if code == 0 and last.strip():
                git_info["last_commit"] = last.strip()

        data = {
            "root": str(root),
            "name": info.get("name") or root.name,
            "stacks": info.get("stacks") or [],
            "manifests": info.get("manifests") or [],
            "scripts": info.get("scripts") or [],
            "frameworks": info.get("frameworks") or [],
            "app_shell": info.get("app_shell"),
            "counts": counts,
            "git": git_info,
            "entries": sorted(p.name for p in root.iterdir() if not p.name.startswith("."))[:40],
        }

        # Register the project so later turns have context.
        if ctx.memory is not None:
            try:
                store = getattr(ctx.memory, "store", ctx.memory)
                store.upsert_project(
                    root,
                    name=data["name"],
                    kind=", ".join(data["stacks"]),
                    stack=data["stacks"],
                    meta={"manifests": data["manifests"]},
                )
            except Exception:  # noqa: BLE001
                pass

        lines = [
            f"project: {data['name']} at {root}",
            f"stacks: {', '.join(data['stacks']) or 'unknown'}",
            f"manifests: {', '.join(data['manifests']) or 'none'}",
            f"files: {counts['files']} ({counts['code_files']} code, {human_bytes(counts['total_bytes'])})",
        ]
        if data["scripts"]:
            lines.append(f"scripts: {', '.join(data['scripts'])}")
        if git_info.get("branch"):
            lines.append(
                f"git: branch {git_info['branch']}, "
                f"{git_info.get('dirty_files', 0)} uncommitted change(s)"
            )
        return ToolResult.success("\n".join(lines), data=data)


class CodeReadSymbolsTool(Tool):
    name = "code_read_symbols"
    summary = "Outline the symbols in a code file"
    description = (
        "List classes, functions and methods with line numbers. Parses Python with the "
        "ast module; other languages use definition patterns."
    )
    parameters = object_schema({"path": string_prop("Source file to outline.")}, required=["path"])
    risk = Risk.LOW
    requires = ["fs.read"]
    tags = ["development", "code"]
    timeout_s = 30

    async def precheck(self, ctx: ToolContext, **kwargs: Any) -> PolicyDecision:
        path = kwargs.get("path", "")
        full = Path(path) if Path(path).is_absolute() else ctx.workdir / path
        return ctx.policy.check_path(full, capability="fs.read")

    async def run(self, ctx: ToolContext, path: str, **_: Any) -> ToolResult:
        target = _resolve(ctx, path, capability="fs.read")
        if not target.is_file():
            return ToolResult.failure(f"not a file: {target}")
        try:
            source = target.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return ToolResult.failure(f"cannot read {target}: {exc}")

        symbols: list[dict[str, Any]] = []
        if target.suffix.lower() == ".py":
            try:
                tree = ast.parse(source)
            except SyntaxError as exc:
                return ToolResult.failure(f"syntax error in {target.name}: {exc.msg} (line {exc.lineno})")
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    kind = "class" if isinstance(node, ast.ClassDef) else (
                        "async function" if isinstance(node, ast.AsyncFunctionDef) else "function"
                    )
                    symbols.append(
                        {
                            "name": node.name,
                            "kind": kind,
                            "line": node.lineno,
                            "signature": _signature(node),
                            "doc": (ast.get_docstring(node) or "").splitlines()[0] if ast.get_docstring(node) else "",
                        }
                    )
        else:
            pattern = _DEF_PATTERNS.get(target.suffix.lower())
            if pattern is None:
                return ToolResult.failure(
                    f"no symbol parser for {target.suffix or 'this file type'}; "
                    "use fs_read or fs_search instead"
                )
            for match in pattern.finditer(source):
                line = source.count("\n", 0, match.start()) + 1
                symbols.append({"name": match.group(1), "kind": "symbol", "line": line, "signature": "", "doc": ""})

        symbols.sort(key=lambda item: item["line"])
        lines = [f"{target.name}: {len(symbols)} symbol(s)"]
        for symbol in symbols:
            lines.append(f"  {symbol['line']:>5}  {symbol['kind']:<14} {symbol['name']}{symbol['signature']}")
        return ToolResult.success(
            "\n".join(lines), data={"path": str(target), "symbols": symbols, "lines": source.count("\n") + 1}
        )


def _signature(node: ast.AST) -> str:
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return ""
    try:
        args = [arg.arg for arg in node.args.args]
        if node.args.vararg:
            args.append("*" + node.args.vararg.arg)
        if node.args.kwarg:
            args.append("**" + node.args.kwarg.arg)
        return f"({', '.join(args)})"
    except Exception:  # noqa: BLE001
        return "()"


class CodeApplyPatchTool(Tool):
    name = "code_apply_patch"
    summary = "Edit a file by exact-anchor replacement"
    description = (
        "Replace an exact block of text in a file. The anchor must appear exactly once, "
        "otherwise nothing is written. Use `content` to replace the entire file instead."
    )
    parameters = object_schema(
        {
            "path": string_prop("File to edit."),
            "find": string_prop("Exact existing text to replace (must be unique)."),
            "replace": string_prop("Text to put in its place."),
            "content": string_prop("Full replacement content for the whole file."),
            "create_if_missing": bool_prop("Create the file when it does not exist.", default=False),
        },
        required=["path"],
    )
    risk = Risk.MEDIUM
    reversibility = Reversibility.RECOVERABLE
    requires = ["fs.write"]
    tags = ["development", "code", "edit"]
    timeout_s = 30

    def assess_risk(self, ctx: ToolContext | None, **kwargs: Any) -> Risk:
        if kwargs.get("content") is not None:
            return Risk.HIGH  # whole-file replacement
        return Risk.MEDIUM

    async def precheck(self, ctx: ToolContext, **kwargs: Any) -> PolicyDecision:
        path = kwargs.get("path", "")
        full = Path(path) if Path(path).is_absolute() else ctx.workdir / path
        return ctx.policy.check_path(full, write=True, capability="fs.write")

    async def run(
        self,
        ctx: ToolContext,
        path: str,
        find: str = "",
        replace: str = "",
        content: str | None = None,
        create_if_missing: bool = False,
        **_: Any,
    ) -> ToolResult:
        target = _resolve(ctx, path, capability="fs.write")
        original = ""
        if target.exists():
            try:
                original = target.read_text(encoding="utf-8")
            except OSError as exc:
                return ToolResult.failure(f"cannot read {target}: {exc}")
        elif not create_if_missing:
            return ToolResult.failure(
                f"{target} does not exist (pass create_if_missing=true to create it)"
            )

        if content is not None:
            updated = content
            mode = "replaced whole file"
        else:
            if not find:
                return ToolResult.failure("provide either `find`+`replace` or `content`")
            occurrences = original.count(find)
            if occurrences == 0:
                return ToolResult.failure(
                    "anchor text was not found in the file — read the file again and copy the "
                    "exact text you want to replace"
                )
            if occurrences > 1:
                return ToolResult.failure(
                    f"anchor text appears {occurrences} times; include more surrounding context "
                    "so the replacement is unambiguous"
                )
            updated = original.replace(find, replace, 1)
            mode = "replaced 1 occurrence"

        from arc.util import atomic_write_text

        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(target, updated)
        except OSError as exc:
            return ToolResult.failure(f"cannot write {target}: {exc}")

        added, removed = _line_delta(original, updated)
        return ToolResult.success(
            f"{mode} in {target} (+{added} / -{removed} lines)",
            data={
                "path": str(target),
                "mode": mode,
                "lines_added": added,
                "lines_removed": removed,
                "bytes_before": len(original.encode("utf-8")),
                "bytes_after": len(updated.encode("utf-8")),
            },
        )


def _line_delta(before: str, after: str) -> tuple[int, int]:
    import difflib

    added = removed = 0
    for line in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0):
        if line.startswith("+") and not line.startswith("+++"):
            added += 1
        elif line.startswith("-") and not line.startswith("---"):
            removed += 1
    return added, removed


class GitStatusTool(Tool):
    name = "git_status"
    summary = "Show repository status"
    description = "Run git status for a repository and return the branch and changed files."
    parameters = object_schema({"path": string_prop("Repository path.", default=".")})
    risk = Risk.LOW
    requires = ["git.read"]
    tags = ["development", "git"]
    timeout_s = 30

    async def run(self, ctx: ToolContext, path: str = ".", **_: Any) -> ToolResult:
        root = _resolve(ctx, path, capability="fs.read")
        code, branch, stderr = await _git(root, "rev-parse", "--abbrev-ref", "HEAD")
        if code != 0:
            return ToolResult.failure(f"not a git repository: {stderr.strip() or root}")
        code, status, stderr = await _git(root, "status", "--porcelain=v1")
        if code != 0:
            return ToolResult.failure(f"git status failed: {stderr.strip()}")
        entries = [{"raw": line[:2], "path": line[3:]} for line in status.splitlines() if line.strip()]
        lines = [f"branch: {branch.strip()}", f"{len(entries)} changed file(s)"]
        lines.extend(f"  {entry['raw']} {entry['path']}" for entry in entries[:60])
        return ToolResult.success("\n".join(lines), data={"branch": branch.strip(), "entries": entries})


class GitDiffTool(Tool):
    name = "git_diff"
    summary = "Show uncommitted changes"
    description = "Return the diff of unstaged (or staged) changes, truncated for readability."
    parameters = object_schema(
        {"path": string_prop("Repository path.", default="."), "staged": bool_prop("Show staged changes.", default=False)},
    )
    risk = Risk.LOW
    requires = ["git.read"]
    tags = ["development", "git"]
    timeout_s = 45

    async def run(self, ctx: ToolContext, path: str = ".", staged: bool = False, **_: Any) -> ToolResult:
        root = _resolve(ctx, path, capability="fs.read")
        args = ["diff", "--stat"] + (["--cached"] if staged else [])
        code, stat, _ = await _git(root, *args)
        body_args = ["diff"] + (["--cached"] if staged else [])
        code2, body, stderr = await _git(root, *body_args)
        if code != 0 and code2 != 0:
            return ToolResult.failure(f"git diff failed: {stderr.strip()}")
        return ToolResult.success(
            truncate(f"{stat}\n{body}", 12_000) or "(no changes)",
            data={"stat": stat, "diff": truncate(body, 30_000)},
        )


class GitLogTool(Tool):
    name = "git_log"
    summary = "Recent commits"
    description = "List recent commits with hash, author, date and subject."
    parameters = object_schema(
        {
            "path": string_prop("Repository path.", default="."),
            "limit": int_prop("Number of commits.", minimum=1, maximum=50, default=10),
        }
    )
    risk = Risk.LOW
    requires = ["git.read"]
    tags = ["development", "git"]
    timeout_s = 30

    async def run(self, ctx: ToolContext, path: str = ".", limit: int = 10, **_: Any) -> ToolResult:
        root = _resolve(ctx, path, capability="fs.read")
        code, stdout, stderr = await _git(
            root, "log", f"-{max(1, min(int(limit), 50))}", "--pretty=%h|%an|%ad|%s", "--date=short"
        )
        if code != 0:
            return ToolResult.failure(f"git log failed: {stderr.strip()}")
        commits = []
        for line in stdout.splitlines():
            parts = line.split("|", 3)
            if len(parts) == 4:
                commits.append({"hash": parts[0], "author": parts[1], "date": parts[2], "subject": parts[3]})
        return ToolResult.success(stdout.strip() or "(no commits)", data={"commits": commits})


class GitCommitTool(Tool):
    name = "git_commit"
    summary = "Stage and commit changes"
    description = "Stage the given files (or everything) and create a commit with the given message."
    parameters = object_schema(
        {
            "message": string_prop("Commit message."),
            "path": string_prop("Repository path.", default="."),
            "files": array_prop("Specific files to stage. Empty stages everything."),
        },
        required=["message"],
    )
    risk = Risk.MEDIUM
    reversibility = Reversibility.RECOVERABLE
    requires = ["git.write"]
    tags = ["development", "git", "write"]
    timeout_s = 60

    async def run(
        self,
        ctx: ToolContext,
        message: str,
        path: str = ".",
        files: list[str] | None = None,
        **_: Any,
    ) -> ToolResult:
        root = _resolve(ctx, path, capability="fs.write")
        if not message.strip():
            return ToolResult.failure("commit message is empty")

        add_args = ["add", "--"] + list(files) if files else ["add", "-A"]
        code, _, stderr = await _git(root, *add_args)
        if code != 0:
            return ToolResult.failure(f"git add failed: {stderr.strip()}")

        code, stdout, stderr = await _git(root, "commit", "-m", message)
        if code != 0:
            combined = (stdout + stderr).strip()
            if "nothing to commit" in combined.lower():
                return ToolResult.failure("nothing to commit — the working tree is clean")
            return ToolResult.failure(f"git commit failed: {combined}")
        code, head, _ = await _git(root, "rev-parse", "--short", "HEAD")
        return ToolResult.success(
            f"committed {head.strip()}: {message.splitlines()[0]}",
            data={"commit": head.strip(), "message": message},
        )


class GitBranchTool(Tool):
    name = "git_branch"
    summary = "List, create or switch branches"
    description = "Without arguments, lists branches. With `name`, creates and optionally switches."
    parameters = object_schema(
        {
            "path": string_prop("Repository path.", default="."),
            "name": string_prop("Branch to create or switch to."),
            "create": bool_prop("Create the branch if it does not exist.", default=False),
        }
    )
    risk = Risk.MEDIUM
    reversibility = Reversibility.REVERSIBLE
    requires = ["git.write"]
    tags = ["development", "git"]
    timeout_s = 30

    async def run(
        self,
        ctx: ToolContext,
        path: str = ".",
        name: str = "",
        create: bool = False,
        **_: Any,
    ) -> ToolResult:
        root = _resolve(ctx, path, capability="fs.read")
        if not name:
            code, stdout, stderr = await _git(root, "branch", "--list")
            if code != 0:
                return ToolResult.failure(f"git branch failed: {stderr.strip()}")
            current_code, current, _ = await _git(root, "rev-parse", "--abbrev-ref", "HEAD")
            return ToolResult.success(
                stdout.strip() or "(no branches)",
                data={"branches": [b.strip().lstrip("* ") for b in stdout.splitlines() if b.strip()],
                      "current": current.strip() if current_code == 0 else None},
            )
        args = ["checkout", "-b", name] if create else ["checkout", name]
        code, stdout, stderr = await _git(root, *args)
        if code != 0:
            return ToolResult.failure(f"git checkout failed: {(stderr or stdout).strip()}")
        return ToolResult.success(f"now on branch {name}", data={"branch": name})


def build_development_tools() -> list[Tool]:
    return [
        ProjectDetectTool(),
        CodeReadSymbolsTool(),
        CodeApplyPatchTool(),
        GitStatusTool(),
        GitDiffTool(),
        GitLogTool(),
        GitCommitTool(),
        GitBranchTool(),
    ]


__all__ = [
    "ProjectDetectTool",
    "CodeReadSymbolsTool",
    "CodeApplyPatchTool",
    "GitStatusTool",
    "GitDiffTool",
    "GitLogTool",
    "GitCommitTool",
    "GitBranchTool",
    "build_development_tools",
]