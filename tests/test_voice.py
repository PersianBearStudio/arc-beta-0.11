"""Voice subsystem tests.

The signal-processing and wake-word layers are pure and fully tested here. The
audible layers (SAPI synthesis, microphone capture) are probed for real and skip
only when the machine genuinely cannot provide them.
"""

from __future__ import annotations

import asyncio
import sys

import numpy as np
import pytest

from arc.voice import tts as tts_module
from arc.voice.stt import available_engines as stt_engines
from arc.voice.vad import EndpointDetector, Utterance, rms_energy, trim_silence
from arc.voice.wake import WakeWordMatcher

SR = 16_000
FRAME = 480  # 30 ms


def frames(amplitude: float, count: int) -> list[np.ndarray]:
    return [np.full(FRAME, amplitude, dtype=np.float32) for _ in range(count)]


def tone(amplitude: float, count: int, frequency: float = 220.0) -> list[np.ndarray]:
    t = np.arange(count * FRAME) / SR
    wave = (amplitude * np.sin(2 * np.pi * frequency * t)).astype(np.float32)
    return [wave[index * FRAME : (index + 1) * FRAME] for index in range(count)]


# ---------------------------------------------------------------------------
# energy + endpointing
# ---------------------------------------------------------------------------


def test_rms_energy_measures_amplitude():
    assert rms_energy(np.zeros(FRAME, dtype=np.float32)) == 0.0
    assert rms_energy(np.full(FRAME, 0.5, dtype=np.float32)) == pytest.approx(0.5)
    assert rms_energy(np.full(FRAME, -0.25, dtype=np.float32)) == pytest.approx(0.25)


def test_endpoint_detector_emits_start_then_end():
    detector = EndpointDetector(
        sample_rate=SR, threshold=0.02, silence_ms=300, min_speech_ms=120, adaptive=False
    )
    events = []
    for frame in frames(0.0, 5):  # 150 ms silence
        events.append(detector.feed(frame).kind)
    for frame in tone(0.3, 20):  # 600 ms speech
        events.append(detector.feed(frame).kind)
    for frame in frames(0.0, 15):  # 450 ms silence
        events.append(detector.feed(frame).kind)

    assert "start" in events
    assert "end" in events
    assert events.index("start") < events.index("end")
    # After the end event the detector must be back to silence.
    assert detector.state.value == "silence"


def test_endpoint_detector_ignores_short_clicks():
    detector = EndpointDetector(
        sample_rate=SR, threshold=0.02, silence_ms=300, min_speech_ms=200, adaptive=False
    )
    kinds = [detector.feed(frame).kind for frame in frames(0.4, 3)]  # 90 ms only
    assert "start" not in kinds


def test_endpoint_detector_forces_end_on_max_utterance():
    detector = EndpointDetector(
        sample_rate=SR,
        threshold=0.02,
        silence_ms=5_000,
        min_speech_ms=60,
        max_utterance_ms=300,
        adaptive=False,
    )
    kinds = [detector.feed(frame).kind for frame in tone(0.3, 20)]
    assert "end" in kinds


def test_trim_silence_removes_padding():
    quiet = np.zeros(SR // 2, dtype=np.float32)
    loud = np.full(SR // 2, 0.3, dtype=np.float32)
    samples = np.concatenate([quiet, loud, quiet])
    trimmed = trim_silence(samples, sample_rate=SR, threshold=0.05, pad_ms=0)
    assert len(trimmed) < len(samples)
    assert abs(len(trimmed) - (SR // 2)) < SR * 0.05


def test_utterance_converts_to_valid_wav():
    import io
    import wave

    samples = tone(0.3, 10)[0].repeat(4)
    payload = Utterance(samples=samples, sample_rate=SR).to_wav_bytes()
    assert payload[:4] == b"RIFF"
    with wave.open(io.BytesIO(payload), "rb") as handle:
        assert handle.getframerate() == SR
        assert handle.getnchannels() == 1
        assert handle.getnframes() > 0


# ---------------------------------------------------------------------------
# wake word
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "phrase,expected_command",
    [
        ("arc, list my downloads", "list my downloads"),
        ("Arc please open the browser", "please open the browser"),
        ("hey arc what time is it", "what time is it"),
        ("آرک، وضعیت سیستم را بگو", "وضعیت سیستم را بگو"),
        ("ARC,status", "status"),
    ],
)
def test_wake_word_matches_and_extracts_command(phrase, expected_command):
    matcher = WakeWordMatcher("arc")
    result = matcher.match(phrase)
    assert result.matched, phrase
    assert expected_command.split()[0] in result.command


def test_wake_word_rejects_unrelated_speech():
    matcher = WakeWordMatcher("arc")
    assert matcher.match("what is the weather today").matched is False
    assert matcher.match("").matched is False


def test_wake_word_strip_returns_command_only():
    matcher = WakeWordMatcher("arc")
    assert matcher.strip("arc, do the thing") == "do the thing"
    assert matcher.strip("no wake word here") == "no wake word here"


# ---------------------------------------------------------------------------
# engines
# ---------------------------------------------------------------------------


def test_engine_probes_are_booleans():
    engines = stt_engines()
    assert set(engines) >= {"local", "api"}
    assert all(isinstance(value, bool) for value in engines.values())


def test_tts_engines_report_sapi_presence():
    engines = tts_module.available_engines()
    assert isinstance(engines["sapi"], bool)


@pytest.mark.skipif(sys.platform != "win32", reason="SAPI is Windows-only")
def test_sapi_lists_voices_and_speaks():
    if not tts_module.available_engines()["sapi"]:
        pytest.skip("pyttsx3 is not installed")
    engine = tts_module.SapiTTS(rate=175)
    voices = engine.voices()
    assert voices, "Windows should expose at least one SAPI voice"
    assert all(voice.name for voice in voices)

    async def go():
        try:
            return await engine.speak("A.R.C test.", language="en-US")
        finally:
            await engine.aclose()

    assert asyncio.run(go()) is True


def test_make_tts_can_be_disabled_by_config(settings):
    settings.voice.tts_engine = "none"
    with pytest.raises(Exception) as error:
        tts_module.make_tts(settings)
    assert "disabled" in str(error.value)


def test_make_stt_explains_missing_engine(settings):
    from arc.voice.stt import make_stt

    settings.voice.stt_engine = "local"
    if stt_engines()["local"]:
        pytest.skip("faster-whisper is installed; the error path cannot be exercised")
    with pytest.raises(Exception) as error:
        make_stt(settings)
    assert "faster-whisper" in str(error.value)