"""Request/response vocabulary for model interaction.

Deliberately vendor-neutral: an OpenAI-compatible endpoint, a native adapter and a
test stub all speak these types. Anything vendor-specific lives inside a provider.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Literal

Role = Literal["system", "user", "assistant", "tool"]


@dataclass(slots=True)
class ToolSpec:
    """A tool advertised to the model."""

    name: str
    description: str
    parameters: dict[str, Any] = field(default_factory=dict)

    def to_openai(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters
                or {"type": "object", "properties": {}, "additionalProperties": False},
            },
        }


@dataclass(slots=True)
class ToolCallRequest:
    """A tool invocation the model asked for."""

    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    raw_arguments: str = ""

    def to_openai(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": "function",
            "function": {
                "name": self.name,
                "arguments": self.raw_arguments or json.dumps(self.arguments, ensure_ascii=False),
            },
        }

    @classmethod
    def from_openai(cls, payload: dict[str, Any]) -> ToolCallRequest:
        function = payload.get("function") or {}
        raw = function.get("arguments") or ""
        return cls(
            id=payload.get("id") or "",
            name=function.get("name") or "",
            arguments=parse_arguments(raw),
            raw_arguments=raw if isinstance(raw, str) else json.dumps(raw),
        )


def parse_arguments(raw: Any) -> dict[str, Any]:
    """Best-effort argument parsing.

    Models emit malformed JSON often enough that refusing to run a tool over a
    trailing comma is the wrong call — we repair the common cases and record that
    we did.
    """
    if isinstance(raw, dict):
        return raw
    if raw is None:
        return {}
    text = str(raw).strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {"value": parsed}
    except json.JSONDecodeError:
        pass
    repaired = _repair_json(text)
    if repaired is not None:
        return repaired
    return {"__raw__": text, "__parse_error__": True}


def _repair_json(text: str) -> dict[str, Any] | None:
    candidate = text.strip()
    # Strip markdown fences.
    if candidate.startswith("```"):
        candidate = candidate.strip("`")
        if candidate.lower().startswith("json"):
            candidate = candidate[4:]
    candidate = candidate.strip()
    # Balance braces/brackets.
    opens = candidate.count("{") - candidate.count("}")
    if opens > 0:
        candidate += "}" * opens
    # Remove trailing commas before closers.
    import re

    candidate = re.sub(r",\s*([}\]])", r"\1", candidate)
    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


@dataclass(slots=True)
class ChatMessage:
    role: Role
    content: str = ""
    name: str | None = None
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    tool_call_id: str | None = None
    images: list[str] = field(default_factory=list)
    reasoning: str = ""

    def to_openai(self) -> dict[str, Any]:
        message: dict[str, Any] = {"role": self.role}
        if self.images and self.role == "user":
            parts: list[dict[str, Any]] = []
            if self.content:
                parts.append({"type": "text", "text": self.content})
            for image in self.images:
                parts.append({"type": "image_url", "image_url": {"url": image}})
            message["content"] = parts
        else:
            message["content"] = self.content
        if self.name:
            message["name"] = self.name
        if self.tool_calls:
            message["tool_calls"] = [call.to_openai() for call in self.tool_calls]
        if self.tool_call_id:
            message["tool_call_id"] = self.tool_call_id
        return message

    @classmethod
    def system(cls, content: str) -> ChatMessage:
        return cls(role="system", content=content)

    @classmethod
    def user(cls, content: str, images: list[str] | None = None) -> ChatMessage:
        return cls(role="user", content=content, images=images or [])

    @classmethod
    def assistant(cls, content: str = "", tool_calls: list[ToolCallRequest] | None = None) -> ChatMessage:
        return cls(role="assistant", content=content, tool_calls=tool_calls or [])

    @classmethod
    def tool(cls, tool_call_id: str, content: str, name: str | None = None) -> ChatMessage:
        return cls(role="tool", content=content, tool_call_id=tool_call_id, name=name)


@dataclass(slots=True)
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0

    def merge(self, other: Usage) -> Usage:
        return Usage(
            prompt_tokens=self.prompt_tokens + other.prompt_tokens,
            completion_tokens=self.completion_tokens + other.completion_tokens,
            total_tokens=self.total_tokens + other.total_tokens,
        )


@dataclass(slots=True)
class ChatRequest:
    messages: list[ChatMessage]
    model: str
    temperature: float | None = 0.2
    max_tokens: int | None = None
    top_p: float | None = None
    tools: list[ToolSpec] | None = None
    tool_choice: str | dict[str, Any] | None = None
    response_format: dict[str, Any] | None = None
    stop: list[str] | None = None
    stream: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [message.to_openai() for message in self.messages],
        }
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        if self.max_tokens is not None:
            payload["max_tokens"] = self.max_tokens
        if self.top_p is not None:
            payload["top_p"] = self.top_p
        if self.tools:
            payload["tools"] = [tool.to_openai() for tool in self.tools]
            payload["tool_choice"] = self.tool_choice or "auto"
        if self.response_format:
            payload["response_format"] = self.response_format
        if self.stop:
            payload["stop"] = self.stop
        if self.stream:
            payload["stream"] = True
            payload["stream_options"] = {"include_usage": True}
        payload.update(self.extra)
        return payload

    def estimated_prompt_chars(self) -> int:
        total = 0
        for message in self.messages:
            total += len(message.content) + len(message.reasoning)
            for call in message.tool_calls:
                total += len(call.raw_arguments) + len(call.name)
        for tool in self.tools or []:
            total += len(json.dumps(tool.parameters, ensure_ascii=False)) + len(tool.description)
        return total


@dataclass(slots=True)
class ChatResult:
    text: str = ""
    reasoning: str = ""
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    model: str = ""
    provider: str = ""
    finish_reason: str = ""
    latency_ms: float = 0.0
    attempts: int = 1
    raw: dict[str, Any] = field(default_factory=dict)
    fallbacks: list[str] = field(default_factory=list)

    @property
    def has_tool_calls(self) -> bool:
        return bool(self.tool_calls)

    @property
    def truncated(self) -> bool:
        return self.finish_reason in {"length", "max_tokens"}

    def to_message(self) -> ChatMessage:
        return ChatMessage(role="assistant", content=self.text, tool_calls=list(self.tool_calls))


@dataclass(slots=True)
class StreamChunk:
    """One increment of a streaming response."""

    text: str = ""
    reasoning: str = ""
    tool_call_delta: ToolCallRequest | None = None
    usage: Usage | None = None
    finish_reason: str = ""
    done: bool = False
    model: str = ""
    provider: str = ""


@dataclass(slots=True)
class ModelRef:
    provider_id: str
    model_id: str

    def __str__(self) -> str:
        return f"{self.provider_id}/{self.model_id}"

    @classmethod
    def parse(cls, ref: str) -> ModelRef | None:
        if "/" not in ref:
            return None
        provider_id, model_id = ref.split("/", 1)
        return cls(provider_id=provider_id, model_id=model_id)


@dataclass(slots=True)
class ProviderHealth:
    provider_id: str
    ok: bool
    latency_ms: float = 0.0
    models: list[str] = field(default_factory=list)
    error: str | None = None
    checked_at: float = 0.0


def estimate_tokens(text: str) -> int:
    """Cheap, honest token estimate.

    Latin prose averages ~4 characters per token; Persian/Arabic script tokenises
    far less efficiently because the byte-per-character ratio is higher. We take the
    worse of a character-based and a word-based estimate and round up, so budget
    guards err toward stopping early rather than blowing through a context window.
    """
    if not text:
        return 0
    characters = len(text)
    words = len(text.split())
    by_chars = characters / 3.2
    by_words = words * 1.9
    return int(max(by_chars, by_words, 1)) + 1


def estimate_messages_tokens(messages: list[ChatMessage]) -> int:
    total = 0
    for message in messages:
        total += estimate_tokens(message.content) + 4
        for call in message.tool_calls:
            total += estimate_tokens(call.raw_arguments) + estimate_tokens(call.name) + 8
    return total


__all__ = [
    "Role",
    "ToolSpec",
    "ToolCallRequest",
    "ChatMessage",
    "ChatRequest",
    "ChatResult",
    "StreamChunk",
    "Usage",
    "ModelRef",
    "ProviderHealth",
    "parse_arguments",
    "estimate_tokens",
    "estimate_messages_tokens",
]
