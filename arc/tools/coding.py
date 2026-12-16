"""Coding-loop tools: a test runner and a multi-file patch.

What a code agent is actually blocked on is *feedback* and *atomicity*:

* It edits a file, then has no idea whether it broke anything. ``run_tests`` closes
  that loop by detecting the project's suite and reporting pass/fail in one call.
* It fixes five files one at a time and leaves the tree half-changed when the third
  edit fails. ``code_apply_edits`` checks every anchor first, then writes — or writes
  nothing at all — and shows the diff either way.

Both follow the house rules: exact anchors, never fuzzy; the policy gate runs before
approval; the diff is what the user sees and approves.
"""

from __future__ import annotations

import difflib
import shlex
import sys
from pathlib import Path
from typing import Any

from arc.security.policy import PolicyDecision
from arc.tools.base import (
    Tool,
    ToolContext,
    ToolResult,
    bool_prop,
    int_prop,
    object_schema,
    string_prop,
)
from arc.tools.filesystem import _resolve
from arc.tools.shell import MAX_OUTPUT, POWERSHELL, _run_process
from arc.types import Reversibility, Risk
from arc.util import truncate

#: Recognised suites, in the order they are tried.
PYTEST_MARKERS = ("pytest.ini", "tox.ini", "conftest.py")
NODE_LOCKFILES = ("package-lock.json", "pnpm-lock.yaml", "yarn.lock")


def _detect_suite(root: Path) -> tuple[str, list[str]] | None:
    """Return ``(framework, argv)`` for the project rooted at ``root``.

    Only well-known, non-destructive commands are produced. Detection prefers the
    most specific signal (an explicit script) over a guess.
    """
    if (root / "package.json").is_file():
        try:
            import json

            data = json.loads((root / "package.json").read_text(encoding="utf-8"))
            scripts = data.get("scripts") or {}
            if str(scripts.get("test") or "").strip() and "no test specified" not in str(
                scripts.get("test")
            ):
                if (root / "pnpm-lock.yaml").is_file():
                    return "npm", ["pnpm", "test"]
                if (root / "yarn.lock").is_file():
                    return "npm", ["yarn", "test"]
                return "npm", ["npm", "test", "--silent"]
        except (OSError, ValueError):
            pass

    if (root / "Cargo.toml").is_file():
        return "cargo", ["cargo", "test"]

    if (root / "go.mod").is_file():
        return "go", ["go", "test", "./..."]

    pyproject = root / "pyproject.toml"
    looks_python = (
        pyproject.is_file()
        or (root / "setup.py").is_file()
        or (root / "requirements.txt").is_file()
        or (root / "tests").is_dir()
        or (root / "test").is_dir()
    )
    if looks_python:
        has_pytest = bool(list(root.glob("test_*.py"))) or bool(list(root.glob("**/test_*.py")))
        if pyproject.is_file():
            try:
                text = pyproject.read_text(encoding="utf-8", errors="replace")
                has_pytest = has_pytest or "pytest" in text
            except OSError:
                pass
        has_pytest = has_pytest or any((root / marker).is_file() for marker in PYTEST_MARKERS)
        if has_pytest:
            return "pytest", [sys.executable, "-m", "pytest", "-q"]
        return "python", [sys.executable, "-m", "unittest", "discover"]

    if (root / "Makefile").is_file():
        try:
            if "test:" in (root / "Makefile").read_text(encoding="utf-8", errors="replace"):
                return "make", ["make", "test"]
        except OSError:
            pass
    return None


def _parse_counts(framework: str, output: str) -> dict[str, Any]:
    """Best-effort pass/fail tally. Never raises; returns what it can read."""
    import re

    counts: dict[str, Any] = {"passed": 0, "failed": 0, "errors": 0, "skipped": 0}
    patterns = {
        "passed": r"(\d+)\s+passed",
        "failed": r"(\d+)\s+failed",
        "errors": r"(\d+)\s+error",
        "skipped": r"(\d+)\s+skipped",
    }
    for key, pattern in patterns.items():
        found = re.findall(pattern, output)
        if found:
            counts[key] = max(int(value) for value in found)
    if framework == "npm":
        # jest / mocha phrasing
        match = re.search(r"Tests:\s+(.*)", output)
        if match:
            for key in ("passed", "failed", "skipped"):
                found = re.search(rf"(\d+)\s+{key}", match.group(1))
                if found:
                    counts[key] = int(found.group(1))
    return counts


def _tail(text: str, limit: int = 4_000) -> str:
    cleaned = (text or "").rstrip()
    if len(cleaned) <= limit:
        return cleaned
    return "…\n" + cleaned[-limit:]


