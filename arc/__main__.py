"""A.R.C command line entry point.

``python -m arc <command>``. Commands are real: they open the real kernel, the real
database and the real tools. Nothing is simulated.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

BANNER = r"""
    _    ____   ____
   / \  |  _ \ / ___|   Autonomous Reasoning Core
  / _ \ | |_) | |       local-first agent for Windows 11
 / ___ \|  _ <| |___
/_/   \_\_| \_\\____|
"""


def _configure_stdio() -> None:
    """Windows consoles default to cp1252; Persian and box-drawing must survive."""
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is None:
            continue
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass


def _print(text: str = "") -> None:
    try:
        print(text)
    except UnicodeEncodeError:
        print(text.encode("ascii", "replace").decode("ascii"))


async def _build_kernel(*, interactive_approvals: bool = True) -> Any:
    from arc.core.kernel import Kernel
    from arc.events import get_event_bus
    from arc.security.approvals import ApprovalBroker
    from arc.security.policy import SecurityPolicy

    kernel = Kernel(bus=get_event_bus())
    if interactive_approvals:
        kernel.approvals = ApprovalBroker(
            kernel.settings,
            store=kernel.memory.store,
            bus=kernel.bus,
            policy=kernel.policy if hasattr(kernel, "policy") else SecurityPolicy(kernel.settings),
            prompter=_cli_prompter,
        )
        kernel.registry.approvals = kernel.approvals
    return kernel


async def _cli_prompter(request: Any) -> tuple[bool, str]:
    """Ask the human, in the terminal, before a risky action."""
    _print("")
    _print(f"  ┌─ approval required ─ {request.risk.value.upper()}")
    _print(f"  │ {request.summary}")
    if request.context:
        _print(f"  │ {request.context}")
    _print("  └─ this action will run on your machine")
    try:
        answer = await asyncio.to_thread(input, "  allow? [y/N] ")
    except (EOFError, KeyboardInterrupt):
        _print("  (no answer — denied)")
        return False, "no interactive answer"
    return answer.strip().lower() in {"y", "yes"}, "answered in the terminal"


# ---------------------------------------------------------------------------
# doctor
# ---------------------------------------------------------------------------


async def _cmd_doctor(args: argparse.Namespace) -> int:
    from arc.doctor import run_doctor

    kernel = await _build_kernel(interactive_approvals=False)
    try:
        report = await run_doctor(kernel, probe_network=not args.offline)
        _print(report.render())
        if args.json:
            _print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2, default=str))
        return 0 if report.can_run_missions else 2
    finally:
        await kernel.shutdown()


# ---------------------------------------------------------------------------
# chat
# ---------------------------------------------------------------------------


async def _cmd_chat(args: argparse.Namespace) -> int:
    from arc.types import EventKind

    kernel = await _build_kernel()
    await kernel.start()
    session_id = args.session

    async def run_once(text: str) -> bool:
        nonlocal session_id
        subscription = kernel.bus.subscribe(kinds={EventKind.TOKEN, EventKind.TOOL_STARTED, EventKind.PHASE_CHANGED, EventKind.APPROVAL_REQUESTED})
        printer = asyncio.create_task(_print_events(subscription))
        try:
            outcome = await kernel.handle(text, session_id=session_id, stream=True, cwd=args.cwd)
        finally:
            await asyncio.sleep(0.05)
            kernel.bus.unsubscribe(subscription)
            printer.cancel()
            with __import__("contextlib").suppress(asyncio.CancelledError, Exception):
                await printer
        session_id = outcome.session_id
        _print("")
        _print("─" * 72)
        _print(outcome.text or "(no reply)")
        if outcome.mission is not None:
            verdict = outcome.verdict.kind.value if outcome.verdict else "unverified"
            _print(
                f"\nmission {outcome.mission.id} · status {outcome.mission.status} · "
                f"verdict {verdict} · {outcome.duration_s:.1f}s"
            )
        if outcome.error:
            _print(f"error: {outcome.error}")
        return outcome.ok

    try:
        if args.text:
            ok = await run_once(" ".join(args.text))
            return 0 if ok else 1

        from arc import banner as _theme

        _theme.print_banner()
        _print("Interactive session. Type /exit to leave, /help for commands.")
        while True:
            try:
                line = await asyncio.to_thread(input, "\nyou › ")
            except (EOFError, KeyboardInterrupt):
                _print("")
                break
            text = line.strip()
            if not text:
                continue
            if text in {"/exit", "/quit", ":q"}:
                break
            if text == "/help":
                _print("  /exit  leave   /tools  list tools   /doctor  capability report")
                continue
            if text == "/tools":
                for item in kernel.registry.inventory():
                    mark = "✓" if item["available"] else "·"
                    _print(f"  {mark} {item['name']:<22} {item['risk']:<7} {item['summary']}")
                continue
            if text == "/doctor":
                from arc.doctor import run_doctor

                _print((await run_doctor(kernel, probe_network=False)).render())
                continue
            await run_once(text)
        return 0
    finally:
        await kernel.shutdown()


async def _print_events(subscription: Any) -> None:
    from arc.types import EventKind

    printed_tokens = False
    try:
        async for event in subscription:
            if event.kind == EventKind.TOKEN:
                if not printed_tokens:
                    _print("")
                    printed_tokens = True
                sys.stdout.write(event.data.get("text", ""))
                sys.stdout.flush()
            elif event.kind == EventKind.TOOL_STARTED:
                _print(f"\n  ⚙ {event.data.get('tool')} {json.dumps(event.data.get('args'), ensure_ascii=False)[:120]}")
            elif event.kind == EventKind.PHASE_CHANGED and not event.data.get("done"):
                _print(f"  · {event.data.get('phase')}")
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------------------
# serve
# ---------------------------------------------------------------------------


async def _cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from arc.config import get_settings
    from arc.logging_setup import setup_logging
    from arc.server.app import create_app

    settings = get_settings()
    if args.host:
        settings.host = args.host
    if args.port:
        settings.port = args.port
    setup_logging(settings.log_level, log_dir=settings.logs_dir)
    app = create_app(settings)
    config = uvicorn.Config(
        app,
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level.lower(),
        access_log=False,
        loop="asyncio",
    )
    server = uvicorn.Server(config)
    from arc import __version__ as _version
    from arc import banner as _theme

    _theme.print_banner(version=_version)
    _theme.panel(
        "A.R.C is live",
        [
            ("web UI", f"http://{settings.host}:{settings.port}/ui/"),
            ("API docs", f"http://{settings.host}:{settings.port}/docs"),
            ("binding", f"{settings.host}:{settings.port}"),
            ("stop", "Ctrl+C"),
        ],
    )
    await server.serve()
    return 0


# ---------------------------------------------------------------------------
# memory
# ---------------------------------------------------------------------------


async def _cmd_memory(args: argparse.Namespace) -> int:
    from arc.memory import open_memory

    memory = open_memory()
    store = memory.store
    try:
        if args.action in {"list", "ls"}:
            for note in store.list_notes(limit=args.limit, order="salience"):
                pin = "📌 " if note.pinned else ""
                _print(f"{note.id}  [{note.kind}] {note.salience:.2f}  {pin}{note.content[:120]}")
        elif args.action == "search":
            hits = await memory.recall(" ".join(args.query), k=args.limit)
            if not hits:
                _print("no matches")
            for hit in hits:
                _print(f"{hit.note.id}  score={hit.score:.3f}  {hit.note.content[:120]}")
        elif args.action == "add":
            note, created = await memory.remember(
                " ".join(args.query), kind=args.kind, title=args.title, pinned=args.pin
            )
            _print(("created" if created else "reinforced") + f" {note.id}")
        elif args.action == "forget":
            removed = await memory.forget(args.query)
            _print(f"deleted {removed} note(s)")
        elif args.action == "stats":
            _print(json.dumps(await memory.memory_stats(), ensure_ascii=False, indent=2, default=str))
        elif args.action == "decay":
            _print(json.dumps(await memory.apply_decay(), indent=2))
        elif args.action == "reindex":
            _print(json.dumps(await memory.embed_pending(), indent=2))
        return 0
    finally:
        await memory.close()


# ---------------------------------------------------------------------------
# models / tools / missions
# ---------------------------------------------------------------------------


async def _cmd_models(args: argparse.Namespace) -> int:
    from arc.llm.manager import ModelManager

    manager = ModelManager()
    try:
        if args.action in {"list", "ls"}:
            routing = manager.describe_routing()
            for provider in routing["providers"]:
                state = "enabled" if provider["enabled"] else "disabled"
                _print(f"{provider['id']}  ({state})  {provider['base_url']}")
                for model in provider["models"]:
                    _print(f"    · {model}")
            _print("\nrouting:")
            for role, candidates in routing["roles"].items():
                refs = ", ".join(item["ref"] for item in candidates) or "(none)"
                _print(f"  {role:<11} → {refs}")
        elif args.action == "health":
            report = await manager.health(refresh=True)
            _print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
        elif args.action == "routing":
            _print(json.dumps(manager.describe_routing(), ensure_ascii=False, indent=2))
        return 0
    finally:
        await manager.aclose()


async def _cmd_tools(args: argparse.Namespace) -> int:
    from arc.config import get_settings
    from arc.events import get_event_bus
    from arc.security.policy import SecurityPolicy
    from arc.tools import ToolContext, default_registry

    settings = get_settings()
    policy = SecurityPolicy(settings)
    bus = get_event_bus()
    registry = default_registry(settings=settings, policy=policy, bus=bus)
    if args.action in {"list", "ls"}:
        for item in registry.inventory():
            mark = "✓" if item["available"] else "·"
            _print(f"{mark} {item['name']:<22} {item['risk']:<7} {item['summary']}")
        return 0
    if args.action == "run":
        if not args.name:
            _print("usage: arc tools run <name> --args '{\"path\": \".\"}'")
            return 2
        ctx = ToolContext(
            settings=settings,
            policy=policy,
            bus=bus,
            approvals=None,
            cwd=Path.cwd(),
            artifacts_dir=settings.artifacts_dir,
        )
        result = await registry.invoke(args.name, json.loads(args.args or "{}"), ctx=ctx, dry_run=args.dry_run)
        _print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2, default=str))
        return 0 if result.ok else 1
    return 2


async def _cmd_mission(args: argparse.Namespace) -> int:
    from arc.memory import open_memory

    memory = open_memory()
    store = memory.store
    try:
        if args.action in {"list", "ls"}:
            missions = store.list_missions(limit=args.limit)
            for mission in missions:
                progress = store.task_progress(mission.id)
                _print(
                    f"{mission.id}  {mission.status:<16} {mission.goal[:70]}  {progress}"
                )
        elif args.action == "show":
            report = store.mission_report(args.name or "")
            _print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
        elif args.action == "cancel":
            kernel = await _build_kernel(interactive_approvals=False)
            try:
                kernel.cancel(args.name or "")
            finally:
                await kernel.shutdown()
            _print("cancel requested")
        elif args.action == "resume":
            kernel = await _build_kernel()
            await kernel.start()
            try:
                outcome = await kernel.resume(args.name or "")
                _print(outcome.text if outcome else "nothing to resume")
            finally:
                await kernel.shutdown()
        return 0
    finally:
        await memory.close()


# ---------------------------------------------------------------------------
# secrets & provider probes
# ---------------------------------------------------------------------------


async def _cmd_voice(args: argparse.Namespace) -> int:
    """Inspect or prepare the speech engines."""
    from arc.config import get_settings
    from arc.voice.stt import _local_model_size, make_stt
    from arc.voice.stt import available_engines as stt_engines
    from arc.voice.tts import available_engines as tts_engines
    from arc.voice.tts import list_sapi_voices_isolated

    settings = get_settings()
    stt = stt_engines(settings)
    tts = tts_engines(settings)

    if args.action in {"status", "ls"}:
        _print(f"stt engines : {stt}")
        _print(f"tts engines : {tts}")
        _print(f"local model : {_local_model_size(settings.voice)} (downloads on first use)")
        _print(f"language    : {settings.voice.language}")
        voices = list_sapi_voices_isolated()
        _print(f"sapi voices : {len(voices)}")
        for voice in voices:
            _print(f"  · {voice.name} {voice.languages[:2]}")
        return 0

    if args.action == "warmup":
        try:
            engine = make_stt(settings)
        except Exception as exc:  # noqa: BLE001
            _print(f"no speech engine: {exc}")
            return 2
        _print(f"preparing {type(engine).__name__} … (this may download a model once)")
        if hasattr(engine, "warmup"):
            info = await engine.warmup()
            _print(f"  ready: {info}")
        else:
            _print("  this engine has nothing to preload")
        return 0

    _print("usage: arc voice status|warmup")
    return 2


async def _cmd_secrets(args: argparse.Namespace) -> int:
    import getpass

    from arc.secrets import get_secret_store

    store = get_secret_store()

    if args.action in {"list", "ls", "status"}:
        info = store.describe()
        _print(f"backend: {info['vault']['backend']}")
        _print(f"vault  : {info['vault']['path']}")
        _print(f"env    : {info['env_file']}")
        _print("")
        stored = info["secrets"]
        if not stored:
            _print("  no secrets stored")
        for record in stored:
            _print(f"  ✓ {record['name']:<22} {record['source']:<7} ({record['length']} chars)")
        unset = [item for item in info["known"] if not item["present"]]
        if unset:
            _print("  unset:")
            for record in unset:
                _print(f"    · {record['name']}")
        return 0

    if args.action == "set":
        if not args.name:
            _print("usage: arc secrets set <name> [--target vault|dotenv] [--stdin]")
            return 2
        value = sys.stdin.readline().strip() if args.stdin else getpass.getpass(
            f"  paste {args.name} (input is hidden): "
        ).strip()
        if not value:
            _print("  empty value — nothing stored")
            return 1
        if len(value) < 12:
            _print("  that looks too short to be an API key — aborted")
            return 1
        where = store.set(args.name, value, target=args.target)
        _print(f"  stored {args.name} in {where} ({len(value)} chars)")
        _print(f"  future reads resolve from: {store.source_of(args.name)}")
        return 0

    if args.action == "delete":
        if not args.name:
            _print("usage: arc secrets delete <name>")
            return 2
        removed = store.delete(args.name)
        _print(f"  removed: {', '.join(removed) or 'nothing found'}")
        return 0

    if args.action == "migrate":
        if not args.name:
            _print("usage: arc secrets migrate <name>")
            return 2
        source = store.source_of(args.name)
        value = store.get(args.name)
        if not value:
            _print(f"  {args.name}: nothing to migrate")
            return 1
        if source == "dpapi":
            _print(f"  {args.name}: already in the DPAPI vault")
            return 0
        store.vault.set(store.candidates(args.name)[0], value)
        # Remove the plaintext copy now that the vault holds it.
        if source == "dotenv":
            store.dotenv.delete(store.candidates(args.name)[0])
        _print(f"  {args.name}: moved from {source} into the DPAPI vault")
        _print(f"  reads now resolve from: {store.source_of(args.name)}")
        return 0

    if args.action == "check":
        if not args.name:
            _print("usage: arc secrets check <name>")
            return 2
        source = store.source_of(args.name)
        value = store.get(args.name) or ""
        _print(
            f"  {args.name}: {'present' if value else 'MISSING'} from {source}"
            + (f" ({len(value)} chars)" if value else "")
        )
        return 0 if value else 1

    _print("unknown action")
    return 2


async def _cmd_nvidia(args: argparse.Namespace) -> int:
    """Live NVIDIA probe: connectivity, chat, streaming, vision, tool calling."""
    from arc.config import get_settings
    from arc.llm.providers.nvidia import NvidiaProvider
    from arc.llm.types import ChatMessage, ChatRequest, ToolSpec

    settings = get_settings()
    config = settings.provider("nvidia")
    if config is None:
        _print("the nvidia provider is not configured in config/arc.toml")
        return 2
    key = config.resolve_api_key()
    if not key:
        _print("no NVIDIA key found. Run: arc secrets set nvidia")
        return 2

    transport = NvidiaProvider(config)
    model_id = args.model or config.models[0].id
    try:
        _print(f"probing {config.base_url} with {model_id} …")
        health = await transport.health()
        _print(f"  health: {'ok' if health.ok else 'FAILED'} {health.latency_ms:.0f}ms models={len(health.models)}")
        if health.error:
            _print(f"  error: {health.error[:300]}")
            return 1
        if model_id not in health.models:
            _print(f"  ! {model_id} is not in the model listing")

        result = await transport.chat(
            ChatRequest(
                messages=[ChatMessage.user("در یک جمله بگو آماده‌ای.")],
                model=model_id,
                temperature=1.0,
                top_p=0.95,
                max_tokens=256,
            )
        )
        _print(
            f"  chat: {result.latency_ms:.0f}ms finish={result.finish_reason} "
            f"tokens in={result.usage.prompt_tokens} out={result.usage.completion_tokens}"
        )
        _print(f"  reply: {result.text[:200]}")
        if args.tools:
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
                    messages=[ChatMessage.user("Check the operating system. Use the tool.")],
                    model=model_id,
                    max_tokens=512,
                    tools=[tool],
                )
            )
            calls = [(call.name, call.arguments) for call in result.tool_calls]
            _print(f"  tool calls: {calls or 'none'}")
        return 0
    finally:
        await transport.aclose()


# ---------------------------------------------------------------------------
# parser
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="arc",
        description="A.R.C — Autonomous Reasoning Core",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="store_true", help="print the version and exit")
    subparsers = parser.add_subparsers(dest="command")

    doctor = subparsers.add_parser("doctor", help="report what works on this machine")
    doctor.add_argument("--offline", action="store_true", help="skip network probes")
    doctor.add_argument("--json", action="store_true", help="also print machine-readable JSON")

    serve = subparsers.add_parser("serve", help="start the local API and UI server")
    serve.add_argument("--host", default=None)
    serve.add_argument("--port", type=int, default=None)

    chat = subparsers.add_parser("chat", help="talk to the agent")
    chat.add_argument("text", nargs="*", help="one-shot message; omit for an interactive session")
    chat.add_argument("--session", default=None)
    chat.add_argument("--cwd", default=None)

    mem = subparsers.add_parser("memory", help="inspect and edit long-term memory")
    mem.add_argument("action", choices=["list", "ls", "search", "add", "forget", "stats", "decay", "reindex"])
    mem.add_argument("query", nargs="*", default=[])
    mem.add_argument("--limit", type=int, default=20)
    mem.add_argument("--kind", default="fact")
    mem.add_argument("--title", default="")
    mem.add_argument("--pin", action="store_true")

    models = subparsers.add_parser("models", help="inspect providers and routing")
    models.add_argument("action", choices=["list", "ls", "health", "routing"], default="list", nargs="?")

    tools = subparsers.add_parser("tools", help="list or run a tool directly")
    tools.add_argument("action", choices=["list", "ls", "run"], default="list", nargs="?")
    tools.add_argument("name", nargs="?", help="tool name for 'run'")
    tools.add_argument("--args", default="{}", help="JSON arguments for 'run'")
    tools.add_argument("--dry-run", action="store_true")

    mission = subparsers.add_parser("mission", help="inspect and control missions")
    mission.add_argument("action", choices=["list", "ls", "show", "cancel", "resume"], default="list", nargs="?")
    mission.add_argument("name", nargs="?", help="mission id")
    mission.add_argument("--limit", type=int, default=20)

    secrets = subparsers.add_parser("secrets", help="manage API keys in local secret storage")
    secrets.add_argument("action", choices=["list", "ls", "status", "set", "delete", "check", "migrate"], default="list", nargs="?")
    secrets.add_argument("name", nargs="?", help="secret name, e.g. nvidia")
    secrets.add_argument("--target", choices=["vault", "dotenv", "env"], default="vault")
    secrets.add_argument("--stdin", action="store_true", help="read the value from stdin instead of prompting")

    nvidia = subparsers.add_parser("nvidia", help="probe the NVIDIA NIM connection")
    nvidia.add_argument("--model", default=None)
    nvidia.add_argument("--tools", action="store_true", help="also test tool calling")

    voice = subparsers.add_parser("voice", help="speech engines: status or warm up the local model")
    voice.add_argument("action", choices=["status", "ls", "warmup"], default="status", nargs="?")

    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.version:
        from arc import __version__

        _print(f"A.R.C {__version__}")
        return 0

    if not args.command:
        from arc import __version__ as _version
        from arc import banner as _theme

        _theme.print_banner(version=_version)
        parser.print_help()
        return 0

    handlers = {
        "doctor": _cmd_doctor,
        "serve": _cmd_serve,
        "chat": _cmd_chat,
        "memory": _cmd_memory,
        "models": _cmd_models,
        "tools": _cmd_tools,
        "mission": _cmd_mission,
        "secrets": _cmd_secrets,
        "nvidia": _cmd_nvidia,
        "voice": _cmd_voice,
    }
    handler = handlers.get(args.command)
    if handler is None:
        parser.print_help()
        return 2

    try:
        return asyncio.run(handler(args))
    except KeyboardInterrupt:
        _print("\ninterrupted")
        return 130
    except Exception as exc:  # noqa: BLE001
        _print(f"error: {type(exc).__name__}: {exc}")
        if os.environ.get("ARC_DEBUG"):
            raise
        return 1


if __name__ == "__main__":
    sys.exit(main())