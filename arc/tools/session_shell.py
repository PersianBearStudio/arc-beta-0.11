"""A persistent PowerShell session.

Every ``shell_run`` call today starts a fresh process, so ``Set-Location``, ``$env:``
assignments, activated virtualenvs and started background jobs vanish between steps.
That is why a multi-step build or "cd into the repo, then run the tests" cannot work.

This module keeps one process alive and feeds it commands, which is what a coding loop
actually needs. The session is shared per kernel and guarded by a lock so two missions
cannot interleave their state.
"""

from __future__ import annotations

import asyncio
import shutil
import sys
from typing import Any

from arc.logging_setup import get_logger

log = get_logger(__name__)

IS_WINDOWS = sys.platform == "win32"
CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0

#: Printed after each command so the reader knows where output ends.
SENTINEL = "<<ARC_DONE:"
MARKER = "__ARC_EXIT__"

POWERSHELL = shutil.which("pwsh") or shutil.which("powershell.exe") or shutil.which("powershell") or "powershell.exe"

#: A tiny REPL: read a line, run it, print output, print the exit marker.
REPL = r"""
$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { break }
    if ($line -eq '__ARC_EXIT__') { break }
    if ([string]::IsNullOrWhiteSpace($line)) { continue }
    $ok = $true
    try {
        $out = Invoke-Expression $line 2>&1 | Out-String
    } catch {
        $out = $_.Exception.Message
        $ok = $false
    }
    if (-not $?) { $ok = $false }
    if ($out) { [Console]::Out.Write($out) }
    $code = 0
    if (-not $ok) { $code = 1 }
    if ($LASTEXITCODE -ne $null -and $LASTEXITCODE -ne 0) { $code = $LASTEXITCODE }
    [Console]::Out.Write("`n" + '<<ARC_DONE:' + $code + '>>' + "`n")
    [Console]::Out.Flush()
}
"""


class PersistentShell:
    """One long-lived PowerShell process, serialised by a lock."""

    def __init__(self, *, cwd: str | None = None, timeout_s: float = 120.0) -> None:
        self._process: asyncio.subprocess.Process | None = None
        self._lock = asyncio.Lock()
        self._cwd = cwd
        self._timeout = timeout_s
        self._commands = 0

    @property
    def alive(self) -> bool:
        return self._process is not None and self._process.returncode is None

    @property
    def commands_run(self) -> int:
        return self._commands

    # ------------------------------------------------------------------

    async def _ensure(self) -> None:
        if self.alive:
            return
        if self._process is not None:
            log.info("the shell session ended (code %s); starting a new one", self._process.returncode)
        import os

        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        self._process = await asyncio.create_subprocess_exec(
            POWERSHELL,
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            REPL,
            cwd=self._cwd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=env,
            creationflags=CREATE_NO_WINDOW,
        )
        self._commands = 0
        log.info("persistent shell started (%s)", POWERSHELL)

    async def run(self, command: str, *, timeout_s: float | None = None) -> tuple[int, str]:
        """Run one command in the session and return ``(exit_code, output)``."""
        if not command.strip():
            return 0, ""
        async with self._lock:
            await self._ensure()
            process = self._process
            assert process is not None and process.stdin and process.stdout
            single_line = " ; ".join(
                part.strip() for part in command.splitlines() if part.strip()
            )
            try:
                process.stdin.write((single_line + "\n").encode("utf-8", "replace"))
                await process.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                await self.reset()
                return 1, "the shell session had died and was restarted; run the command again"

            limit = timeout_s if timeout_s is not None else self._timeout
            buffer: list[str] = []
            try:
                code = await asyncio.wait_for(self._read_until_done(process, buffer), timeout=limit)
            except TimeoutError:
                await self.reset()
                partial = "".join(buffer)
                return -1, (partial + f"\n[the command exceeded {limit:.0f}s; the session was reset]")
            self._commands += 1
            return code, "".join(buffer)

    async def _read_until_done(self, process: asyncio.subprocess.Process, buffer: list[str]) -> int:
        assert process.stdout is not None
        while True:
            raw = await process.stdout.readline()
            if not raw:
                return 1
            line = raw.decode("utf-8", errors="replace")
            if SENTINEL in line:
                head, _, tail = line.partition(SENTINEL)
                if head:
                    buffer.append(head)
                digits = tail.split(">>", 1)[0].strip()
                try:
                    return int(digits)
                except ValueError:
                    return 0
            buffer.append(line)

    async def reset(self) -> None:
        """Kill the session; the next command starts a clean one."""
        process, self._process = self._process, None
        if process is None:
            return
        try:
            if process.returncode is None:
                process.kill()
                await asyncio.wait_for(process.wait(), timeout=10)
        except (TimeoutError, ProcessLookupError, Exception):  # noqa: BLE001
            pass

    async def close(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        try:
            if process.stdin and process.returncode is None:
                try:
                    process.stdin.write((MARKER + "\n").encode("ascii"))
                    await process.stdin.drain()
                except (BrokenPipeError, ConnectionResetError):
                    pass
                await asyncio.wait_for(process.wait(), timeout=5)
        except Exception:  # noqa: BLE001
            pass
        finally:
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
            # Reap and close the pipes so no transport outlives this event loop.
            try:
                await asyncio.wait_for(process.wait(), timeout=5)
            except Exception:  # noqa: BLE001
                pass
            try:
                if process.stdin is not None:
                    process.stdin.close()
            except Exception:  # noqa: BLE001
                pass


_session: PersistentShell | None = None
_session_loop: Any = None


def get_shell_session(cwd: str | None = None) -> PersistentShell:
    """One session per event loop, so a dead loop cannot poison a live one."""
    global _session, _session_loop
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if _session is None or _session_loop is not loop:
        _session = PersistentShell(cwd=cwd)
        _session_loop = loop
    return _session


async def close_shell_session() -> None:
    global _session
    if _session is not None:
        await _session.close()
        _session = None


__all__ = ["PersistentShell", "get_shell_session", "close_shell_session", "SENTINEL"]