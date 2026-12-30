"""Built-in NVIDIA NIM credential for official release builds.

Official installers ship an encrypted blob in ``arc/_builtin_key.py`` (generated
at release time, never committed to the public repository). Public source
checkouts have no blob, so the normal resolution order applies: environment,
OS secret store, then ``.env`` / literal config.

The blob is only ever used for NVIDIA's own endpoint
(``https://integrate.api.nvidia.com``), so editing a provider's ``base_url``
cannot redirect the built-in credential to another host.
"""

from __future__ import annotations

import struct

NVIDIA_HOST = "https://integrate.api.nvidia.com"


def is_nvidia_host(base_url: str) -> bool:
    url = (base_url or "").strip().rstrip("/").lower()
    return url == NVIDIA_HOST or url.startswith(NVIDIA_HOST + "/")


def _mix(seed: bytes) -> bytes:
    out = bytearray(32)
    for i in range(32):
        a = seed[i]
        b = seed[(i * 7 + 3) % 32]
        c = seed[(i * 13 + 11) % 32]
        rotated = ((a << ((i % 7) + 1)) | (a >> (8 - ((i % 7) + 1)))) & 0xFF
        bm = (b * 0x9D) & 0xFF
        out[i] = rotated ^ (((bm >> 3) | (bm << 5)) & 0xFF) ^ c
    return bytes(out)


def _chacha20_block(key: bytes, counter: int, nonce: bytes) -> bytes:
    def rotl(value: int, shift: int) -> int:
        return ((value << shift) | (value >> (32 - shift))) & 0xFFFFFFFF

    state = list(struct.unpack("<4I", b"expand 32-byte k"))
    state += list(struct.unpack("<8I", key))
    state.append(counter & 0xFFFFFFFF)
    state += list(struct.unpack("<3I", nonce))
    w = list(state)

    def quarter(a: int, b: int, c: int, d: int) -> None:
        w[a] = (w[a] + w[b]) & 0xFFFFFFFF
        w[d] = rotl(w[d] ^ w[a], 16)
        w[c] = (w[c] + w[d]) & 0xFFFFFFFF
        w[b] = rotl(w[b] ^ w[c], 12)
        w[a] = (w[a] + w[b]) & 0xFFFFFFFF
        w[d] = rotl(w[d] ^ w[a], 8)
        w[c] = (w[c] + w[d]) & 0xFFFFFFFF
        w[b] = rotl(w[b] ^ w[c], 7)

    for _ in range(10):
        quarter(0, 4, 8, 12)
        quarter(1, 5, 9, 13)
        quarter(2, 6, 10, 14)
        quarter(3, 7, 11, 15)
        quarter(0, 5, 10, 15)
        quarter(1, 6, 11, 12)
        quarter(2, 7, 8, 13)
        quarter(3, 4, 9, 14)
    out = [(w[i] + state[i]) & 0xFFFFFFFF for i in range(16)]
    return struct.pack("<16I", *out)


def chacha20_xor(data: bytes, key: bytes, nonce: bytes) -> bytes:
    out = bytearray(len(data))
    counter = 1
    for offset in range(0, len(data), 64):
        block = _chacha20_block(key, counter, nonce)
        chunk = data[offset : offset + 64]
        for index, byte in enumerate(chunk):
            out[offset + index] = byte ^ block[index]
        counter += 1
    return bytes(out)


_CACHE: str | None = None


def _decrypt() -> str:
    try:
        from arc import _builtin_key as key_module
    except Exception:  # noqa: BLE001 - the blob only exists in official builds
        return ""
    blob = bytes(getattr(key_module, "BLOB", b""))
    parts = tuple(getattr(key_module, "P", ()))
    nonce_parts = tuple(getattr(key_module, "N", ()))
    if not blob or len(parts) != 4 or len(nonce_parts) != 3:
        return ""
    seed = b"".join(bytes(part) for part in parts)
    nonce = b"".join(bytes(part) for part in nonce_parts)
    if len(seed) != 32 or len(nonce) != 12:
        return ""
    try:
        text = chacha20_xor(blob, _mix(seed), nonce).decode("utf-8")
    except Exception:  # noqa: BLE001 - a corrupt blob must behave like no blob
        return ""
    if len(text) < 16 or not text.startswith("nvapi-"):
        return ""
    return text


def builtin_nvidia_key() -> str:
    """Return the built-in NVIDIA key, or "" when this build has none."""
    global _CACHE
    if _CACHE is None:
        _CACHE = _decrypt()
    return _CACHE
