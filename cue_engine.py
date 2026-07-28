from __future__ import annotations

from datetime import timedelta
import logging
import os
import os.path
import time
from typing import Any, Optional

import numpy as np
import numpy.typing as npt

from active_cue import ActiveCue
from cue_activation import CueActivationManager
from cue_dmx import (
    format_dmx_trace,
    get_dmx_raw_values as get_raw_dmx_values,
    get_dmx_rgb as get_dmx_rgb_values,
    get_dmx_rgba as get_dmx_rgba_values,
    should_trace_dmx_target,
)
from cue_runtime import CueRuntimeManager
from cue_shader_params import (
    apply_fade_curve as apply_shader_fade_curve,
    coerce_offset_tuple,
    get_reference_offset,
    interpolate_dicts as interpolate_shader_dicts,
    normalize_shader_parameters as normalize_shader_parameter_map,
    shader_params_to_dict as shader_params_list_to_dict,
    smooth_step as shader_smooth_step,
)
from dowser_controller import VideoDowserController
from qplayer_config import (
    CueUnion,
    DowserCue,
    FadeType,
    LoopMode,
    ShaderParam,
    ShaderParams,
    StopMode,
    VideoCue,
    VideoFraming,
)
from video_handler import VideoHandler, VideoData, VideoStatus


LOGGER = logging.getLogger(__name__)


