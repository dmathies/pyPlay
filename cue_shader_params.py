from __future__ import annotations

from typing import Any, Optional

from qplayer_config import FadeType, Point, ShaderParam


def interpolate_dicts(
    dst: dict[str, Any],
    old: dict[str, Any],
    new: dict[str, Any],
    alpha: float,
) -> None:
    for key in dst:
        if key not in old or key not in new:
            continue

        old_val = old[key]
        new_val = new[key]
        if isinstance(old_val, (int, float)) and isinstance(new_val, (int, float)):
            dst[key] = (1 - alpha) * old_val + alpha * new_val
        elif (
            isinstance(old_val, (tuple, list))
            and isinstance(new_val, (tuple, list))
            and len(old_val) == len(new_val)
            and all(isinstance(v, (int, float)) for v in old_val)
            and all(isinstance(v, (int, float)) for v in new_val)
        ):
            dst[key] = tuple(
                (1 - alpha) * float(old_component) + alpha * float(new_component)
                for old_component, new_component in zip(old_val, new_val)
            )


def smooth_step(alpha: float) -> float:
    return alpha * alpha * (3 - 2 * alpha)


def apply_fade_curve(alpha: float, fade_type: FadeType) -> float:
    alpha = max(0.0, min(1.0, alpha))
    if fade_type == FadeType.SCurve:
        return smooth_step(alpha)
    if fade_type == FadeType.Square:
        return alpha * alpha
    if fade_type == FadeType.InverseSquare:
        return 1.0 - (1.0 - alpha) * (1.0 - alpha)
    return alpha


def shader_params_to_dict(
    shader_params: Optional[list[ShaderParam]],
) -> dict[str, float]:
    if not shader_params:
        return {}
    return {p.name: p.value for p in shader_params}


def coerce_offset_tuple(
    value: Any,
    fallback: tuple[float, float] = (0.0, 0.0),
) -> tuple[float, float]:
    if isinstance(value, Point):
        return (float(value.x), float(value.y))
    if isinstance(value, (tuple, list)) and len(value) >= 2:
        return (float(value[0]), float(value[1]))
    return fallback


def get_reference_offset(
    parameters: Optional[dict[str, Any]],
    fallback: tuple[float, float] = (0.0, 0.0),
) -> tuple[float, float]:
    if not parameters:
        return fallback
    return coerce_offset_tuple(parameters.get("offset"), fallback)


def normalize_shader_parameters(
    parameters: Optional[dict[str, Any]],
    reference_offset: tuple[float, float] = (0.0, 0.0),
) -> dict[str, Any]:
    normalized = dict(parameters or {})
    offset = coerce_offset_tuple(normalized.get("offset"), reference_offset)

    x_value = None
    y_value = None
    for alias in ("xPos", "Xpos", "xpos"):
        if alias in normalized:
            x_value = float(normalized.pop(alias))
            break
    for alias in ("yPos", "Ypos", "ypos"):
        if alias in normalized:
            y_value = float(normalized.pop(alias))
            break

    if x_value is not None or y_value is not None or "offset" in normalized:
        normalized["offset"] = (
            offset[0] if x_value is None else x_value,
            offset[1] if y_value is None else y_value,
        )

    return normalized
