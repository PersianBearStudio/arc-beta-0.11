"""Visual diff: did the thing I just did actually change the screen?

A click that changes nothing is a failed click. Rather than having the model stare at
two screenshots and guess, we compute a real pixel diff: total change ratio, a
bounding box, and a coarse grid of the cells that changed. That answers
"did anything happen, and roughly where" cheaply and deterministically.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from arc.logging_setup import get_logger

log = get_logger(__name__)

GRID = 8


@dataclass(slots=True)
class ChangedCell:
    row: int
    col: int
    x: int
    y: int
    width: int
    height: int
    ratio: float


@dataclass(slots=True)
class DiffResult:
    changed_fraction: float
    regions: list[tuple[int, int, int, int]] = field(default_factory=list)
    cells: list[ChangedCell] = field(default_factory=list)
    bounding_box: tuple[int, int, int, int] | None = None
    width: int = 0
    height: int = 0
    engine: str = "numpy"
    taken_at: float = field(default_factory=time.time)

    @property
    def changed(self) -> bool:
        return self.changed_fraction > 0.0005

    def summary(self) -> str:
        if not self.changed:
            return "no visible change"
        box = self.bounding_box
        where = f" inside ({box[0]},{box[1]})-({box[2]},{box[3]})" if box else ""
        return (
            f"{self.changed_fraction * 100:.2f}% of the screen changed{where} "
            f"across {len(self.cells)} region(s)"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "changed": self.changed,
            "changed_fraction": round(self.changed_fraction, 6),
            "summary": self.summary(),
            "bounding_box": list(self.bounding_box) if self.bounding_box else None,
            "cells": [
                {
                    "row": cell.row,
                    "col": cell.col,
                    "rect": [cell.x, cell.y, cell.width, cell.height],
                    "ratio": round(cell.ratio, 4),
                }
                for cell in self.cells
            ],
            "width": self.width,
            "height": self.height,
            "engine": self.engine,
        }


def compare_images(
    before: Path,
    after: Path,
    *,
    threshold: int = 14,
    cell_ratio: float = 0.01,
    max_cells: int = 12,
) -> DiffResult:
    """Diff two screenshots. Sizes may differ; the smaller frame is scaled to match."""
    try:
        import numpy as np
        from PIL import Image
    except ImportError as exc:  # pragma: no cover
        from arc.errors import CapabilityMissing

        raise CapabilityMissing("screen.diff", "pip install Pillow numpy") from exc

    with Image.open(before) as image_before, Image.open(after) as image_after:
        width = min(image_before.width, image_after.width)
        height = min(image_before.height, image_after.height)
        if width <= 0 or height <= 0:
            return DiffResult(0.0)
        left = np.asarray(image_before.convert("L").resize((width, height)), dtype=np.int16)
        right = np.asarray(image_after.convert("L").resize((width, height)), dtype=np.int16)

    difference = np.abs(left - right)
    mask = difference > threshold
    total = mask.size
    changed_fraction = float(mask.sum()) / total if total else 0.0

    rows, cols = np.nonzero(mask)
    bounding_box = None
    if rows.size:
        bounding_box = (int(cols.min()), int(rows.min()), int(cols.max()) + 1, int(rows.max()) + 1)

    cells: list[ChangedCell] = []
    cell_height = max(1, height // GRID)
    cell_width = max(1, width // GRID)
    for row in range(GRID):
        for col in range(GRID):
            top = row * cell_height
            left_edge = col * cell_width
            bottom = height if row == GRID - 1 else top + cell_height
            right_edge = width if col == GRID - 1 else left_edge + cell_width
            patch = mask[top:bottom, left_edge:right_edge]
            if patch.size == 0:
                continue
            ratio = float(patch.sum()) / patch.size
            if ratio >= cell_ratio:
                cells.append(
                    ChangedCell(
                        row=row,
                        col=col,
                        x=left_edge,
                        y=top,
                        width=right_edge - left_edge,
                        height=bottom - top,
                        ratio=ratio,
                    )
                )
    cells.sort(key=lambda cell: -cell.ratio)
    return DiffResult(
        changed_fraction=changed_fraction,
        regions=[(cell.x, cell.y, cell.width, cell.height) for cell in cells[:max_cells]],
        cells=cells[:max_cells],
        bounding_box=bounding_box,
        width=width,
        height=height,
    )


__all__ = ["DiffResult", "ChangedCell", "compare_images", "GRID"]