class CueEngine:
    def __init__(
        self,
        cues: list[CueUnion],
        renderer,
        video_handler: VideoHandler,
        base_path: str,
        profile_enabled: bool = False,
    ):

        self.callback = None

        self.dimmer = 1.0
        self.cues: dict[str, CueUnion] = {}
        self.renderer = renderer
        self.video_handler = video_handler
        self.active_cues: list[ActiveCue] = []
        self.last_cue = -1
        self.qid_list: list[str] = []
        self.qid_order: dict[str, int] = {}
        self.dmx_state: dict[int, npt.NDArray[np.uint8]] = {}
        self.active_dmx_universe: Optional[int] = None
        self._last_dmx_debug_time = 0.0
        self.dmx_trace_cues = {
            part.strip() for part in os.environ.get("PYPLAY_DMX_TRACE_CUES", "").split(",") if part.strip()
        }
        self.dmx_trace_addresses = {
            int(part.strip())
            for part in os.environ.get("PYPLAY_DMX_TRACE_ADDRS", "").split(",")
            if part.strip()
        }
        self.dmx_trace_every = max(1, int(os.environ.get("PYPLAY_DMX_TRACE_EVERY", "1")))
        self._dmx_trace_counter = 0
        self._dmx_lookup_error_logged = False
        self.dmx_startup_hold_seconds = max(
            0.0, float(os.environ.get("PYPLAY_DMX_STARTUP_HOLD", "0.15"))
        )
        self.base_path = base_path
        self.profile_enabled = profile_enabled
        self.dowser = VideoDowserController.from_environment()
        self.activation = CueActivationManager(self)
        self.runtime = CueRuntimeManager(self)

        self.set_cues(cues)

    def set_cues(self, cues: list[CueUnion]):
        self.cues.clear()
        self.qid_list.clear()
        self.qid_order.clear()

        for index, cue in enumerate(cues):
            self.cues[str(cue.qid)] = cue
            self.qid_list.append(str(cue.qid))
            self.qid_order[str(cue.qid)] = index

            # Load any shaders referenced by the cues in advance
            if isinstance(cue, VideoCue):
                if cue.shader != None and cue.shader != "":
                    try:
                        self.renderer.register_shader_program(cue.shader)
                    except (FileNotFoundError, KeyError, OSError, RuntimeError) as exc:
                        LOGGER.warning(
                            "[CueEngine] Error while loading custom shader '%s': %s",
                            cue.shader,
                            exc,
                        )

        self.refresh_active_cues_from_definitions()

        # Stop all cues that no longer exist
        for acue in self.active_cues:
            if acue.qid not in self.cues:
                acue.complete = True

        self.active_cues.sort(
            key=lambda obj: (obj.z_index, getattr(obj, "cue_order", 0))
        )

    def refresh_active_cues_from_definitions(self):
        for active_cue in self.active_cues:
            cue = self.cues.get(active_cue.qid)
            if not cue:
                continue

            active_cue.cue = cue
            active_cue.cue_order = self.qid_order.get(active_cue.qid, active_cue.cue_order)
            active_cue.media_loopMode = cue.loopMode
            active_cue.media_loopCount = cue.loopCount

            if isinstance(cue, VideoCue):
                active_cue.z_index = cue.zIndex
                if cue.startTime is not None:
                    active_cue.media_startTime = cue.startTime
                playback_duration = self.resolve_video_cue_duration(cue)
                if playback_duration is not None:
                    active_cue.media_duration = playback_duration
                if cue.volume is not None:
                    active_cue.media_volume = cue.volume
                if cue.fadeIn is not None:
                    active_cue.media_fadeIn = cue.fadeIn
                if cue.fadeOut is not None:
                    active_cue.media_fadeOut = cue.fadeOut
                if cue.fadeType is not None:
                    active_cue.media_fadeType = cue.fadeType
                active_cue.media_stompsOthers = cue.stompsOthers
                active_cue.shader_parameters = self.normalize_shader_parameters(
                    self.shader_params_to_dict(cue.shaderParameters)
                )
                self.apply_initial_video_shader_parameters(active_cue, cue)
            elif isinstance(cue, ShaderParams):
                active_cue.media_fadeIn = cue.fadeIn
                active_cue.media_fadeType = cue.fadeType
                active_cue.shader_parameters = self.normalize_shader_parameters(
                    self.shader_params_to_dict(cue.shaderParameters)
                )
                active_cue.shader_parameters_original = active_cue.shader_parameters.copy()
            elif isinstance(cue, VideoFraming):
                active_cue.media_fadeIn = cue.fadeIn
                active_cue.media_fadeType = cue.fadeType
            elif isinstance(cue, DowserCue):
                active_cue.media_fadeIn = 0.0

    def register_callback(self, callback):
        self.callback = callback

    def add_active_cue(self, active_cue: ActiveCue) -> None:
        self.active_cues.append(active_cue)
        self.active_cues.sort(
            key=lambda obj: (obj.z_index, getattr(obj, "cue_order", 0))
        )

    def update_dmx_levels(self, universe: int, data: bytes):
        if universe < 1:
            return

        if data is None:
            return

        # Get the dmx state for this universe, or create one if this universe hs just been discovered
        if universe not in self.dmx_state:
            dmx_state = self.dmx_state[universe] = np.zeros((512,), dtype=np.uint8)
        else:
            dmx_state = self.dmx_state[universe]

        dmx_state[:len(data)] = np.frombuffer(data, dtype=np.uint8)
        self.active_dmx_universe = universe
        if self.renderer is not None:
            try:
                self.renderer.update_dmx_lookup(dmx_state)
            except Exception as exc:
                if not self._dmx_lookup_error_logged:
                    LOGGER.warning(
                        "[DMX] Failed to update renderer DMX lookup for universe=%s: %s",
                        universe,
                        exc,
                    )
                    self._dmx_lookup_error_logged = True

    def apply_initial_video_shader_parameters(self, active_cue: ActiveCue, cue: VideoCue):
        if active_cue.shader_parameters is None:
            active_cue.shader_parameters = {}

        dmx_color, dmx_layer_alpha = self.get_dmx_rgba(cue.dmxAddress)

        active_cue.shader_parameters["brightness"] = cue.brightness
        active_cue.shader_parameters["contrast"] = cue.contrast
        active_cue.shader_parameters["gamma"] = cue.gamma
        active_cue.shader_parameters["dmxColor"] = dmx_color
        active_cue.shader_parameters["dimmer"] = cue.dimmer
        active_cue.shader_parameters["rotation"] = cue.rotation
        active_cue.shader_parameters["offset"] = self._coerce_offset_tuple(
            (cue.offset.x, cue.offset.y)
        )
        active_cue.shader_parameters["scale"] = (cue.scale, cue.scale)
        active_cue.shader_parameters = self.normalize_shader_parameters(
            active_cue.shader_parameters
        )
        active_cue.dmx_layer_alpha = dmx_layer_alpha
        active_cue.dmx_latched_color = dmx_color
        active_cue.dmx_latched_layer_alpha = dmx_layer_alpha
        active_cue.shader_parameters_original = active_cue.shader_parameters.copy()

    def arm_dmx_startup_hold(self, active_cue: ActiveCue, now: Optional[float] = None) -> None:
        hold_seconds = self.dmx_startup_hold_seconds
        active_cue.dmx_hold_until = 0.0 if hold_seconds <= 0.0 else (time.time() if now is None else now) + hold_seconds

    @staticmethod
    def should_hold_dmx(active_cue: ActiveCue, now: float) -> bool:
        return now < getattr(active_cue, "dmx_hold_until", 0.0)

    def stop(self, cue_id: Optional[str] = None):
        self.activation.stop(cue_id)

    def pause(self, cue_id: str):
        self.activation.pause(cue_id)

    def unpause(self, cue_id: str):
        self.activation.unpause(cue_id)

    def preload(self, cue_id: str, start_time: float):
        self.activation.preload(cue_id, start_time)

    def go(self, cue_id: str = "next", paused: bool = False, start_time: float = 0.0):
        self.activation.go(cue_id, paused, start_time)

    def begin_new_playback(self, cue: CueUnion, paused: bool = False):
        self.activation.begin_new_playback(cue, paused)

    @staticmethod
    def resolve_video_cue_duration(cue: VideoCue) -> Optional[timedelta]:
        return CueActivationManager.resolve_video_cue_duration(cue)

    def handle_stop(
        self,
        match: ActiveCue,
        stop_mode: StopMode,
        fade_type: FadeType,
        fade_out_time: float,
        loop_mode: LoopMode,
        loop_count: int,
    ):
        self.activation.handle_stop(
            match,
            stop_mode,
            fade_type,
            fade_out_time,
            loop_mode,
            loop_count,
        )

    def tick(self) -> None:
        self.runtime.tick()

    def close(self) -> None:
        self.dowser.close()

    def get_status(self):
        status = {
            "status": "Running",
            "Active Cue Count": len(self.active_cues),
            "Active Cues": []
        }

        for active_cue in self.active_cues:
            uniforms = dict(active_cue.shader_parameters or {})
            cue_status = {
                "id": active_cue.cue.qid,
                "Name": active_cue.cue.name,
                "type": active_cue.cue.type,
                "time": active_cue.position(),
                "state": active_cue.state_reported.name,
                "video_state": active_cue.video_data.status.name,
                "uniforms": uniforms,
            }
            cue_status["uniforms"]["alpha"] = active_cue.alpha

            status["Active Cues"].append(cue_status)

        return status

    def resolve_path(self, filename: str) -> str:
        if '\\' in filename:
            filename = filename.replace('\\', '/')
        if os.path.isfile(filename):
            return filename
        else:
            return os.path.join(self.base_path, filename)

    @staticmethod
    def interpolate_dicts(dst: dict[str, Any], old: dict[str, Any], new: dict[str, Any], alpha: float):
        interpolate_shader_dicts(dst, old, new, alpha)

    @staticmethod
    def smooth_step(alpha):
        return shader_smooth_step(alpha)

    @classmethod
    def apply_fade_curve(cls, alpha: float, fade_type: FadeType) -> float:
        return apply_shader_fade_curve(alpha, fade_type)

    @staticmethod
    def shader_params_to_dict(
        shader_params: Optional[list[ShaderParam]],
    ) -> dict[str, float]:
        return shader_params_list_to_dict(shader_params)

    @staticmethod
    def _coerce_offset_tuple(
        value: Any,
        fallback: tuple[float, float] = (0.0, 0.0),
    ) -> tuple[float, float]:
        return coerce_offset_tuple(value, fallback)

    @classmethod
    def _get_reference_offset(
        cls,
        parameters: Optional[dict[str, Any]],
        fallback: tuple[float, float] = (0.0, 0.0),
    ) -> tuple[float, float]:
        return get_reference_offset(parameters, fallback)

    @classmethod
    def normalize_shader_parameters(
        cls,
        parameters: Optional[dict[str, Any]],
        reference_offset: tuple[float, float] = (0.0, 0.0),
    ) -> dict[str, Any]:
        return normalize_shader_parameter_map(parameters, reference_offset)

    def get_dmx_rgb(self, dmx_address: Optional[int]) -> tuple[float, float, float]:
        return get_dmx_rgb_values(self.dmx_state, self.active_dmx_universe, dmx_address)

    def get_dmx_rgba(self, dmx_address: Optional[int]) -> tuple[tuple[float, float, float], float]:
        return get_dmx_rgba_values(self.dmx_state, self.active_dmx_universe, dmx_address)

    def _should_trace_dmx_target(self, active_cue: ActiveCue) -> bool:
        return should_trace_dmx_target(
            active_cue, self.dmx_trace_cues, self.dmx_trace_addresses
        )

    def _print_dmx_trace(
        self,
        active_cue: ActiveCue,
        dmx_color: tuple[float, float, float],
        dmx_layer_alpha: float,
    ) -> None:
        raw = self._get_dmx_raw_values(getattr(active_cue.cue, "dmxAddress", None))
        LOGGER.info("%s", format_dmx_trace(active_cue, dmx_color, dmx_layer_alpha, raw))

    def _get_dmx_raw_values(self, dmx_address: Optional[int]) -> tuple[int, int, int, int] | None:
        return get_raw_dmx_values(self.dmx_state, self.active_dmx_universe, dmx_address)
