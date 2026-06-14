from __future__ import annotations

from dataclasses import dataclass
import logging
import os
import shutil

from qplayer_config import QProjConfig, ShowMetadata, load_qproj, load_qproj_from_bytes


LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class ShowUpdateResult:
    config: QProjConfig
    applied_from_memory_only: bool


def empty_show_config() -> QProjConfig:
    return QProjConfig(
        fileFormatVersion=1,
        showSettings=ShowMetadata(),
        columnWidths=[],
        cues=[],
    )


def safe_load_show(path: str) -> QProjConfig:
    try:
        show = load_qproj(path)
        LOGGER.info("[Startup] Loaded show file %s", path)
        return show
    except FileNotFoundError:
        LOGGER.warning(
            "[Startup] Show file not found: %s. Starting with an empty show.", path
        )
    except (OSError, TypeError, ValueError, KeyError) as exc:
        LOGGER.warning(
            f"[Startup] Failed to load show file {path}: {exc}. "
            "Starting with an empty show."
        )
    return empty_show_config()


def apply_show_update(cue_file: str, cue_data: bytes | str) -> ShowUpdateResult:
    payload = cue_data.encode("utf-8") if isinstance(cue_data, str) else cue_data
    config = load_qproj_from_bytes(payload)
    applied_from_memory_only = False

    if os.path.exists(cue_file):
        backup_path = cue_file + ".bak"
        try:
            shutil.copy2(cue_file, backup_path)
            LOGGER.info("[ShowUpdate] Backup created at %s", backup_path)
        except OSError as exc:
            applied_from_memory_only = True
            LOGGER.warning("[ShowUpdate] Error creating backup for cue file: %s", exc)

    try:
        with open(cue_file, "wb") as handle:
            handle.write(payload)
            LOGGER.info(
                "[ShowUpdate] Successfully wrote %s bytes to %s",
                len(payload),
                cue_file,
            )
    except OSError as exc:
        applied_from_memory_only = True
        LOGGER.warning("[ShowUpdate] Error writing to cue file: %s", exc)

    return ShowUpdateResult(
        config=config,
        applied_from_memory_only=applied_from_memory_only,
    )
