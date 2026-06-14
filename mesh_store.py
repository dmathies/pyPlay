from __future__ import annotations

from dataclasses import asdict
import glob
import json
import logging
import os
import time
from typing import Any

from qplayer_config import Point


DEFAULT_SAVE_DIR = "mesh_versions"
LOGGER = logging.getLogger(__name__)


def save_mesh_version(renderer, save_dir: str = DEFAULT_SAVE_DIR) -> int:
    os.makedirs(save_dir, exist_ok=True)

    version = _next_version(save_dir)
    payload = {
        "version": version,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "left_grid": grid_to_points(renderer.left_grid),
        "right_grid": grid_to_points(renderer.right_grid),
        "left_corners": corners_to_payload(renderer.left_corners),
        "right_corners": corners_to_payload(renderer.right_corners),
    }

    path = os.path.join(save_dir, f"mesh_v{version:03d}.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
    with open(os.path.join(save_dir, "mesh_latest.json"), "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)

    LOGGER.info("[mesh] saved %s", path)
    return version


def load_latest_mesh(save_dir: str = DEFAULT_SAVE_DIR) -> dict[str, Any] | None:
    path = os.path.join(save_dir, "mesh_latest.json")
    return _load_mesh_file(path, label="latest mesh")


def load_previous_mesh(save_dir: str = DEFAULT_SAVE_DIR) -> dict[str, Any] | None:
    versions = sorted(glob.glob(os.path.join(save_dir, "mesh_v*.json")))
    if len(versions) < 2:
        return None
    return _load_mesh_file(versions[-2], label="previous mesh")


def apply_mesh_state(renderer, loaded_mesh: dict[str, Any], context: str = "mesh restore") -> bool:
    try:
        version = loaded_mesh.get("version", "unknown")
        LOGGER.info("[mesh] reverting to v%s", version)

        _restore_grid(
            renderer,
            screen="left",
            loaded_grid=loaded_mesh.get("left_grid") or [],
            current_grid=renderer.left_grid,
        )
        _restore_grid(
            renderer,
            screen="right",
            loaded_grid=loaded_mesh.get("right_grid") or [],
            current_grid=renderer.right_grid,
        )

        left_corners_data = loaded_mesh.get("left_corners") or []
        right_corners_data = loaded_mesh.get("right_corners") or []
        if len(left_corners_data) != 4 or len(right_corners_data) != 4:
            raise ValueError("corner payload must contain exactly 4 points per screen")

        renderer.set_corners([Point(c["x"], c["y"]) for c in left_corners_data], "left")
        renderer.set_corners([Point(c["x"], c["y"]) for c in right_corners_data], "right")
        return True
    except (AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
        LOGGER.warning("[mesh] Failed during %s: %s", context, exc)
        return False


def grid_to_points(grid) -> list[list[list[float]]]:
    return [[[x, y] for (x, y) in row] for row in grid]


def corners_to_payload(corners) -> list[dict[str, float]]:
    return [{"x": corner.x, "y": corner.y} for corner in corners]


def mesh_data_payload(renderer, screen: str) -> dict[str, Any]:
    resolved_screen = "left" if screen != "right" else "right"
    grid = renderer.left_grid if resolved_screen == "left" else renderer.right_grid
    return {
        "type": "mesh_data",
        "screen": resolved_screen,
        "points": grid_to_points(grid),
    }


def perspective_payload(renderer) -> dict[str, Any]:
    return {
        "type": "perspective",
        "leftCorners": [asdict(point) for point in renderer.left_corners],
        "rightCorners": [asdict(point) for point in renderer.right_corners],
    }


def saved_mesh_perspective_payload(loaded_mesh: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "perspective",
        "leftCorners": loaded_mesh["left_corners"],
        "rightCorners": loaded_mesh["right_corners"],
    }


def _next_version(save_dir: str) -> int:
    versions = sorted(glob.glob(os.path.join(save_dir, "mesh_v*.json")))
    if not versions:
        return 1

    last = versions[-1]
    try:
        number = int(os.path.basename(last)[6:9])
    except (TypeError, ValueError):
        number = len(versions) + 1
    return number + 1


def _load_mesh_file(path: str, label: str) -> dict[str, Any] | None:
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (json.JSONDecodeError, OSError) as exc:
        LOGGER.warning("[mesh] Failed to load %s from %s: %s", label, path, exc)
        return None


def _restore_grid(renderer, screen: str, loaded_grid, current_grid) -> None:
    saved_rows = len(loaded_grid)
    saved_cols = len(loaded_grid[0]) if saved_rows else 0
    current_rows = len(current_grid)
    current_cols = len(current_grid[0]) if current_rows else 0

    if (saved_rows, saved_cols) != (current_rows, current_cols):
        LOGGER.warning(
            f"[mesh] {screen} grid size mismatch: saved={saved_cols}x{saved_rows} "
            f"current={current_cols}x{current_rows}; restoring overlap only"
        )

    for row_index, row in enumerate(loaded_grid[:current_rows]):
        for column_index, (x, y) in enumerate(row[:current_cols]):
            renderer.update_vbo_vertex(screen, row_index, column_index, x, y)
