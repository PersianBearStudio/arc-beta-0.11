"""Shared pytest fixtures.

These fixtures build *real* subsystems (a real SQLite file in a temp directory, a
real tool registry, a real kernel with a stub model transport). Nothing here
fakes the component under test; only the outside world â€” the network and the
model provider â€” is substituted.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from arc.config import Settings  # noqa: E402
from arc.memory import open_memory  # noqa: E402


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Settings isolated to a temp data dir, with no providers configured."""
    resolved = Settings(
        data_dir=tmp_path / "data",
        providers=[],
        routing={},
        load_dotenv_providers=False,
        load_config_files=False,
        _env_file=None,  # type: ignore[call-arg]
    )
    resolved.ensure_dirs()
    return resolved


@pytest.fixture
def memory(settings: Settings):
    service = open_memory(settings)
    try:
        yield service
    finally:
        service.store.close()


@pytest.fixture(autouse=True)
def _close_open_memory():
    """Tests build real kernels; close their SQLite stores so nothing leaks between tests."""
    yield
    from arc.memory import close_open_services

    close_open_services()


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def tmp_project(tmp_path: Path) -> Iterator[Path]:
    """A small on-disk project used by filesystem and project tools."""
    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    (root / "src" / "main.py").write_text("def main():\n    return 42\n", encoding="utf-8")
    (root / "src" / "util.py").write_text("VALUE = 'hello'\n", encoding="utf-8")
    (root / "README.md").write_text("# Demo\n\nA tiny project.\n", encoding="utf-8")
    (root / "requirements.txt").write_text("requests>=2.31\n", encoding="utf-8")
    (root / ".git").mkdir()
    yield root