class TestRunTool(Tool):
    name = "run_tests"
    summary = "Run the project's test suite"
    description = (
        "Detect and run the test suite for a project (pytest, npm, cargo, go, make) and "
        "report pass/fail counts plus the output tail. Use it after editing code to check "
        "the change actually works. Pass `command` to override detection, or `args` to add "
        "flags such as a specific file."
    )
    parameters = object_schema(
        {
            "path": string_prop("Project directory to test.", default="."),
            "command": string_prop("Override the detected test command."),
            "args": string_prop("Extra arguments appended to the detected command."),
            "timeout_s": int_prop(
                "Timeout in seconds.", minimum=5, maximum=1_800, default=300
            ),
        }
    )
    risk = Risk.MEDIUM
    reversibility = Reversibility.RECOVERABLE
    requires = ["shell.exec"]
    tags = ["development", "test"]
    timeout_s = 900

    async def precheck(self, ctx: ToolContext, **kwargs: Any) -> PolicyDecision:
        command = kwargs.get("command")
        if command:
            decision = ctx.policy.check_command(str(command))
            if not decision.allowed:
                return decision
        path = str(kwargs.get("path") or ".")
        full = Path(path) if Path(path).is_absolute() else ctx.workdir / path
        return ctx.policy.check_path(full, capability="fs.read")

    async def run(
        self,
        ctx: ToolContext,
        path: str = ".",
        command: str = "",
        args: str = "",
        timeout_s: int = 300,
        **_: Any,
    ) -> ToolResult:
        root = _resolve(ctx, path, capability="fs.read")
        if not root.is_dir():
            return ToolResult.failure(f"not a directory: {root}")

        if command:
            framework = "custom"
            # A hand-written command is parsed by PowerShell, so paths with spaces and
            # quoting behave exactly as they would in a terminal.
            argv = [
                POWERSHELL,
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                command,
            ]
            checked = command
        else:
            detected = _detect_suite(root)
            if detected is None:
                return ToolResult.failure(
                    "I could not find a test suite here. Pass an explicit `command`, "
                    "e.g. command=\"python -m pytest tests -q\"."
                )
            framework, argv = detected
            if args:
                argv = argv + shlex.split(args, posix=False)
            checked = " ".join(argv)

        if not argv:
            return ToolResult.failure("empty test command")

        decision = ctx.policy.check_command(checked)
        if not decision.allowed:
            return ToolResult.failure(decision.reason, data={"blocked": True})

        timeout = max(5.0, min(float(timeout_s), 1_800.0))
        code, stdout, stderr, timed_out = await _run_process(
            argv, cwd=root, timeout=timeout
        )
        output = (stdout or "") + (("\n" + stderr) if stderr.strip() else "")

        if timed_out:
            return ToolResult.failure(
                f"the test run exceeded {timeout:.0f}s and was terminated",
                output=truncate(output, MAX_OUTPUT),
                data={"framework": framework, "command": checked, "timeout": True},
            )

        counts = _parse_counts(framework, output)
        passed = code == 0 and counts["failed"] == 0 and counts["errors"] == 0
        summary = (
            f"{framework}: exit {code} · {counts['passed']} passed, "
            f"{counts['failed']} failed, {counts['errors']} error(s), {counts['skipped']} skipped"
        )
        data = {
            "framework": framework,
            "command": checked,
            "cwd": str(root),
            "exit_code": code,
            **counts,
            "passed_suite": passed,
        }
        if code == 0:
            tail = _tail(output)
            body = summary if not tail else f"{summary}\n{tail}"
            return ToolResult.success(body, data=data)
        return ToolResult.failure(summary, output=truncate(output, MAX_OUTPUT), data=data)


EDIT_ITEM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "description": "File to edit."},
        "find": {"type": "string", "description": "Exact text to replace (must be unique in the file)."},
        "replace": {"type": "string", "description": "Replacement text."},
        "content": {"type": "string", "description": "Full replacement content for the whole file."},
    },
    "required": ["path"],
    "additionalProperties": False,
}


