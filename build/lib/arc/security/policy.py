"""Security policy: capabilities, filesystem scope, command denylist, risk gating.

This module is the single place that answers "is the agent allowed to do this?".
Tools call it; the registry enforces it; the security centre in the UI renders it.
The agent itself has no API to widen anything here — the policy is a read-only
function of the configuration file and of hard-coded invariants.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from arc.config import Settings
from arc.types import Risk
from arc.util import is_relative_to, normalize_space

#: Capability keys. Tools declare which ones they need; the policy grants or denies.
CAPABILITIES: dict[str, str] = {
    "fs.read": "Read files and list directories",
    "fs.write": "Create and modify files",
    "fs.delete": "Delete files and directories",
    "fs.search": "Search file contents and names",
    "shell.exec": "Run PowerShell and cmd commands",
    "process.read": "List running processes",
    "process.control": "Terminate processes",
    "app.launch": "Start applications",
    "browser.control": "Drive a browser",
    "network": "Make outbound network requests",
    "screen.capture": "Capture screen images",
    "screen.ocr": "Read text from the screen",
    "ui.read": "Inspect the UI Automation tree",
    "ui.control": "Click, type and focus controls",
    "clipboard.read": "Read the clipboard",
    "clipboard.write": "Write to the clipboard",
    "system.info": "Read hardware and OS information",
    "git.read": "Inspect repositories",
    "git.write": "Commit, branch and push",
    "registry.read": "Read the Windows registry",
    "registry.write": "Modify the Windows registry",
    "system.settings": "Change system settings",
    "package.install": "Install software packages",
    "self.modify": "Change A.R.C's own configuration or code",
    "credentials": "Access stored secrets",
    "purchase": "Spend money",
}


@dataclass(slots=True)
class PolicyDecision:
    allowed: bool
    reason: str = ""
    capability: str = ""
    risk: Risk = Risk.LOW

    def __bool__(self) -> bool:
        return self.allowed

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "reason": self.reason,
            "capability": self.capability,
            "risk": self.risk.value,
        }


class SecurityPolicy:
    """Read-only evaluation of the configured policy."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.security = settings.security

    # -- capabilities ------------------------------------------------------

    def enabled_capabilities(self) -> set[str]:
        return {key for key in CAPABILITIES if self.capability_enabled(key)}

    def capability_enabled(self, capability: str) -> bool:
        sec = self.security
        if capability in {"fs.read", "fs.write", "fs.delete", "fs.search"}:
            return True
        if capability == "shell.exec":
            return sec.allow_shell
        if capability in {"browser.control", "network"}:
            return sec.allow_browser if capability == "browser.control" else sec.allow_network
        if capability in {"process.read", "process.control", "app.launch"}:
            return True
        if capability in {"screen.capture", "screen.ocr", "ui.read", "ui.control"}:
            return True
        if capability in {"clipboard.read", "clipboard.write"}:
            return True
        if capability in {"system.info", "git.read"}:
            return True
        if capability == "git.write":
            return True
        if capability in {"registry.read", "registry.write"}:
            return sec.allow_registry
        if capability == "system.settings":
            return sec.allow_system_settings
        if capability == "package.install":
            return sec.allow_package_install
        if capability == "self.modify":
            return sec.allow_self_modification
        # Anything that touches credentials, money or unclassified privilege is
        # denied unless it was explicitly granted a setting.
        if capability in {"credentials", "purchase"}:
            return False
        return False

    def check_capabilities(self, required: Iterable[str], *, risk: Risk = Risk.LOW) -> PolicyDecision:
        for capability in required:
            if capability not in CAPABILITIES:
                return PolicyDecision(
                    False, f"unknown capability '{capability}' — refusing", capability, risk
                )
            if not self.capability_enabled(capability):
                return PolicyDecision(
                    False,
                    f"capability '{capability}' is disabled by policy "
                    f"({CAPABILITIES[capability]})",
                    capability,
                    risk,
                )
        return PolicyDecision(True, "", "", risk)

    # -- risk gating -------------------------------------------------------

    def approval_required(self, risk: Risk) -> bool:
        """CRITICAL always requires a human; others follow the threshold."""
        if risk == Risk.CRITICAL:
            return True
        if not self.security.require_approval:
            return risk >= Risk.HIGH
        return risk.rank >= self.security.approval_threshold.rank

    def can_auto_approve(self, risk: Risk) -> bool:
        if risk == Risk.CRITICAL:
            return False
        if not self.security.require_approval:
            return risk < Risk.HIGH
        return risk.rank < self.security.approval_threshold.rank

    # -- filesystem --------------------------------------------------------

    def sandbox_roots(self) -> list[Path]:
        configured = [
            Path(item).expanduser() for item in self.security.sandbox_roots if str(item).strip()
        ]
        if configured:
            roots = configured
        else:
            roots = [Path.home(), self.settings.data_dir, Path.cwd()]
        out: list[Path] = []
        for root in roots:
            try:
                out.append(root.resolve())
            except OSError:
                continue
        return out

    def denied_roots(self) -> list[Path]:
        out: list[Path] = []
        for item in self.security.denied_paths:
            try:
                out.append(Path(item).resolve())
            except OSError:
                continue
        return out

    def check_path(self, path: str | Path, *, write: bool = False, capability: str = "fs.read") -> PolicyDecision:
        try:
            candidate = Path(path).expanduser()
            resolved = candidate.resolve(strict=False)
        except (OSError, ValueError) as exc:
            return PolicyDecision(False, f"invalid path: {exc}", capability)

        for denied in self.denied_roots():
            if is_relative_to(resolved, denied):
                return PolicyDecision(
                    False, f"path is inside a protected location: {denied}", capability
                )

        # Writes are confined to the sandbox. Reads of explicit absolute paths
        # outside it are still refused — the agent does not get to wander the disk.
        roots = self.sandbox_roots()
        if not any(is_relative_to(resolved, root) for root in roots):
            return PolicyDecision(
                False,
                f"path is outside the permitted roots: {', '.join(str(r) for r in roots)}",
                capability,
            )
        return PolicyDecision(True, "", capability)

    # -- commands ----------------------------------------------------------

    def check_command(self, command: str, *, capability: str = "shell.exec") -> PolicyDecision:
        if not self.security.allow_shell:
            return PolicyDecision(False, "shell execution is disabled by policy", capability)
        haystack = normalize_space(command).casefold()
        # Strip zero-width and collapse internal whitespace so spacing games fail.
        haystack = haystack.replace("\u200b", "").replace("\u200c", "").replace("\u200d", "")
        compact = " ".join(haystack.split())
        for denied in self.security.denied_commands:
            needle = " ".join(denied.casefold().split())
            if needle and needle in compact:
                return PolicyDecision(
                    False, f"command matches a blocked pattern: '{denied}'", capability
                )
        return PolicyDecision(True, "", capability)

    # -- write limits ------------------------------------------------------

    def check_write_size(self, size: int) -> PolicyDecision:
        if size > self.security.max_write_bytes:
            return PolicyDecision(
                False,
                f"write of {size} bytes exceeds the {self.security.max_write_bytes} byte limit",
                "fs.write",
            )
        return PolicyDecision(True, "", "fs.write")

    def check_delete_batch(self, count: int) -> PolicyDecision:
        if count > self.security.max_delete_items:
            return PolicyDecision(
                False,
                f"deleting {count} items exceeds the {self.security.max_delete_items} item limit; "
                "split the operation or raise the limit deliberately",
                "fs.delete",
            )
        return PolicyDecision(True, "", "fs.delete")

    # -- rendering ---------------------------------------------------------

    def audit(self) -> dict[str, Any]:
        return {
            "capabilities": {
                key: {"enabled": self.capability_enabled(key), "description": description}
                for key, description in CAPABILITIES.items()
            },
            "approval_threshold": self.security.approval_threshold.value,
            "require_approval": self.security.require_approval,
            "autonomous_mode": self.security.autonomous_mode,
            "sandbox_roots": [str(root) for root in self.sandbox_roots()],
            "denied_paths": [str(root) for root in self.denied_roots()],
            "denied_commands": list(self.security.denied_commands),
            "limits": {
                "max_write_bytes": self.security.max_write_bytes,
                "max_delete_items": self.security.max_delete_items,
                "approval_timeout_s": self.security.approval_timeout_s,
            },
            "invariants": [
                "The agent can never modify this policy at runtime.",
                "CRITICAL actions always require a human decision.",
                "Approval prompts never render model-authored text as privileged UI.",
                "Paths outside the sandbox are refused, including reads.",
            ],
        }

    def describe_risks(self, risk: Risk) -> str:
        if self.can_auto_approve(risk):
            return "runs without asking"
        return "requires your approval"


