"""Shell, process and application tools.

Execution model: ``asyncio`` subprocesses with no console window, a hard timeout, an
encoding shim so Persian and box-drawing characters survive the pipe, and a process
tree kill on timeout (otherwise a stuck PowerShell child keeps the port/handle).

Commands are screened against the policy denylist before approval is even requested,
so the agent cannot talk a human into approving ``format c:``.
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import subprocess
import sys
import time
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
from arc.types import Reversibility, Risk
from arc.util import truncate

IS_WINDOWS = sys.platform == "win32"
CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0
DETACHED_PROCESS = 0x00000008 if IS_WINDOWS else 0
CREATE_NEW_PROCESS_GROUP = 0x00000200 if IS_WINDOWS else 0

MAX_OUTPUT = 40_000
DEFAULT_TIMEOUT = 60.0
MAX_TIMEOUT = 600.0

POWERSHELL = shutil.which("powershell.exe") or shutil.which("powershell") or "powershell.exe"


def _encode_script(command: str, *, fail_on_error: bool) -> str:
    """Wrap a user command so output is UTF-8 and failures are visible."""
    prelude = [
        "$ProgressPreference = 'SilentlyContinue'",
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8",
        "$OutputEncoding = [System.Text.Encoding]::UTF8",
    ]
    if fail_on_error:
        prelude.append("$ErrorActionPreference = 'Stop'")
    return "\n".join(prelude) + "\n" + command


async def _run_process(
    argv: list[str],
    *,
    cwd: Path | None,
    timeout: float,
    env: dict[str, str] | None = None,
    stdin_text: str | None = None,
) -> tuple[int, str, str, bool]:
    """Run a process and return ``(returncode, stdout, stderr, timed_out)``."""
    process_env = dict(os.environ)
    process_env["PYTHONIOENCODING"] = "utf-8"
    # Make `python`/`pip` inside the shell resolve to the interpreter running A.R.C,
    # so a package the agent installs is the one the server can actually import.
    scripts_dir = str(Path(sys.executable).resolve().parent)
    path_key = next((key for key in process_env if key.lower() == "path"), "PATH")
    parts = [part for part in (process_env.get(path_key) or "").split(os.pathsep) if part]
    if scripts_dir not in parts:
        process_env[path_key] = os.pathsep.join([scripts_dir, *parts])
    if env:
        process_env.update(env)
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(cwd) if cwd else None,
            stdin=asyncio.subprocess.PIPE if stdin_text is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=CREATE_NO_WINDOW,
            env=process_env,
        )
    except FileNotFoundError as exc:
        return 127, "", f"executable not found: {exc}", False
    except OSError as exc:
        return 126, "", f"cannot start process: {exc}", False

    payload = stdin_text.encode("utf-8", "replace") if stdin_text is not None else None
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(payload), timeout=timeout)
        return process.returncode or 0, _decode(stdout), _decode(stderr), False
    except TimeoutError:
        await _kill_tree(process)
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=5)
        except (TimeoutError, ProcessLookupError):
            stdout, stderr = b"", b""
        return -1, _decode(stdout), _decode(stderr), True


def _decode(raw: bytes | None) -> str:
    if not raw:
        return ""
    return raw.decode("utf-8", errors="replace")


async def _kill_tree(process: asyncio.subprocess.Process) -> None:
    pid = process.pid
    try:
        if IS_WINDOWS:
            killer = await asyncio.create_subprocess_exec(
                "taskkill", "/F", "/T", "/PID", str(pid),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
            )
            await asyncio.wait_for(killer.wait(), timeout=10)
        else:
            process.kill()
    except (TimeoutError, OSError, ProcessLookupError):
        try:
            process.kill()
        except ProcessLookupError:
            pass


class ShellRunTool(Tool):
    name = "shell_run"
    summary = "Run a PowerShell command"
    description = (
        "Execute a PowerShell command and return its stdout/stderr. Use this for system "
        "tasks, file operations that the filesystem tools do not cover, and Windows "
        "administration. Output is UTF-8 decoded."
    )
    parameters = object_schema(
        {
            "command": string_prop("The PowerShell command to run."),
            "cwd": string_prop("Working directory."),
            "timeout_s": int_prop("Timeout in seconds.", minimum=1, maximum=int(MAX_TIMEOUT)),
            "fail_on_error": bool_prop(
                "Treat non-terminating errors as failures (ErrorActionPreference=Stop).",
                default=True,
            ),
        },
        required=["command"],
    )
    risk = Risk.HIGH
    reversibility = Reversibility.RECOVERABLE
    requires = ["shell.exec"]
    tags = ["shell", "powershell"]
    timeout_s = 120

    async def precheck(self, ctx: ToolContext, **kwargs: Any) -> PolicyDecision:
        decision = ctx.policy.check_command(str(kwargs.get("command") or ""))
        if not decision.allowed:
            return decision
        cwd = kwargs.get("cwd")
        if cwd:
            path = Path(str(cwd))
            full = path if path.is_absolute() else ctx.workdir / path
            return ctx.policy.check_path(full, capability="fs.read")
        return PolicyDecision(True, "", "shell.exec", self.risk)

    async def run(
        self,
        ctx: ToolContext,
        command: str,
        cwd: str | None = None,
        timeout_s: int = DEFAULT_TIMEOUT,
        fail_on_error: bool = True,
        **_: Any,
    ) -> ToolResult:
        if not command.strip():
            return ToolResult.failure("command is empty")
        decision = ctx.policy.check_command(command)
        if not decision.allowed:
            return ToolResult.failure(decision.reason, data={"blocked": True})

        working = ctx.workdir
        if cwd:
            candidate = Path(cwd)
            working = candidate if candidate.is_absolute() else ctx.workdir / candidate
            if not working.exists():
                return ToolResult.failure(f"working directory does not exist: {working}")

        timeout = max(1.0, min(float(timeout_s), MAX_TIMEOUT))
        script = _encode_script(command, fail_on_error=fail_on_error)
        started = time.perf_counter()
        code, stdout, stderr, timed_out = await _run_process(
            [
                POWERSHELL,
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                script,
            ],
            cwd=working,
            timeout=timeout,
        )
        elapsed = time.perf_counter() - started

        if timed_out:
            return ToolResult.failure(
                f"command timed out after {timeout:.0f}s and was terminated",
                output=truncate(stdout, MAX_OUTPUT),
                data={"timeout": True, "cwd": str(working), "elapsed_s": round(elapsed, 2)},
            )

        combined = stdout.rstrip()
        if stderr.strip():
            combined += ("\n" if combined else "") + "STDERR:\n" + stderr.rstrip()
        combined = truncate(combined, MAX_OUTPUT)

        ok = code == 0
        payload = {
            "exit_code": code,
            "cwd": str(working),
            "elapsed_s": round(elapsed, 2),
            "stdout": truncate(stdout, MAX_OUTPUT),
            "stderr": truncate(stderr, MAX_OUTPUT),
        }
        if ok:
            return ToolResult.success(
                combined or f"(no output, exit 0 in {elapsed:.2f}s)", data=payload
            )
        return ToolResult.failure(
            f"exit code {code}" + (f": {truncate(stderr.strip(), 400)}" if stderr.strip() else ""),
            output=combined,
            data=payload,
        )


class ShellSessionTool(Tool):
    name = "shell_session"
    summary = "Run commands in a persistent PowerShell session"
    description = (
        "Like shell_run, but the process stays alive between calls, so `cd`/`Set-Location`, "
        "`$env:` assignments, activated virtualenvs and started jobs persist. Use this for "
        "multi-step work: switch into a project, set variables, then run a build or tests. "
        "Pass reset=true to discard the session and start clean."
    )
    parameters = object_schema(
        {
            "command": string_prop("The PowerShell command to run in the session."),
            "cwd": string_prop("Switch the session to this directory first."),
            "timeout_s": int_prop("Timeout in seconds.", minimum=1, maximum=int(MAX_TIMEOUT)),
            "reset": bool_prop("Discard the current session and start a fresh one.", default=False),
        },
        required=["command"],
    )
    risk = Risk.HIGH
    reversibility = Reversibility.RECOVERABLE
    requires = ["shell.exec"]
    tags = ["shell", "powershell", "session"]
    timeout_s = 120

    async def precheck(self, ctx: ToolContext, **kwargs: Any) -> PolicyDecision:
        decision = ctx.policy.check_command(str(kwargs.get("command") or ""))
        if not decision.allowed:
            return decision
        cwd = kwargs.get("cwd")
        if cwd:
            path = Path(str(cwd))
            full = path if path.is_absolute() else ctx.workdir / path
            return ctx.policy.check_path(full, capability="fs.read")
        return PolicyDecision(True, "", "shell.exec", self.risk)

    async def run(
        self,
        ctx: ToolContext,
        command: str = "",
        cwd: str | None = None,
        timeout_s: int = DEFAULT_TIMEOUT,
        reset: bool = False,
        **_: Any,
    ) -> ToolResult:
        from arc.tools.session_shell import close_shell_session, get_shell_session

        if reset:
            await close_shell_session()
            return ToolResult.success("shell session reset; the next command starts clean")

        if not command.strip():
            return ToolResult.failure("command is empty")
        decision = ctx.policy.check_command(command)
        if not decision.allowed:
            return ToolResult.failure(decision.reason, data={"blocked": True})

        target = ctx.workdir
        if cwd:
            candidate = Path(cwd)
            target = candidate if candidate.is_absolute() else ctx.workdir / candidate
            if not target.exists():
                return ToolResult.failure(f"working directory does not exist: {target}")

        timeout = max(1.0, min(float(timeout_s), MAX_TIMEOUT))
        session = get_shell_session(cwd=str(target))
        # Keep the shared session pointed at this turn's working directory.
        located = f"Set-Location -LiteralPath '{str(target).replace(chr(39), chr(39) * 2)}' ; {command}"
        started = time.perf_counter()
        code, output = await session.run(located, timeout_s=timeout)
        elapsed = time.perf_counter() - started
        combined = truncate(output.rstrip(), MAX_OUTPUT) or f"(no output, exit {code} in {elapsed:.2f}s)"
        payload = {
            "exit_code": code,
            "cwd": str(target),
            "elapsed_s": round(elapsed, 2),
            "commands_in_session": session.commands_run,
            "output": combined,
        }
        if code == 0:
            return ToolResult.success(combined, data=payload)
        if code == -1:
            return ToolResult.failure(
                f"command exceeded {timeout:.0f}s; the session was reset", output=combined, data=payload
            )
        return ToolResult.failure(f"exit code {code}", output=combined, data=payload)


class ShellCmdTool(Tool):
    name = "shell_run_cmd"
    summary = "Run a cmd.exe command"
    description = "Execute a legacy cmd.exe command. Prefer shell_run unless a tool requires cmd syntax."
    parameters = object_schema(
        {
            "command": string_prop("The cmd.exe command to run."),
            "cwd": string_prop("Working directory."),
            "timeout_s": int_prop("Timeout in seconds.", minimum=1, maximum=int(MAX_TIMEOUT)),
        },
        required=["command"],
    )
    risk = Risk.HIGH
    reversibility = Reversibility.RECOVERABLE
    requires = ["shell.exec"]
    tags = ["shell", "cmd"]
    timeout_s = 120

    async def precheck(self, ctx: ToolContext, **kwargs: Any) -> PolicyDecision:
        return ctx.policy.check_command(str(kwargs.get("command") or ""))

    async def run(
        self,
        ctx: ToolContext,
        command: str,
        cwd: str | None = None,
        timeout_s: int = DEFAULT_TIMEOUT,
        **_: Any,
    ) -> ToolResult:
        decision = ctx.policy.check_command(command)
        if not decision.allowed:
            return ToolResult.failure(decision.reason, data={"blocked": True})
        working = ctx.workdir
        if cwd:
            candidate = Path(cwd)
            working = candidate if candidate.is_absolute() else ctx.workdir / candidate
        timeout = max(1.0, min(float(timeout_s), MAX_TIMEOUT))
        code, stdout, stderr, timed_out = await _run_process(
            ["cmd.exe", "/d", "/c", command], cwd=working, timeout=timeout
        )
        if timed_out:
            return ToolResult.failure(f"command timed out after {timeout:.0f}s", output=truncate(stdout, MAX_OUTPUT))
        combined = truncate((stdout + ("\n" + stderr if stderr.strip() else "")).strip(), MAX_OUTPUT)
        if code == 0:
            return ToolResult.success(combined or "(no output)", data={"exit_code": code})
        return ToolResult.failure(
            f"exit code {code}", output=combined, data={"exit_code": code, "stderr": stderr}
        )


class ProcessListTool(Tool):
    name = "process_list"
    summary = "List running processes"
    description = "List processes with pid, name, cpu percent, memory and start time. Optionally filter by name."
    parameters = object_schema(
        {
            "filter": string_prop("Substring match on the process name."),
            "limit": int_prop("Maximum rows.", minimum=1, maximum=200, default=40),
            "sort": string_prop("Sort order.", enum=["memory", "cpu", "name"], default="memory"),
        }
    )
    risk = Risk.LOW
    requires = ["process.read"]
    tags = ["system", "process"]

    async def run(self, ctx: ToolContext, filter: str = "", limit: int = 40, sort: str = "memory", **_: Any) -> ToolResult:
        try:
            import psutil
        except ImportError:
            return ToolResult.failure("psutil is not installed")
        rows: list[dict[str, Any]] = []
        for process in psutil.process_iter(["pid", "name", "cpu_percent", "memory_info", "create_time"]):
            ctx.check_cancel()
            try:
                info = process.info
                name = info.get("name") or ""
                if filter and filter.lower() not in name.lower():
                    continue
                memory = info.get("memory_info")
                rows.append(
                    {
                        "pid": info.get("pid"),
                        "name": name,
                        "cpu": round(info.get("cpu_percent") or 0.0, 1),
                        "memory_mb": round((memory.rss / 1024 / 1024) if memory else 0.0, 1),
                        "started": time.strftime("%Y-%m-%d %H:%M", time.localtime(info.get("create_time") or 0)),
                    }
                )
            except (psutil.NoSuchProcess, psutil.AccessDenied, KeyError):
                continue
        key = {"memory": "memory_mb", "cpu": "cpu", "name": "name"}.get(sort, "memory_mb")
        rows.sort(key=lambda row: row.get(key) or 0, reverse=key != "name")
        rows = rows[: max(1, min(int(limit), 200))]
        lines = [f"{len(rows)} process(es)"]
        for row in rows:
            lines.append(
                f"  {row['pid']:>7}  {row['cpu']:>5.1f}%  {row['memory_mb']:>8.1f}MB  {row['name']}"
            )
        return ToolResult.success("\n".join(lines), data={"processes": rows})


class ProcessKillTool(Tool):
    name = "process_kill"
    summary = "Terminate a process"
    description = "Terminate a process by pid or exact name. High risk: unsaved work in that process is lost."
    parameters = object_schema(
        {
            "pid": int_prop("Process id to terminate.", minimum=1),
            "name": string_prop("Exact process name, e.g. 'notepad.exe'."),
            "force": bool_prop("Force termination.", default=False),
        }
    )
    risk = Risk.HIGH
    reversibility = Reversibility.IRREVERSIBLE
    requires = ["process.control"]
    tags = ["system", "process", "destructive"]

    async def precheck(self, ctx: ToolContext, **kwargs: Any) -> PolicyDecision:
        if not kwargs.get("pid") and not kwargs.get("name"):
            return PolicyDecision(False, "provide either pid or name", "process.control", self.risk)
        pid = kwargs.get("pid")
        if pid and int(pid) in _protected_pids():
            return PolicyDecision(False, f"refusing to terminate critical system process {pid}", "process.control", self.risk)
        return PolicyDecision(True, "", "process.control", self.risk)

    async def run(self, ctx: ToolContext, pid: int | None = None, name: str | None = None, force: bool = False, **_: Any) -> ToolResult:
        try:
            import psutil
        except ImportError:
            return ToolResult.failure("psutil is not installed")
        targets = []
        if pid:
            try:
                targets = [psutil.Process(int(pid))]
            except psutil.NoSuchProcess:
                return ToolResult.failure(f"no process with pid {pid}")
        elif name:
            for process in psutil.process_iter(["name"]):
                if (process.info.get("name") or "").lower() == name.lower():
                    targets.append(process)
        if not targets:
            return ToolResult.failure(f"no process matched {name or pid}")
        killed: list[int] = []
        failed: list[dict[str, Any]] = []
        for process in targets:
            if process.pid in _protected_pids():
                failed.append({"pid": process.pid, "error": "protected system process"})
                continue
            try:
                process.terminate()
                process.wait(timeout=3)
                killed.append(process.pid)
            except psutil.TimeoutExpired:
                if force:
                    try:
                        process.kill()
                        killed.append(process.pid)
                    except psutil.Error as exc:
                        failed.append({"pid": process.pid, "error": str(exc)})
                else:
                    failed.append({"pid": process.pid, "error": "did not exit; pass force=true"})
            except psutil.Error as exc:
                failed.append({"pid": process.pid, "error": str(exc)})
        lines = [f"terminated {len(killed)} process(es): {killed}"]
        if failed:
            lines.append(f"failed: {failed}")
        return ToolResult.success("\n".join(lines), data={"killed": killed, "failed": failed})


#: Friendly names → executable names for apps people actually ask for.
_APP_ALIASES = {
    "word": "WINWORD.EXE",
    "winword": "WINWORD.EXE",
    "excel": "EXCEL.EXE",
    "powerpoint": "POWERPNT.EXE",
    "powerpnt": "POWERPNT.EXE",
    "outlook": "OUTLOOK.EXE",
    "onenote": "ONENOTE.EXE",
    "edge": "msedge.exe",
    "chrome": "chrome.exe",
    "firefox": "firefox.exe",
    "code": "Code.exe",
    "vscode": "Code.exe",
    "calc": "calc.exe",
    "calculator": "calc.exe",
    "notepad": "notepad.exe",
    "explorer": "explorer.exe",
    "paint": "mspaint.exe",
    "mspaint": "mspaint.exe",
    "cmd": "cmd.exe",
}

_OFFICE_ROOTS = (
    r"C:\Program Files\Microsoft Office\Root",
    r"C:\Program Files (x86)\Microsoft Office\Root",
)

#: Apps that install outside PATH and outside the Start Menu's top level.
_WELL_KNOWN = {
    "msedge.exe": (
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ),
    "chrome.exe": (
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ),
    "code.exe": (
        r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe",
    ),
}


def _start_menu_roots() -> list[Path]:
    roots: list[Path] = []
    for env in ("ProgramData", "APPDATA"):
        base = os.environ.get(env)
        if base:
            roots.append(Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    return [root for root in roots if root.is_dir()]


def _resolve_launch_target(target: str) -> Path | None:
    """Find an application that is not on PATH.

    ``shutil.which`` only sees PATH, but Office, Teams and most consumer apps are not
    there. Asking the agent to "open Word" previously failed with "target not found",
    which is a product bug, not a model mistake. We therefore also look in the Office
    installation tree, the per-user WindowsApps folder and the Start Menu shortcuts.
    """
    # Models write "calculator:", "Calculator (Windows)", or '"calc.exe"'. Normalise the
    # target so a stray colon, quotes or a parenthetical does not become a "not found".
    cleaned = (target or "").strip().strip("\"'").strip()
    if "(" in cleaned:
        cleaned = cleaned.split("(", 1)[0].strip()
    cleaned = cleaned.rstrip(":").strip()
    if cleaned:
        target = cleaned

    direct = Path(target)
    if direct.is_file():
        return direct

    on_path = shutil.which(target)
    if on_path:
        return Path(on_path)

    name = Path(target).name
    # Path.stem removes the real ".exe" suffix; str.rstrip(".exe") would strip the
    # characters '.', 'e' and 'x' and turn "max.exe" into "ma".
    stem = Path(name).stem.lower()
    executable = _APP_ALIASES.get(stem, name)
    if not executable.lower().endswith(".exe"):
        executable = f"{executable}.exe"

    # The alias may now be on PATH even though the original name was not ("calculator" →
    # "calc.exe"); check again before walking install trees and shortcuts.
    on_path = shutil.which(executable)
    if on_path:
        return Path(on_path)

    for root in _OFFICE_ROOTS:
        if not Path(root).is_dir():
            continue
        for candidate in Path(root).glob(f"Office*/{executable}"):
            if candidate.is_file():
                return candidate

    for configured in _WELL_KNOWN.get(executable.lower(), ()):
        candidate = Path(os.path.expandvars(configured))
        if candidate.is_file():
            return candidate

    local_apps = os.environ.get("LOCALAPPDATA")
    if local_apps:
        candidate = Path(local_apps) / "Microsoft" / "WindowsApps" / executable
        if candidate.is_file():
            return candidate
        # Per-user installs (Teams, VS Code, Discord, …) live under Programs\<Vendor>.
        programs = Path(local_apps) / "Programs"
        if programs.is_dir():
            direct = list(programs.glob(f"*/{executable}")) + list(programs.glob(f"*/*/{executable}"))
            for candidate in direct[:5]:
                if candidate.is_file():
                    return candidate

    stem = Path(executable).stem.lower()
    for root in _start_menu_roots():
        try:
            for shortcut in root.rglob("*.lnk"):
                name = shortcut.stem.lower()
                if name == stem or stem in name or name in stem:
                    return shortcut
        except OSError:
            continue
    return None


class AppLaunchTool(Tool):
    name = "app_launch"
    summary = "Launch an application, file or URL"
    description = (
        "Start an executable, open a document with its default application, or open a "
        "URL in the default browser. Returns the pid when one is available."
    )
    parameters = object_schema(
        {
            "target": string_prop("Executable path, document path, or http(s) URL."),
            "args": string_prop("Command-line arguments for an executable."),
            "cwd": string_prop("Working directory."),
        },
        required=["target"],
    )
    risk = Risk.MEDIUM
    reversibility = Reversibility.REVERSIBLE
    requires = ["app.launch"]
    tags = ["system", "app"]

    async def run(self, ctx: ToolContext, target: str, args: str = "", cwd: str | None = None, **_: Any) -> ToolResult:
        if not target.strip():
            return ToolResult.failure("target is empty")
        lowered = target.lower()
        working = ctx.workdir
        if cwd:
            candidate = Path(cwd)
            working = candidate if candidate.is_absolute() else ctx.workdir / candidate

        if lowered.startswith(("http://", "https://")):
            try:
                os.startfile(target)  # type: ignore[attr-defined]
            except OSError as exc:
                return ToolResult.failure(f"cannot open URL: {exc}")
            return ToolResult.success(f"opened {target} in the default browser", data={"target": target})

        path = Path(target)
        resolved = path if path.is_absolute() else ctx.workdir / path
        if not resolved.exists():
            found = await _search_target(target)
            if found is None:
                return ToolResult.failure(
                    f"could not find {target!r}. Tried PATH, the Office install tree, "
                    "the Start Menu and LOCALAPPDATA\\Microsoft\\WindowsApps. "
                    "Pass a full path to the executable if it lives somewhere else."
                )
            resolved = found

        try:
            if resolved.suffix.lower() == ".lnk":
                # A Start Menu shortcut launches correctly through the shell.
                os.startfile(str(resolved))  # type: ignore[attr-defined]
                return ToolResult.success(
                    f"opened {resolved.stem}", data={"target": str(resolved), "via": "shortcut"}
                )
            if resolved.suffix.lower() in {".exe", ".bat", ".cmd", ".ps1", ".msi"}:
                argv = [str(resolved)] + (args.split() if args else [])
                if resolved.suffix.lower() == ".ps1":
                    argv = [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(resolved)] + (
                        args.split() if args else []
                    )
                process = subprocess.Popen(  # noqa: S603 - explicit user target
                    argv,
                    cwd=str(working),
                    creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW,
                    close_fds=True,
                )
                return ToolResult.success(
                    f"launched {resolved.name} (pid {process.pid})",
                    data={"pid": process.pid, "target": str(resolved)},
                )
            os.startfile(str(resolved))  # type: ignore[attr-defined]
            return ToolResult.success(f"opened {resolved}", data={"target": str(resolved)})
        except OSError as exc:
            return ToolResult.failure(f"cannot launch {target}: {exc}")


async def _search_target(target: str) -> Path | None:
    """Run the filesystem search off the event loop."""
    from arc.runtime import run_blocking

    return await run_blocking(_resolve_launch_target, target, timeout=10)


def _protected_pids() -> set[int]:
    protected = {0, 4}
    if IS_WINDOWS:
        # Critical Windows processes; terminating them can bugcheck the machine.
        for name in ("csrss.exe", "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe", "smss.exe"):
            try:
                output = subprocess.run(
                    ["tasklist", "/FI", f"IMAGENAME eq {name}", "/FO", "CSV", "/NH"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    creationflags=CREATE_NO_WINDOW,
                ).stdout
                for line in output.splitlines():
                    match = re.match(r'"([^"]+)","(\d+)"', line)
                    if match:
                        protected.add(int(match.group(2)))
            except (OSError, subprocess.SubprocessError):
                continue
    return protected


__all__ = [
    "ShellRunTool",
    "ShellSessionTool",
    "ShellCmdTool",
    "ProcessListTool",
    "ProcessKillTool",
    "AppLaunchTool",
    "_run_process",
    "_encode_script",
]