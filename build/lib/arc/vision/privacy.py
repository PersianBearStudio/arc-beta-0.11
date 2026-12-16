"""Privacy gate for image understanding.

Sending a screenshot to a remote model is a different act from sending text: it can
contain passwords on screen, private messages, or documents. This module decides
whether that is allowed, and always for a stated reason.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse


def is_local_endpoint(base_url: str, local_hosts: list[str] | None = None) -> bool:
    try:
        host = (urlparse(base_url or "").hostname or "").lower()
    except ValueError:
        return False
    if not host:
        return False
    allowed = {h.lower() for h in (local_hosts or ["localhost", "127.0.0.1", "::1", "0.0.0.0"])}
    if host in allowed:
        return True
    # Link-local and loopback ranges.
    return host.startswith("127.") or host.endswith(".local")


def evaluate(settings: Any, provider: Any) -> tuple[bool, str]:
    """Return ``(allowed, reason)`` for uploading an image to this provider."""
    if provider is None:
        return False, "no vision-capable provider is configured"
    base_url = str(getattr(provider, "base_url", "") or "")
    local_hosts = list(getattr(getattr(settings, "vision", None), "local_hosts", []) or [])
    if is_local_endpoint(base_url, local_hosts):
        return True, f"local endpoint ({base_url}) — pixels stay on this machine"
    if bool(getattr(getattr(settings, "vision", None), "allow_cloud_upload", False)):
        return True, "cloud upload enabled in settings"
    return (
        False,
        "screenshots would be uploaded to a remote service. Enable "
        "`vision.allow_cloud_upload` (Settings → Vision privacy) to permit it, "
        "or configure a local vision model.",
    )


__all__ = ["is_local_endpoint", "evaluate"]