"""Memory tools: deliberate remembering and recalling.

The kernel recalls automatically before planning. These tools let the agent make a
*decision* to store something durable or to look something up — which matters for
facts that will matter tomorrow, not just in this turn.
"""

from __future__ import annotations

from typing import Any

from arc.tools.base import (
    Tool,
    ToolContext,
    ToolResult,
    array_prop,
    int_prop,
    object_schema,
    string_prop,
)
from arc.types import Reversibility, Risk

_KINDS = ["fact", "preference", "decision", "lesson", "project", "note"]


class MemoryRememberTool(Tool):
    name = "memory_remember"
    summary = "Store something in long-term memory"
    description = (
        "Persist a durable fact, user preference, decision or lesson. Repeating an existing "
        "fact reinforces it instead of duplicating it. Use for things worth knowing later."
    )
    parameters = object_schema(
        {
            "content": string_prop("The fact, stated plainly and fully."),
            "kind": string_prop("What kind of memory this is.", enum=_KINDS, default="fact"),
            "title": string_prop("Short label for the memory browser."),
            "tags": array_prop("Tags for filtering."),
            "salience": int_prop("Importance from 1 (trivia) to 10 (critical).", minimum=1, maximum=10, default=5),
            "scope": string_prop("'global' or 'project:<id>'.", default="global"),
        },
        required=["content"],
    )
    risk = Risk.LOW
    requires = ["fs.write"]
    tags = ["memory"]
    timeout_s = 30

    async def run(
        self,
        ctx: ToolContext,
        content: str,
        kind: str = "fact",
        title: str = "",
        tags: list[str] | None = None,
        salience: int = 5,
        scope: str = "global",
        **_: Any,
    ) -> ToolResult:
        if ctx.memory is None:
            return ToolResult.failure("no memory service is available in this context")
        if not content.strip():
            return ToolResult.failure("content is empty")
        try:
            note, created = await ctx.memory.remember(
                content.strip(),
                kind=kind if kind in _KINDS else "fact",
                scope=scope or "global",
                title=title,
                tags=tags or [],
                salience=max(0.05, min(1.0, salience / 10.0)),
                source="agent",
                mission_id=ctx.mission_id,
            )
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure(f"could not store the memory: {exc}")
        verb = "stored new memory" if created else "reinforced existing memory"
        return ToolResult.success(
            f"{verb} ({note.kind}, salience {note.salience:.2f})",
            data={"note_id": note.id, "created": created, "kind": note.kind},
        )


class MemoryRecallTool(Tool):
    name = "memory_recall"
    summary = "Search long-term memory"
    description = "Search stored memories semantically and by keyword. Returns the most relevant notes."
    parameters = object_schema(
        {
            "query": string_prop("What to look for."),
            "k": int_prop("Number of results.", minimum=1, maximum=25, default=6),
            "scope": string_prop("Restrict to 'global' or 'project:<id>'."),
        },
        required=["query"],
    )
    risk = Risk.LOW
    requires = ["fs.read"]
    tags = ["memory"]
    timeout_s = 30

    async def run(self, ctx: ToolContext, query: str, k: int = 6, scope: str = "", **_: Any) -> ToolResult:
        if ctx.memory is None:
            return ToolResult.failure("no memory service is available in this context")
        try:
            hits = await ctx.memory.recall(query, k=k, scopes=[scope] if scope else None)
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure(f"recall failed: {exc}")
        if not hits:
            return ToolResult.success("nothing relevant in memory", data={"hits": []})
        lines = [f"{len(hits)} memory hit(s):"]
        for hit in hits:
            note = hit.note
            lines.append(f"- [{note.kind}] {note.content}  (score {hit.score:.3f})")
        return ToolResult.success("\n".join(lines), data={"hits": [hit.to_dict() for hit in hits]})


class MemoryForgetTool(Tool):
    name = "memory_forget"
    summary = "Delete memories"
    description = (
        "Permanently remove memories by id. High risk: this erases long-term knowledge. "
        "Use only when the user asks to forget something."
    )
    parameters = object_schema(
        {"note_ids": array_prop("Ids of the memories to delete.", max_items=50)},
        required=["note_ids"],
    )
    risk = Risk.HIGH
    reversibility = Reversibility.IRREVERSIBLE
    requires = ["fs.delete"]
    tags = ["memory", "destructive"]
    timeout_s = 30

    async def run(self, ctx: ToolContext, note_ids: list[str], **_: Any) -> ToolResult:
        if ctx.memory is None:
            return ToolResult.failure("no memory service is available in this context")
        if not note_ids:
            return ToolResult.failure("no note ids given")
        try:
            removed = await ctx.memory.forget(note_ids)
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure(f"forget failed: {exc}")
        return ToolResult.success(f"deleted {removed} memory item(s)", data={"deleted": removed})


def build_memory_tools() -> list[Tool]:
    return [MemoryRememberTool(), MemoryRecallTool(), MemoryForgetTool()]


__all__ = ["MemoryRememberTool", "MemoryRecallTool", "MemoryForgetTool", "build_memory_tools"]