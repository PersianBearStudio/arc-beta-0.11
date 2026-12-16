"""Audio conversion and playback.

One place that knows how to turn *whatever* the browser or a TTS service produced
into the two things the rest of the system needs: 16 kHz mono PCM for speech
recognition, and loudspeaker output for replies.

Decoding uses PyAV (already present as a faster-whisper dependency), so webm/opus
from a browser and mp3 from a cloud voice both work without shipping ffmpeg.
"""

from __future__ import annotations

import io
import wave
from typing import Any

from arc.logging_setup import get_logger
from arc.runtime import module_available, try_import

log = get_logger(__name__)

TARGET_RATE = 16_000


def is_wav(data: bytes) -> bool:
    return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE"


def wav_to_pcm(data: bytes) -> tuple[Any, int, int]:
    """Return ``(samples_int16, sample_rate, channels)`` from a WAV payload."""
    import numpy as np

    with wave.open(io.BytesIO(data), "rb") as handle:
        channels = handle.getnchannels()
        rate = handle.getframerate()
        frames = handle.readframes(handle.getnframes())
    samples = np.frombuffer(frames, dtype="<i2")
    if channels > 1:
        samples = samples.reshape(-1, channels)
    return samples, rate, channels


def pcm_to_wav(samples: Any, rate: int = TARGET_RATE, channels: int = 1) -> bytes:
    import numpy as np

    array = np.asarray(samples)
    if array.dtype != np.int16:
        array = np.clip(array, -1.0, 1.0)
        array = (array * 32767.0).astype("<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(array.tobytes())
    return buffer.getvalue()


def to_wav_bytes(data: bytes, *, sample_rate: int = TARGET_RATE) -> bytes:
    """Decode any supported container to 16-bit mono WAV at ``sample_rate``.

    A WAV input at the target rate is returned untouched; anything else goes through
    the resampler so callers never have to know what the encoder chose.
    """
    if not data:
        raise ValueError("empty audio payload")
    if is_wav(data):
        try:
            samples, rate, channels = wav_to_pcm(data)
            if rate == sample_rate and channels == 1:
                return data
        except Exception:  # noqa: BLE001 - fall through to the decoder
            pass

    av = try_import("av")
    if av is None:
        if is_wav(data):
            return data
        raise RuntimeError("decoding non-WAV audio requires the 'av' package (pip install av)")

    import numpy as np

    chunks: list[Any] = []
    with av.open(io.BytesIO(data)) as container:
        if not container.streams.audio:
            raise ValueError("the payload contains no audio stream")
        stream = container.streams.audio[0]
        resampler = av.AudioResampler(format="s16", layout="mono", rate=sample_rate)
        for frame in container.decode(stream):
            for resampled in resampler.resample(frame):
                chunks.append(np.asarray(resampled.to_ndarray()).reshape(-1))
        # Flush any buffered frames.
        for resampled in resampler.resample(None):
            chunks.append(np.asarray(resampled.to_ndarray()).reshape(-1))

    if not chunks:
        raise ValueError("the decoder produced no audio")
    samples = np.concatenate(chunks).astype("<i2")
    return pcm_to_wav(samples, rate=sample_rate)


def duration_s(data: bytes) -> float:
    """Best-effort duration of a WAV or compressed payload."""
    if is_wav(data):
        try:
            samples, rate, channels = wav_to_pcm(data)
            frames = len(samples) / channels if channels else len(samples)
            return frames / rate if rate else 0.0
        except Exception:  # noqa: BLE001
            return 0.0
    av = try_import("av")
    if av is None:
        return 0.0
    try:
        with av.open(io.BytesIO(data)) as container:
            if not container.streams.audio:
                return 0.0
            stream = container.streams.audio[0]
            if stream.duration and stream.time_base:
                return float(stream.duration * stream.time_base)
            return float(container.duration) / 1_000_000 if container.duration else 0.0
    except Exception:  # noqa: BLE001
        return 0.0


def play(data: bytes, *, block: bool = True, timeout_s: float | None = None) -> float:
    """Play audio through the default output device. Returns its duration.

    ``sd.wait()`` can block forever when the output device is busy, disappearing, or
    held by another process. Each playback therefore polls the stream with a deadline
    and stops it rather than occupying a worker thread indefinitely — an agent that
    stops answering because a sound card misbehaved is not acceptable.
    """
    if not module_available("sounddevice") or not module_available("numpy"):
        raise RuntimeError("playback requires sounddevice and numpy")
    import time

    import numpy as np
    import sounddevice as sd

    wav = to_wav_bytes(data, sample_rate=TARGET_RATE)
    samples, rate, channels = wav_to_pcm(wav)
    array = np.asarray(samples).astype(np.float32) / 32768.0
    duration = len(array) / (rate * max(1, channels)) if rate else 0.0
    sd.play(array, rate)
    if not block:
        return duration

    deadline = time.monotonic() + (timeout_s if timeout_s else duration + 5.0)
    try:
        while time.monotonic() < deadline:
            stream = sd.get_stream()
            if stream is None or not getattr(stream, "active", False):
                break
            time.sleep(0.05)
        else:
            log.warning("playback exceeded %.0fs; stopping it", deadline - time.monotonic() + 0)
            sd.stop()
    except Exception:  # noqa: BLE001 - a broken device must not raise here
        sd.stop()
    return duration


def stop_playback() -> None:
    try:
        import sounddevice as sd

        sd.stop()
    except Exception:  # noqa: BLE001
        pass


__all__ = [
    "is_wav",
    "wav_to_pcm",
    "pcm_to_wav",
    "to_wav_bytes",
    "duration_s",
    "play",
    "stop_playback",
    "TARGET_RATE",
]