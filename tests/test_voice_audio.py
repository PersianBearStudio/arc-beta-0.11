"""Audio plumbing tests: format conversion, language routing, and the HTTP edge.

No microphone and no network are required. The engines are represented by small
fakes only where a real voice would be needed; conversion and routing logic are the
real implementations.
"""

from __future__ import annotations

import asyncio

import numpy as np
import pytest

from arc.voice import audio
from arc.voice.tts import CompositeTTS, TTSEngine, Voice


class FakeTTS(TTSEngine):
    def __init__(self, name: str, languages: set[str], *, succeeds: bool = True) -> None:
        self.name = name
        self._languages = languages
        self._succeeds = succeeds
        self.calls: list[str] = []

    async def speak(self, text: str, *, language: str = "", voice: str = "") -> bool:
        self.calls.append(language)
        return self._succeeds

    def stop(self) -> None:
        return None

    def supports(self, language: str) -> bool:
        if not language:
            return True
        return language.split("-")[0].lower() in self._languages

    def voices(self) -> list[Voice]:
        return [Voice(id=self.name, name=self.name, languages=sorted(self._languages))]


# ---------------------------------------------------------------------------
# WAV handling
# ---------------------------------------------------------------------------


def test_wav_roundtrip_preserves_samples():
    samples = (np.sin(np.linspace(0, 40, 1600)) * 12000).astype("<i2")
    wav = audio.pcm_to_wav(samples, rate=16000)
    assert audio.is_wav(wav)
    back, rate, channels = audio.wav_to_pcm(wav)
    assert rate == 16000 and channels == 1
    assert np.array_equal(np.asarray(back), samples)


def test_duration_is_computed_from_samples():
    samples = np.zeros(16000, dtype="<i2")  # one second at 16 kHz
    wav = audio.pcm_to_wav(samples, rate=16000)
    assert audio.duration_s(wav) == pytest.approx(1.0, abs=0.01)


def test_wav_at_target_rate_passes_through_unchanged():
    samples = np.zeros(1600, dtype="<i2")
    wav = audio.pcm_to_wav(samples, rate=16000)
    assert audio.to_wav_bytes(wav) == wav


def test_non_wav_requires_a_decoder_or_raises_clearly():
    # Not RIFF: either PyAV decodes nothing (raises) or the message names the need.
    with pytest.raises(Exception):
        audio.to_wav_bytes(b"not really audio")


def test_empty_payload_is_rejected():
    with pytest.raises(ValueError):
        audio.to_wav_bytes(b"")


# ---------------------------------------------------------------------------
# language routing
# ---------------------------------------------------------------------------


def test_persian_never_uses_an_english_only_engine():
    english = FakeTTS("sapi", {"en"})
    persian = FakeTTS("edge", {"fa", "en"})
    composite = CompositeTTS([english, persian])

    assert asyncio.run(composite.speak("سلام", language="fa")) is True
    assert persian.calls == ["fa"]
    assert english.calls == [], "an English-only voice must not read Persian"
    assert composite.last_engine == "edge"


def test_first_capable_engine_wins():
    first = FakeTTS("edge", {"fa", "en"})
    second = FakeTTS("sapi", {"en"})
    composite = CompositeTTS([first, second])

    assert asyncio.run(composite.speak("hello", language="en")) is True
    assert first.calls == ["en"]
    assert second.calls == [], "the fallback should not be touched when the first works"


def test_fallback_is_used_when_the_preferred_engine_fails():
    failing = FakeTTS("edge", {"en"}, succeeds=False)
    fallback = FakeTTS("sapi", {"en"})
    composite = CompositeTTS([failing, fallback])

    assert asyncio.run(composite.speak("hello", language="en")) is True
    assert failing.calls == ["en"] and fallback.calls == ["en"]
    assert composite.last_engine == "sapi"


def test_no_engine_for_a_language_reports_failure():
    only_english = FakeTTS("sapi", {"en"})
    composite = CompositeTTS([only_english])
    assert asyncio.run(composite.speak("سلام", language="fa")) is False
    assert only_english.calls == []
    assert composite.last_engine is None


def test_empty_language_uses_the_first_engine():
    engine = FakeTTS("any", set())
    composite = CompositeTTS([engine])
    assert asyncio.run(composite.speak("hi", language="")) is True
    assert engine.calls == [""]


# ---------------------------------------------------------------------------
# HTTP edge
# ---------------------------------------------------------------------------


@pytest.fixture
def voice_client(tmp_path):
    from fastapi.testclient import TestClient

    from arc.config import Settings
    from arc.core.kernel import Kernel
    from arc.server.app import create_app

    settings = Settings(
        data_dir=tmp_path / "data",
        providers=[],
        routing={},
        load_dotenv_providers=False,
        load_config_files=False,
        _env_file=None,  # type: ignore[call-arg]
        voice={"enabled": False, "stt_warmup": False},
    )
    settings.ensure_dirs()
    kernel = Kernel(settings)
    app = create_app(settings, kernel=kernel, enable_voice=False)
    app.state.kernel = kernel
    with TestClient(app) as client:
        yield client


def test_devices_reports_effective_local_model(voice_client):
    body = voice_client.get("/api/voice/devices").json()
    assert "stt" in body and "tts" in body
    assert body["stt"]["local_model"] in {"small", "base", "tiny", "medium", "large-v3"}
    assert body["browser_microphone"] is True


def test_empty_upload_is_rejected(voice_client):
    response = voice_client.post(
        "/api/voice/transcribe", files={"file": ("a.wav", b"", "audio/wav")}
    )
    assert response.status_code == 400


def test_garbage_upload_is_rejected_cleanly(voice_client):
    response = voice_client.post(
        "/api/voice/transcribe", files={"file": ("a.wav", b"\x00\x01\x02" * 100, "audio/wav")}
    )
    assert response.status_code == 415
    assert "decode" in response.json()["detail"].lower()


def test_speak_requires_text(voice_client):
    # Empty text is rejected at the schema boundary, before any engine is touched.
    assert voice_client.post("/api/voice/speak", json={"text": ""}).status_code == 422