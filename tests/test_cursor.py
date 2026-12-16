"""Virtual-cursor tests: pure motion, sprite rendering, settings and the API surface.

The overlay itself (a real layered window) is deliberately never started here: these
tests must stay hermetic and must not paint on the developer's desktop. Everything that
can be proven without a display is proven; the live behaviour is exercised through the
running server instead.
"""

from __future__ import annotations

import asyncio
import math
from types import SimpleNamespace

import pytest

from arc.config import Settings
from arc.vision import cursor as cursor_mod


def _settings(**overrides) -> Settings:
    values = dict(
        providers=[],
        routing={},
        load_dotenv_providers=False,
        load_config_files=False,
        _env_file=None,
    )
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# motion
# ---------------------------------------------------------------------------


def test_spring_settles_on_target() -> None:
    spring = cursor_mod.SpringCursor()
    spring.aim(640.0, 360.0)
    frames = 0
    while not spring.settled and frames < 600:
        spring.step(1.0 / 120.0)
        frames += 1
    assert spring.settled
    assert frames < 240  # under two simulated seconds
    assert spring.x == pytest.approx(640.0, abs=0.5)
    assert spring.y == pytest.approx(360.0, abs=0.5)
    assert math.isfinite(spring.angle)


def test_spring_heading_follows_velocity() -> None:
    spring = cursor_mod.SpringCursor(x=0.0, y=0.0)
    spring.aim(400.0, 0.0)
    for _ in range(8):
        spring.step(1.0 / 120.0)
    assert abs(spring.angle) < 0.4  # moving right → heading ≈ 0

    spring.aim(400.0, -400.0)  # move up
    for _ in range(12):
        spring.step(1.0 / 120.0)
    assert spring.angle < -0.6  # heading has turned upward (negative y)


def test_spring_clamps_huge_dt() -> None:
    """A stalled frame must not fling the pointer across the screen."""
    spring = cursor_mod.SpringCursor()
    spring.aim(10_000.0, 10_000.0)
    spring.step(10.0)  # absurd dt
    assert abs(spring.x) < 10_000 and abs(spring.y) < 10_000


# ---------------------------------------------------------------------------
# rotation mapping
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("angle", "index"),
    [
        (0.0, 0),  # right
        (-math.pi / 2, 6),  # up
        (math.pi / 2, 18),  # down
        (math.pi, 12),  # left
    ],
)
def test_sprite_index_matches_direction(angle: float, index: int) -> None:
    assert cursor_mod.sprite_index(angle) == index


# ---------------------------------------------------------------------------
# rendering
# ---------------------------------------------------------------------------


def test_sprites_render_as_premultiplied_bgra() -> None:
    if not cursor_mod.available():
        pytest.skip("Pillow/Windows not available")
    sprites = cursor_mod._build_sprites()
    assert len(sprites) == cursor_mod.ANGLES
    expected = cursor_mod.SPRITE_SIZE * cursor_mod.SPRITE_SIZE * 4
    assert all(len(sprite) == expected for sprite in sprites)
    # The sprite must carry visible pixels, not an empty canvas.
    assert any(any(chunk) for chunk in sprites)
    # Pre-multiplication: no channel may exceed its alpha.
    sprite = sprites[0]
    for i in range(0, len(sprite), 4):
        blue, green, red, alpha = sprite[i : i + 4]
        assert blue <= alpha and green <= alpha and red <= alpha


# ---------------------------------------------------------------------------
# settings & controller
# ---------------------------------------------------------------------------


def test_cursor_settings_default_off() -> None:
    resolved = _settings()
    assert resolved.cursor.enabled is False
    assert 120 <= resolved.cursor.glide_ms <= 2000


def test_controller_status_when_disabled() -> None:
    cursor_mod.reset_cursor_controller()
    controller = cursor_mod.get_cursor_controller()
    status = controller.status()
    assert status["enabled"] is False
    # No overlay must have been created just by asking for status.
    assert status["position"] is None
    cursor_mod.reset_cursor_controller()


def test_glide_is_a_noop_when_mode_off() -> None:
    from arc.tools import vision

    ctx = SimpleNamespace(settings=SimpleNamespace(cursor=SimpleNamespace(enabled=False)))
    assert vision._cursor_on(ctx) is False
    assert asyncio.run(vision._glide(ctx, x=10, y=10)) is False


def test_cursor_tool_registered() -> None:
    from arc.tools import build_all_tools

    names = {tool.name for tool in build_all_tools()}
    assert "cursor_move" in names


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------


def test_cursor_api_reports_status_and_toggles_off(tmp_path) -> None:
    from fastapi.testclient import TestClient

    from arc.server.app import create_app

    resolved = _settings(data_dir=tmp_path / "data")
    resolved.ensure_dirs()
    app = create_app(resolved, enable_voice=False)
    with TestClient(app) as client:
        status = client.get("/api/cursor")
        assert status.status_code == 200
        body = status.json()
        assert body["enabled"] is False
        assert "available" in body

        # Turning it *off* (the default) must succeed without opening a window.
        toggled = client.post("/api/cursor/toggle", json={"enabled": False})
        assert toggled.status_code == 200
        assert toggled.json()["enabled"] is False

        patched = client.patch("/api/settings", json={"cursor_enabled": False})
        assert patched.status_code == 200
        assert "cursor.enabled" in patched.json()["changed"]