"""A scripted provider for kernel tests.

This is not a mock of the kernel — the kernel, planner, executor, verifier, tool
registry, policy, SQLite memory and learning loop all run for real. Only the
*remote model* is replaced, because no endpoint is guaranteed in a test run.

The stub answers according to which phase's system prompt it receives, which is
exactly the interface a real provider sees.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from typing import Any

from arc.llm.providers.base import Provider
from arc.llm.types import (
    ChatRequest,
    ChatResult,
    ProviderHealth,
    StreamChunk,
    ToolCallRequest,
    Usage,
)


class ScriptedProvider(Provider):
    """Deterministic, prompt-aware responses."""

    id = "stub"

    def __init__(self, config: Any = None) -> None:  # noqa: D401 - simple stub
        self.config = config
        self.id = getattr(config, "id", "stub")
        self.calls: list[dict[str, Any]] = []
        self.plan_payload: dict[str, Any] | None = None
        self.verdict_payload: dict[str, Any] | None = None
        self.plan_sequence: list[dict[str, Any]] = []
        self.decide_sequence: list[dict[str, Any]] = []
        self._plan_state: dict[str, Any] | None = None
        self._decide_index = 0

    # -- core ---------------------------------------------------------

    async def chat(self, request: ChatRequest) -> ChatResult:
        system = _system_text(request)
        user = _last_user_text(request)
        self.calls.append({"system": system, "user": user[:6000]})

        if "classify it" in system:
            text = json.dumps(self._understand(user))
        elif "planning a mission" in system:
            plan = self._plan(user)
            self._plan_state = plan
            self._decide_index = 0
            text = json.dumps(plan)
        elif "acting half of an autonomous agent" in system:
            text = json.dumps(self._decision())
        elif "verifying whether a mission succeeded" in system:
            text = json.dumps(self._verdict())
        elif "Decide whether a single step" in system:
            text = json.dumps({"ok": False, "reason": "scripted failure", "fix": "retry with valid arguments"})
        elif "The mission is over" in system:
            text = "MISSION REPORT: the requested work finished. See the step log for what ran."
        elif "performing one reasoning step" in system:
            text = "Analysis: the previous results are sufficient."
        else:
            text = "Hello — this is a scripted conversational answer."

        return ChatResult(
            text=text,
            usage=Usage(prompt_tokens=120, completion_tokens=40, total_tokens=160),
            model=request.model,
            provider=self.id,
            finish_reason="stop",
        )

    async def stream(self, request: ChatRequest) -> AsyncIterator[StreamChunk]:
        result = await self.chat(request)
        for token in _chunks(result.text):
            yield StreamChunk(text=token, model=request.model, provider=self.id)
        yield StreamChunk(done=True, finish_reason="stop", model=request.model, provider=self.id)

    async def list_models(self) -> list[str]:
        return ["stub-model"]

    async def health(self) -> ProviderHealth:
        return ProviderHealth(provider_id=self.id, ok=True, models=["stub-model"])

    # -- scripted payloads --------------------------------------------

    def _understand(self, user: str) -> dict[str, Any]:
        lowered = user.lower()
        action = any(
            verb in lowered
            for verb in ("create", "write", "list", "delete", "read", "make", "build", "move", "run")
        )
        if action:
            return {
                "kind": "mission",
                "goal": user,
                "constraints": [],
                "entities": [],
                "complexity": "simple",
                "needs_tools": True,
                "ambiguity": "",
                "reply": "",
            }
        return {
            "kind": "chat",
            "goal": user,
            "constraints": [],
            "entities": [],
            "complexity": "simple",
            "needs_tools": False,
            "ambiguity": "",
            "reply": "Scripted conversational reply.",
        }

    def _plan(self, user: str) -> dict[str, Any]:
        if self.plan_sequence:
            return self.plan_sequence.pop(0)
        if self.plan_payload is not None:
            return self.plan_payload
        # Default plan: check the environment, then write a file.
        match = re.search(r"write\s+['\"]?([\w./\\-]+)['\"]?", user, re.IGNORECASE)
        target = match.group(1) if match else "arc-test-output.txt"
        return {
            "rationale": "inspect the environment, then perform the write",
            "success_criteria": "the file exists with the requested content",
            "tasks": [
                {
                    "title": "Inspect the machine",
                    "description": "confirm the OS and working directory",
                    "tool": "system_info",
                    "args": {"section": "os"},
                    "depends_on": [],
                    "acceptance": "os data returned",
                },
                {
                    "title": "Write the file",
                    "description": f"create {target}",
                    "tool": "fs_write",
                    "args": {"path": target, "content": "hello from arc"},
                    "depends_on": [0],
                    "acceptance": "the file exists",
                },
            ],
        }

    def _decision(self) -> dict[str, Any]:
        """One step of the adaptive loop: walk the plan's tasks, then finish."""
        if self.decide_sequence:
            return self.decide_sequence.pop(0)
        tasks = list((self._plan_state or {}).get("tasks") or [])
        if self._decide_index < len(tasks):
            task = tasks[self._decide_index]
            self._decide_index += 1
            return {
                "action": "act",
                "tool": task.get("tool"),
                "args": dict(task.get("args") or {}),
                "why": task.get("description") or task.get("title") or "",
            }
        return {
            "action": "finish",
            "answer": "MISSION REPORT: the requested work finished. See the step log for what ran.",
        }

    def _verdict(self) -> dict[str, Any]:
        if self.verdict_payload is not None:
            return self.verdict_payload
        return {
            "verdict": "satisfied",
            "reason": "the write step reported success and the file exists",
            "evidence": ["fs_write returned created"],
        }

    async def aclose(self) -> None:
        return None


def _system_text(request: ChatRequest) -> str:
    return "\n".join(message.content for message in request.messages if message.role == "system")


def _last_user_text(request: ChatRequest) -> str:
    for message in reversed(request.messages):
        if message.role == "user":
            return message.content
    return ""


def _chunks(text: str, size: int = 12) -> list[str]:
    return [text[index : index + size] for index in range(0, len(text), size)] or [""]


def tool_call(name: str, arguments: dict[str, Any], call_id: str = "call_1") -> ToolCallRequest:
    return ToolCallRequest(id=call_id, name=name, arguments=arguments)