def summarize_call(tool: str, args: dict[str, Any], *, max_len: int = 240) -> str:
    """A short, scrubbed description of a proposed action for the approval card."""
    from arc.security.redaction import redact_text

    interesting = ("path", "paths", "target", "source", "destination", "command", "url", "query", "name")
    fragments: list[str] = []
    for key in interesting:
        if key not in args:
            continue
        value = args[key]
        if isinstance(value, (list, tuple)):
            rendered = ", ".join(str(item) for item in value[:5])
            if len(value) > 5:
                rendered += f" (+{len(value) - 5} more)"
        else:
            rendered = str(value)
        fragments.append(f"{key}={rendered}")
    detail = " ".join(fragments)
    if not detail:
        detail = ", ".join(sorted(args.keys()))[: max_len // 2]
    text = f"{tool}: {detail}" if detail else tool
    return redact_text(text)[:max_len]


def preview_diff(
    tool: str,
    args: dict[str, Any],
    *,
    cwd: str | Path | None = None,
    max_lines: int = 160,
) -> str:
    """A unified diff of what a write-tool call would change.

    The approval card used to ask "overwrite C:\\\\...\\\\x.py?" with no view of the
    difference — a rubber stamp, not consent. This computes the real before/after for
    the tools that touch files, bounded so a huge rewrite cannot flood the card.
    """
    import difflib
    from pathlib import Path as _Path

    base = _Path(cwd).expanduser() if cwd else _Path.cwd()

    def _resolve(raw: Any) -> _Path | None:
        if not raw:
            return None
        candidate = _Path(str(raw)).expanduser()
        return candidate if candidate.is_absolute() else base / candidate

    def _read(path: _Path | None) -> str:
        if path is None:
            return ""
        try:
            return path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    def _render(path: _Path | None, before: str, after: str) -> str:
        if before == after:
            return ""
        name = (str(path) if path else "?")
        return "\n".join(
            difflib.unified_diff(
                before.splitlines(),
                after.splitlines(),
                fromfile=name,
                tofile=name,
                lineterm="",
                n=2,
            )
        )

    def _apply(before: str, edit: dict[str, Any]) -> str:
        if edit.get("content") is not None:
            return str(edit.get("content"))
        find = str(edit.get("find") or "")
        if not find:
            return before
        return before.replace(find, str(edit.get("replace") or ""), 1)

    pieces: list[str] = []
    if tool in {"fs_write", "write"}:
        path = _resolve(args.get("path"))
        before = _read(path)
        content = str(args.get("content") or "")
        after = before + content if args.get("mode") == "append" else content
        pieces.append(_render(path, before, after))
    elif tool in {"code_apply_patch", "code_apply_edits"}:
        edits = args.get("edits") if tool == "code_apply_edits" else [args]
        for edit in list(edits or [])[:12]:
            if not isinstance(edit, dict):
                continue
            path = _resolve(edit.get("path"))
            before = _read(path)
            pieces.append(_render(path, before, _apply(before, edit)))

    body = "\n".join(piece for piece in pieces if piece)
    if not body:
        return ""
    lines = body.splitlines()
    if len(lines) > max_lines:
        lines = lines[:max_lines] + [f"... ({len(lines) - max_lines} more lines)"]
    from arc.security.redaction import redact_text

    return redact_text("\n".join(lines))[:20_000]


__all__ = [
    "SecurityPolicy",
    "PolicyDecision",
    "CAPABILITIES",
    "summarize_call",
    "preview_diff",
]