class CodeApplyEditsTool(Tool):
    name = "code_apply_edits"
    summary = "Apply several file edits in one atomic step"
    description = (
        "Apply a batch of edits across one or more files. Each edit is an exact-anchor "
        "replacement (`find`+`replace`) or a whole-file rewrite (`content`). Every anchor "
        "is verified first: if any is missing or ambiguous, nothing is written. Set "
        "`dry_run=true` to preview the unified diff without touching the files."
    )
    parameters = object_schema(
        {
            "edits": {
                "type": "array",
                "description": "The edits to apply, in order.",
                "items": EDIT_ITEM_SCHEMA,
                "minItems": 1,
                "maxItems": 40,
            },
            "dry_run": bool_prop("Show the diff without writing anything.", default=False),
        },
        required=["edits"],
    )
    risk = Risk.HIGH
    reversibility = Reversibility.RECOVERABLE
    requires = ["fs.write"]
    tags = ["development", "code", "edit"]
    timeout_s = 60

    def assess_risk(self, ctx: ToolContext | None, **kwargs: Any) -> Risk:
        return Risk.LOW if kwargs.get("dry_run") else Risk.HIGH

    async def precheck(self, ctx: ToolContext, **kwargs: Any) -> PolicyDecision:
        edits = kwargs.get("edits") or []
        if not isinstance(edits, list) or not edits:
            return PolicyDecision(False, "provide at least one edit", "fs.write", self.risk)
        for edit in edits:
            if not isinstance(edit, dict):
                return PolicyDecision(False, "each edit must be an object", "fs.write", self.risk)
            path = edit.get("path")
            if not path:
                return PolicyDecision(False, "every edit needs a path", "fs.write", self.risk)
            full = Path(str(path)) if Path(str(path)).is_absolute() else ctx.workdir / str(path)
            decision = ctx.policy.check_path(full, write=True, capability="fs.write")
            if not decision.allowed:
                return decision
        return PolicyDecision(True, "", "fs.write", self.risk)

    async def run(
        self, ctx: ToolContext, edits: list[dict[str, Any]], dry_run: bool = False, **_: Any
    ) -> ToolResult:
        if not edits:
            return ToolResult.failure("provide at least one edit")

        planned: list[dict[str, Any]] = []
        problems: list[str] = []
        for index, edit in enumerate(edits):
            path_arg = str(edit.get("path") or "")
            if not path_arg:
                problems.append(f"edit {index + 1}: missing path")
                continue
            try:
                target = _resolve(ctx, path_arg, capability="fs.write")
            except PermissionError as exc:
                problems.append(f"edit {index + 1}: {exc}")
                continue

            before = ""
            if target.exists():
                try:
                    before = target.read_text(encoding="utf-8")
                except OSError as exc:
                    problems.append(f"edit {index + 1}: cannot read {target}: {exc}")
                    continue

            if edit.get("content") is not None:
                after = str(edit["content"])
            else:
                find = str(edit.get("find") or "")
                if not find:
                    problems.append(
                        f"edit {index + 1}: needs either `content` or `find`+`replace`"
                    )
                    continue
                occurrences = before.count(find)
                if occurrences == 0:
                    problems.append(
                        f"edit {index + 1}: anchor not found in {target.name} — read the file "
                        "again and copy the exact text"
                    )
                    continue
                if occurrences > 1:
                    problems.append(
                        f"edit {index + 1}: anchor appears {occurrences} times in "
                        f"{target.name}; include more context"
                    )
                    continue
                after = before.replace(find, str(edit.get("replace") or ""), 1)

            planned.append(
                {
                    "path": target,
                    "before": before,
                    "after": after,
                    "existed": target.exists(),
                }
            )

        if problems:
            return ToolResult.failure(
                "nothing was written:\n  " + "\n  ".join(problems),
                data={"problems": problems, "files": len(planned)},
            )

        diffs = [_unified(item["path"], item["before"], item["after"]) for item in planned]
        combined = truncate("\n".join(diff for diff in diffs if diff), 10_000)
        added = sum(_delta(item["before"], item["after"])[0] for item in planned)
        removed = sum(_delta(item["before"], item["after"])[1] for item in planned)
        files = [str(item["path"]) for item in planned]

        if dry_run:
            return ToolResult.success(
                f"dry run: {len(files)} file(s) would change (+{added} / -{removed})\n{combined}",
                data={
                    "dry_run": True,
                    "files": files,
                    "lines_added": added,
                    "lines_removed": removed,
                },
            )

        written: list[str] = []
        try:
            from arc.util import atomic_write_text

            for item in planned:
                item["path"].parent.mkdir(parents=True, exist_ok=True)
                atomic_write_text(item["path"], item["after"])
                written.append(str(item["path"]))
        except OSError as exc:
            return ToolResult.failure(
                f"wrote {len(written)} file(s) before failing: {exc}\n"
                f"already changed: {', '.join(written) or 'none'}",
                output=combined,
                data={"files": written, "error": str(exc)},
            )

        return ToolResult.success(
            f"applied {len(files)} edit(s) (+{added} / -{removed}) across {len(files)} file(s)\n{combined}",
            data={
                "dry_run": False,
                "files": files,
                "lines_added": added,
                "lines_removed": removed,
                "diff": combined,
            },
        )


def _unified(path: Path, before: str, after: str) -> str:
    if before == after:
        return ""
    return "\n".join(
        difflib.unified_diff(
            before.splitlines(),
            after.splitlines(),
            fromfile=str(path),
            tofile=str(path),
            lineterm="",
            n=3,
        )
    )


def _delta(before: str, after: str) -> tuple[int, int]:
    added = removed = 0
    for line in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0):
        if line.startswith("+") and not line.startswith("+++"):
            added += 1
        elif line.startswith("-") and not line.startswith("---"):
            removed += 1
    return added, removed


def build_coding_tools() -> list[Tool]:
    return [TestRunTool(), CodeApplyEditsTool()]


__all__ = [
    "TestRunTool",
    "CodeApplyEditsTool",
    "build_coding_tools",
    "_detect_suite",
    "_parse_counts",
]
