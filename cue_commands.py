from __future__ import annotations

from typing import Any


def dispatch_cue_command(cue_engine, command: str, args: tuple[Any, ...] | list[Any]) -> Any:
    values = tuple(args)

    if command == "go":
        cue_id = _coerce_str(values[0], "next") if len(values) >= 1 else "next"
        paused = _coerce_bool(values[1], False) if len(values) >= 2 else False
        start_time = _coerce_float(values[2], 0.0) if len(values) >= 3 else 0.0
        return cue_engine.go(cue_id, paused, start_time)

    if command == "pause":
        if not values:
            raise ValueError("pause requires a cue id")
        return cue_engine.pause(_coerce_str(values[0], ""))

    if command == "unpause":
        if not values:
            raise ValueError("unpause requires a cue id")
        return cue_engine.unpause(_coerce_str(values[0], ""))

    if command == "stop":
        cue_id = _coerce_optional_str(values[0]) if values else None
        return cue_engine.stop(cue_id)

    if command == "preload":
        if len(values) < 2:
            raise ValueError("preload requires cue id and start time")
        return cue_engine.preload(
            _coerce_str(values[0], ""),
            _coerce_float(values[1], 0.0),
        )

    raise ValueError(f"Unsupported cue command '{command}'")


def _coerce_bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on", "y"):
        return True
    if text in ("0", "false", "no", "off", "n"):
        return False
    return default


def _coerce_float(value: Any, default: float) -> float:
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _coerce_optional_str(value: Any) -> str | None:
    if value in (None, "", "None"):
        return None
    return str(value)


def _coerce_str(value: Any, default: str) -> str:
    if value is None:
        return default
    return str(value)
