"""Clean model output before it reaches a human or a prompt.

Some deployments (notably NVIDIA's Nemotron family) are trained with an in-band tool
protocol. When they are asked for plain prose they can still emit that protocol —
``<tool_call>…</tool_call>`` and sentinel tokens such as ``<|close|>`` or ``<|sep|>``
— as *text*. That must never reach the user, a report, or another prompt.

Two entry points:

* :func:`sanitize_text` for a complete response
* :class:`StreamSanitizer` for SSE deltas, which handles markers split across chunks
"""

from __future__ import annotations

import re

#: Sentinel tokens: ``<|anything|>`` and the ``</parameter>``-style closers that
#: accompany them.
_SENTINEL_RE = re.compile(r"<\|[^|>]*\|>")
_TAG_RE = re.compile(
    r"</?(?:tool_call|tool_calls|function_call|arguments|parameter|parameters|"
    r"name|sep|close|start|message)\b[^>]*>",
    re.IGNORECASE,
)
_TOOL_BLOCK_RE = re.compile(r"<tool_call>.*?</tool_call>", re.IGNORECASE | re.DOTALL)
_PROTO_WORD = (
    r"\b(?:argument|arguments|call|calls|message|messages|sep|close|start|tools|"
    r"assistant|user|function|functions|parameter|parameters)\b"
)
#: A run of sentinels and protocol words, e.g. ``<|close|>argument<|sep|>call``.
#: Removed only when the run actually contains a sentinel, so prose that happens to
#: contain the word "call" is left alone.
_PROTO_RUN_RE = re.compile(rf"(?:<\|[^|>]*\|>|{_PROTO_WORD})+", re.IGNORECASE)
_ODD_TAIL_RE = re.compile(r"(?:<\|[^|>]*\|>|</?(?:sep|close|start|message)>)+$", re.IGNORECASE)
#: Mangled tails of in-band tool tags that survive partial stripping, e.g.
#: ``_key>cmd`` or ``/arg_value>`` left over from ``<arg_key>``/``</arg_value>``.
_PROTO_FRAGMENT_RE = re.compile(r"/?[a-z_]{0,16}_(?:key|value)>", re.IGNORECASE)
_BLANKS_RE = re.compile(r"[ \t]+\n")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")


def sanitize_text(text: str) -> str:
    """Strip tool-protocol artefacts and tidy the whitespace."""
    if not text:
        return ""
    cleaned = _TOOL_BLOCK_RE.sub("", text)
    cleaned = _PROTO_RUN_RE.sub(lambda match: "" if "<|" in match.group(0) else match.group(0), cleaned)
    cleaned = _SENTINEL_RE.sub("", cleaned)
    cleaned = _TAG_RE.sub("", cleaned)
    cleaned = _PROTO_FRAGMENT_RE.sub("", cleaned)
    cleaned = _BLANKS_RE.sub("\n", cleaned)
    cleaned = _MULTI_NEWLINE_RE.sub("\n\n", cleaned)
    return cleaned.strip()


class StreamSanitizer:
    """Incremental filter for streamed text.

    Holds back a possible partial marker rather than emitting it and retracting it.
    That is why the buffer is small and explicit: at most one pending ``<`` run.
    """

    __slots__ = ("_buffer", "_in_tool", "_pending")

    def __init__(self) -> None:
        self._buffer = ""
        self._pending = ""
        self._in_tool = False

    def feed(self, delta: str) -> str:
        if not delta:
            return ""
        data = self._pending + delta
        self._pending = ""
        out: list[str] = []
        index = 0
        length = len(data)
        while index < length:
            char = data[index]
            if char == "<":
                remainder = data[index:]
                lowered = remainder.lower()
                if self._in_tool:
                    end = lowered.find("</tool_call>")
                    if end == -1:
                        self._pending = remainder[-64:] if len(remainder) > 64 else remainder
                        # Keep only a small tail so a split closer can still match.
                        return "".join(out)
                    index += end + len("</tool_call>")
                    self._in_tool = False
                    continue
                if lowered.startswith("<tool_call>"):
                    self._in_tool = True
                    index += len("<tool_call>")
                    continue
                if lowered.startswith("<|"):
                    end = lowered.find("|>")
                    if end == -1:
                        # Sentinel may be split across chunks; hold it.
                        self._pending = remainder
                        return "".join(out)
                    index += end + 2
                    continue
                # A tag we strip wholesale, or ordinary text beginning with '<'.
                tag_match = _TAG_RE.match(data, index)
                if tag_match:
                    index = tag_match.end()
                    continue
                if length - index < 12 and re.fullmatch(r"</?[a-zA-Z_]*", remainder):
                    self._pending = remainder
                    return "".join(out)
                out.append(char)
                index += 1
                continue
            out.append(char)
            index += 1
        return _PROTO_FRAGMENT_RE.sub("", "".join(out))

    def flush(self) -> str:
        pending, self._pending = self._pending, ""
        if not pending:
            return ""
        # A dangling '<' that never became a marker is ordinary text.
        return sanitize_text(pending)


def looks_contaminated(text: str) -> bool:
    return bool(_SENTINEL_RE.search(text) or _TOOL_BLOCK_RE.search(text))


__all__ = ["sanitize_text", "StreamSanitizer", "looks_contaminated"]