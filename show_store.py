from __future__ import annotations

from dataclasses import dataclass
import os
import shutil

from qplayer_config import QProjConfig, ShowMetadata, load_qproj, load_qproj_from_bytes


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
        print(f"[Startup] Loaded show file {path}")
        return show
    except FileNotFoundError:
        print(f"[Startup] Show file not found: {path}. Starting with an empty show.")
    except Exception as exc:
        print(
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
            print(f"Backup created at {backup_path}")
        except Exception as exc:
            applied_from_memory_only = True
            print(f"Error creating backup for cue file {exc}")

    try:
        with open(cue_file, "wb") as handle:
            handle.write(payload)
            print(f"Successfully wrote {len(payload)} bytes to {cue_file}")
    except Exception as exc:
        applied_from_memory_only = True
        print(f"Error writing to cue file {exc}")

    return ShowUpdateResult(
        config=config,
        applied_from_memory_only=applied_from_memory_only,
    )
