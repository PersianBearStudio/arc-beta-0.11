"""Perception tests against the real Windows APIs.

These are integration tests: they capture the actual screen and walk the actual
UI Automation tree. They skip cleanly only where the platform genuinely cannot
provide the capability.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="perception is Windows-only")

from arc.vision import capture, diff, ocr, uia  # noqa: E402


def test_monitors_are_reported():
    monitors = capture.list_monitors()
    assert monitors
    primary = monitors[1] if len(monitors) > 1 else monitors[0]
    assert primary["width"] > 0 and primary["height"] > 0


def test_screen_capture_writes_a_real_png(tmp_path):
    target = tmp_path / "shot.png"
    result = capture.capture_screen(target, monitor=1)
    assert target.exists()
    assert target.stat().st_size > 5_000
    assert result.width > 0 and result.height > 0

    from PIL import Image

    with Image.open(target) as image:
        assert image.size == (result.width, result.height)
        assert image.format == "PNG"


def test_region_capture_matches_requested_size(tmp_path):
    result = capture.capture_screen(tmp_path / "region.png", region=(100, 100, 320, 200))
    assert (result.width, result.height) == (320, 200)


def test_uia_backend_is_available():
    health = uia.backend_health()
    assert health["available"] is True, health
    assert health["desktop"]


def test_uia_lists_windows():
    windows = uia.list_windows()
    assert windows, "expected at least one top-level window"
    assert all("hwnd" in window and "rect" in window for window in windows)


def test_uia_tree_walk_is_bounded():
    tree = uia.walk(max_depth=2, max_nodes=50)
    assert tree["count"] >= 1
    assert tree["count"] <= 50
    assert tree["nodes"][0]["depth"] == 0


def test_uia_find_and_resolve_roundtrip():
    matches = uia.find(control_type="ButtonControl", max_results=5, interactive_only=True)
    if not matches:
        pytest.skip("no buttons visible on this desktop")
    control = uia.resolve(matches[0])
    assert control is not None, "a just-found element must be re-resolvable"


def test_foreground_window_is_reported():
    window = capture.foreground_window()
    assert window is None or window["hwnd"] > 0


def test_diff_detects_no_change_between_identical_images(tmp_path):
    shot = tmp_path / "same.png"
    capture.capture_screen(shot, monitor=1, region=(0, 0, 400, 300))
    result = diff.compare_images(shot, shot)
    assert result.changed is False
    assert result.changed_fraction == pytest.approx(0.0)


def test_diff_detects_change_between_different_images(tmp_path):
    from PIL import Image, ImageDraw

    first = tmp_path / "a.png"
    second = tmp_path / "b.png"
    image = Image.new("RGB", (200, 200), "black")
    image.save(first)
    draw = ImageDraw.Draw(image)
    draw.rectangle([40, 40, 160, 160], fill="white")
    image.save(second)

    result = diff.compare_images(first, second)
    assert result.changed is True
    assert result.changed_fraction > 0.1
    assert result.bounding_box is not None
    assert "changed" in result.summary()


def test_ocr_capability_is_reported_honestly():
    engines = ocr.engines()
    local = engines["local"]
    assert isinstance(local["available"], bool)
    if not local["available"]:
        assert local["hint"], "an unavailable engine must tell the user what to install"
        with pytest.raises(Exception):
            ocr.ocr_file(Path("nonexistent.png"))


def test_image_encoding_for_vision_model(tmp_path):
    shot = tmp_path / "encode.png"
    capture.capture_screen(shot, monitor=1, region=(0, 0, 800, 600))
    data = capture.image_bytes(shot, max_dim=600)
    assert data.startswith(b"\x89PNG")
    url = capture.data_url(shot, max_dim=600)
    assert url.startswith("data:image/png;base64,")