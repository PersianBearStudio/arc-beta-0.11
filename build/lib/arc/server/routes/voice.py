"""Voice endpoints."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field

from arc.core.kernel import Kernel
from arc.errors import CapabilityMissing
from arc.runtime import run_blocking
from arc.server.deps import get_kernel, get_voice

router = APIRouter(prefix="/voice", tags=["voice"])

#: Refuse absurd uploads before reading them into memory.
MAX_AUDIO_BYTES = 24 * 1024 * 1024


class SpeakRequest(BaseModel):
    text: str = Field(min_length=1, max_length=4_000)
    language: str = ""


class ListenRequest(BaseModel):
    timeout_s: float = Field(default=15.0, ge=1.0, le=60.0)
    expect_wake_word: bool = False
    session_id: str | None = None
    speak_reply: bool = True


class ContinuousRequest(BaseModel):
    start: bool = True


@router.get("/status")
async def status(request: Request, kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    voice = get_voice(request)
    if voice is None:
        return {"enabled": False, "reason": "voice is not initialised"}
    return {"enabled": True, **voice.capabilities()}


@router.post("/transcribe")
async def transcribe(
    file: UploadFile = File(...),
    language: str = Form(""),
    kernel: Kernel = Depends(get_kernel),
) -> dict[str, Any]:
    """Transcribe an uploaded WAV.

    The browser records and encodes 16 kHz mono WAV itself, so the server needs no
    media decoder. This is the path the simple UI's microphone button uses; the
    server-side microphone loop remains available for hands-free mode.
    """
    from arc.voice.stt import make_stt

    payload = await file.read()
    if not payload:
        raise HTTPException(400, "empty audio upload")
    if len(payload) > MAX_AUDIO_BYTES:
        raise HTTPException(413, "audio upload is too large")

    # The browser sends WAV, but webm/opus or mp3 are normalised too so the endpoint
    # is not coupled to one recorder implementation.
    from arc.voice.audio import to_wav_bytes

    try:
        wav = await run_blocking(to_wav_bytes, payload, timeout=60)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(415, f"could not decode the audio: {exc}") from exc

    try:
        engine = make_stt(kernel.settings)
    except CapabilityMissing as exc:
        raise HTTPException(501, str(exc)) from exc

    try:
        transcript = await engine.transcribe(
            wav, language=language or kernel.settings.voice.stt_language
        )
    except CapabilityMissing as exc:
        raise HTTPException(501, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f"transcription failed: {exc}") from exc

    return {
        **transcript.to_dict(),
        "bytes": len(payload),
        "engine": transcript.engine,
    }


@router.get("/devices")
async def devices(kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    """Report which speech engines are actually usable right now."""
    from arc.runtime import module_available
    from arc.voice.stt import (
        WHISPER_SIZES,
        _local_model_size,
    )
    from arc.voice.stt import available_engines as stt_engines
    from arc.voice.tts import available_engines as tts_engines

    stt = stt_engines(kernel.settings)
    tts = tts_engines(kernel.settings)
    return {
        "stt": {
            **stt,
            "local_ready": bool(stt.get("local")),
            "configured_model": kernel.settings.voice.stt_model,
            "local_model": _local_model_size(kernel.settings.voice),
            "sizes": sorted(WHISPER_SIZES),
        },
        "tts": tts,
        "browser_microphone": True,
        "server_microphone": module_available("sounddevice"),
    }


@router.post("/speak")
async def speak(
    payload: SpeakRequest, request: Request, kernel: Kernel = Depends(get_kernel)
) -> dict[str, Any]:
    """Speak text on the machine's speakers.

    Works whether or not the hands-free voice session is running: the engine is
    built on demand so the simple UI's "speak the reply" path never depends on a
    background loop being started first.
    """
    from arc.voice.tts import make_tts

    text = payload.text.strip()
    if not text:
        raise HTTPException(400, "nothing to speak")
    language = payload.language or kernel.settings.voice.language

    voice = get_voice(request)
    engine_name = "voice-session"
    try:
        if voice is not None:
            spoke = await voice.speak(text, language=language)
            engine_name = getattr(voice.tts, "last_engine", None) or "voice-session"
        else:
            engine = make_tts(kernel.settings)
            try:
                spoke = await engine.speak(text, language=language)
                engine_name = getattr(engine, "last_engine", None) or engine.name
            finally:
                await engine.aclose()
    except CapabilityMissing as exc:
        raise HTTPException(501, str(exc)) from exc
    if not spoke:
        raise HTTPException(502, "no speech engine could render that text")
    return {"spoke": True, "language": language, "engine": engine_name, "chars": len(text)}


@router.post("/listen")
async def listen(
    payload: ListenRequest, request: Request, kernel: Kernel = Depends(get_kernel)
) -> dict[str, Any]:
    voice = get_voice(request)
    if voice is None:
        raise HTTPException(503, "voice is not initialised")
    try:
        turn = await voice.converse_once(
            session_id=payload.session_id,
            speak_reply=payload.speak_reply,
            expect_wake_word=payload.expect_wake_word,
            listen_timeout_s=payload.timeout_s,
        )
    except CapabilityMissing as exc:
        raise HTTPException(501, str(exc)) from exc
    return turn.to_dict()


@router.post("/stop")
async def stop(request: Request, kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    voice = get_voice(request)
    if voice is None:
        raise HTTPException(503, "voice is not initialised")
    voice.stop()
    return {"stopped": True}


@router.post("/continuous")
async def continuous(
    payload: ContinuousRequest, request: Request, kernel: Kernel = Depends(get_kernel)
) -> dict[str, Any]:
    voice = get_voice(request)
    if voice is None:
        raise HTTPException(503, "voice is not initialised")
    if not payload.start:
        voice.stop()
        return {"running": False}
    app = request.app
    task = getattr(app.state, "voice_task", None)
    if task is not None and not task.done():
        return {"running": True, "note": "already running"}
    app.state.voice_task = asyncio.create_task(voice.run_continuous())
    return {"running": True}