from __future__ import annotations

from typing import TYPE_CHECKING, Optional

import numpy as np
import numpy.typing as npt

if TYPE_CHECKING:
    from active_cue import ActiveCue


def _resolve_universe(
    dmx_state: dict[int, npt.NDArray[np.uint8]],
    active_dmx_universe: Optional[int],
) -> Optional[int]:
    if active_dmx_universe is not None:
        return active_dmx_universe
    if not dmx_state:
        return None
    return next(iter(sorted(dmx_state.keys())))


def get_dmx_rgba(
    dmx_state: dict[int, npt.NDArray[np.uint8]],
    active_dmx_universe: Optional[int],
    dmx_address: Optional[int],
) -> tuple[tuple[float, float, float], float]:
    if not dmx_address:
        return (1.0, 1.0, 1.0), 1.0

    channel = int(dmx_address)
    universe = _resolve_universe(dmx_state, active_dmx_universe)
    if universe is None:
        return (1.0, 1.0, 1.0), 1.0

    values = dmx_state.get(universe)
    if values is None:
        return (1.0, 1.0, 1.0), 1.0

    if channel < 1 or channel > 510:
        return (1.0, 1.0, 1.0), 1.0

    i = channel - 1
    rgb = (values[i] / 255.0, values[i + 1] / 255.0, values[i + 2] / 255.0)
    layer_alpha = values[i + 3] / 255.0 if (i + 3) < len(values) else 1.0
    return rgb, layer_alpha


def get_dmx_rgb(
    dmx_state: dict[int, npt.NDArray[np.uint8]],
    active_dmx_universe: Optional[int],
    dmx_address: Optional[int],
) -> tuple[float, float, float]:
    return get_dmx_rgba(dmx_state, active_dmx_universe, dmx_address)[0]


def get_dmx_raw_values(
    dmx_state: dict[int, npt.NDArray[np.uint8]],
    active_dmx_universe: Optional[int],
    dmx_address: Optional[int],
) -> tuple[int, int, int, int] | None:
    if not dmx_address:
        return None

    universe = _resolve_universe(dmx_state, active_dmx_universe)
    if universe is None:
        return None

    values = dmx_state.get(universe)
    if values is None:
        return None

    channel = int(dmx_address)
    if channel < 1 or channel > 510:
        return None

    i = channel - 1
    return (
        int(values[i]),
        int(values[i + 1]),
        int(values[i + 2]),
        int(values[i + 3]) if (i + 3) < len(values) else 255,
    )


def should_trace_dmx_target(
    active_cue: "ActiveCue",
    trace_cues: set[str],
    trace_addresses: set[int],
) -> bool:
    cue_addr = getattr(active_cue.cue, "dmxAddress", None)
    if trace_cues and active_cue.qid in trace_cues:
        return True
    if trace_addresses and cue_addr in trace_addresses:
        return True
    return False


def format_dmx_trace(
    active_cue: "ActiveCue",
    dmx_color: tuple[float, float, float],
    dmx_layer_alpha: float,
    raw: tuple[int, int, int, int] | None,
) -> str:
    cue_addr = getattr(active_cue.cue, "dmxAddress", None)
    return (
        f"[DMXTrace] cue={active_cue.qid} addr={cue_addr} "
        f"raw={raw} rgb=({dmx_color[0]:.3f},{dmx_color[1]:.3f},{dmx_color[2]:.3f}) "
        f"layer={dmx_layer_alpha:.3f} alpha={active_cue.alpha:.3f} "
        f"layerAlpha={active_cue.layer_alpha:.3f} dmxLayer={active_cue.dmx_layer_alpha:.3f}"
    )
