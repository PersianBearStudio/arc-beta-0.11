"""Live NVIDIA NIM probe.

Reads the key from local secret storage (never prints it), then exercises the real
endpoint: model listing, a plain chat, streaming, images and tool calling.

Run:  .\\venv\\Scripts\\python.exe scripts\\probe_nvidia.py [--model ...] [--image path]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from arc.config import get_settings
from arc.llm.providers.nvidia import NvidiaProvider
from arc.llm.types import ChatMessage, ChatRequest, ToolSpec


def redact(text: str) -> str:
    from arc.security.redaction import redact_text

    return redact_text(text)


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default=None)
    parser.add_argument("--provider", default="nvidia")
    parser.add_argument("--image", default=None)
    parser.add_argument("--skip-tools", action="store_true")
    args = parser.parse_args()

    settings = get_settings()
    config = settings.provider(args.provider)
    if config is None:
        ids = [p.id for p in settings.providers]
        print(f"provider {args.provider!r} not configured; providers={ids}")
        return 2

    model_id = args.model or (config.models[0].id if config.models else "")
    key = config.resolve_api_key()
    print(f"provider     : {config.id} ({config.kind})")
    print(f"base_url     : {config.base_url}")
    print(f"model        : {model_id}")
    print(f"key resolved : {bool(key)} (length {len(key)})")
    print(f"key source   : {_source(config)}")
    print()

    transport = NvidiaProvider(config)
    try:
        # --- TEST 1: reachability -------------------------------------
        print("[1] model listing …")
        started = time.perf_counter()
        try:
            models = await transport.list_models()
            elapsed = (time.perf_counter() - started) * 1000
            print(f"    ok — {len(models)} models in {elapsed:.0f}ms")
            interesting = [m for m in models if "nemotron" in m.lower()]
            print(f"    nemotron models: {interesting[:12] or 'none'}")
            if model_id and model_id not in models:
                print(f"    ! requested model {model_id!r} is NOT in the listing")
        except Exception as exc:  # noqa: BLE001
            print(f"    FAILED: {redact(str(exc))[:300]}")
            return 1

        # --- TEST 2: plain chat in Persian ----------------------------
        print("\n[2] Persian chat …")
        started = time.perf_counter()
        result = await transport.chat(
            ChatRequest(
                messages=[
                    ChatMessage.system("You are a concise assistant. Answer in the user's language."),
                    ChatMessage.user("سلام! در یک جمله بگو امروز چه کاری می‌توانی برای من انجام دهی؟"),
                ],
                model=model_id,
                temperature=1.0,
                top_p=0.95,
                max_tokens=512,
            )
        )
        print(f"    ok in {(time.perf_counter() - started) * 1000:.0f}ms")
        print(f"    finish_reason: {result.finish_reason}")
        print(f"    usage: in={result.usage.prompt_tokens} out={result.usage.completion_tokens}")
        if result.reasoning:
            print(f"    reasoning channel: {len(result.reasoning)} chars (suppressed from output)")
        print(f"    text: {redact(result.text)[:400]}")
        if not result.text.strip():
            print("    ! empty text — this deployment may return reasoning only")

        # --- TEST 3: streaming ---------------------------------------
        print("\n[3] streaming …")
        chunks = 0
        first_at = None
        collected: list[str] = []
        started = time.perf_counter()
        async for chunk in transport.stream(
            ChatRequest(
                messages=[ChatMessage.user("از یک تا پنج بشمار، فقط عددها.")],
                model=model_id,
                temperature=1.0,
                max_tokens=256,
            )
        ):
            if chunk.text:
                chunks += 1
                if first_at is None:
                    first_at = (time.perf_counter() - started) * 1000
                collected.append(chunk.text)
            if chunk.done:
                print(f"    done — {chunks} text chunks, first at {first_at or 0:.0f}ms, "
                      f"finish={chunk.finish_reason}, usage={chunk.usage}")
        print(f"    streamed text: {redact(''.join(collected))[:200]}")

        # --- TEST 5 (dry): tool calling ------------------------------
        if not args.skip_tools:
            print("\n[4] tool calling …")
            tool = ToolSpec(
                name="get_system_info",
                description="Return basic information about the local machine.",
                parameters={
                    "type": "object",
                    "properties": {"section": {"type": "string", "enum": ["os", "cpu", "all"]}},
                    "required": ["section"],
                },
            )
            result = await transport.chat(
                ChatRequest(
                    messages=[
                        ChatMessage.user("Check the operating system section of this machine. Use the tool.")
                    ],
                    model=model_id,
                    temperature=1.0,
                    max_tokens=512,
                    tools=[tool],
                    tool_choice="auto",
                )
            )
            if result.tool_calls:
                for call in result.tool_calls:
                    print(f"    tool_call: {call.name} {json.dumps(call.arguments, ensure_ascii=False)}")
            else:
                print(f"    no tool call; text={redact(result.text)[:200]}")

        # --- TEST 4 (optional): vision -------------------------------
        if args.image:
            print("\n[5] vision …")
            from arc.vision.capture import data_url

            url = data_url(Path(args.image), max_dim=1200)
            result = await transport.chat(
                ChatRequest(
                    messages=[
                        ChatMessage(
                            role="user",
                            content="Describe this screenshot in one sentence and list any visible button labels.",
                            images=[url],
                        )
                    ],
                    model=model_id,
                    temperature=0.2,
                    max_tokens=400,
                )
            )
            print(f"    ok — {redact(result.text)[:400]}")
    finally:
        await transport.aclose()
    return 0


def _source(config) -> str:
    import os

    from arc.secrets import get_secret_store

    if config.api_key_env and os.environ.get(config.api_key_env):
        return "environment"
    return get_secret_store().source_of(config.api_key_env or "nvidia")


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))