from __future__ import annotations

import logging
import time
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from active_cue import ActiveCue
from qplayer_config import DowserCue, LoopMode, ShaderParams, VideoCue

if TYPE_CHECKING:
    from cue_engine import CueEngine


LOGGER = logging.getLogger(__name__)


class CueRuntimeManager:
    def __init__(self, cue_engine: "CueEngine"):
        self.cue_engine = cue_engine

    def tick(self) -> None:
        cue_engine = self.cue_engine
        now = time.time()
        print_dmx_debug = (now - cue_engine._last_dmx_debug_time) >= 1.0
        cue_engine._dmx_trace_counter += 1
        should_trace_dmx = (
            bool(cue_engine.dmx_trace_cues or cue_engine.dmx_trace_addresses)
            and (cue_engine._dmx_trace_counter % cue_engine.dmx_trace_every) == 0
        )

        for active_cue in cue_engine.active_cues:
            if self._should_skip_until_video_playback_starts(active_cue):
                continue

            if not active_cue.paused:
                self._update_cue_timing(active_cue, now)

            if isinstance(active_cue.cue, ShaderParams):
                self._update_shader_params_cue(active_cue)
            elif isinstance(active_cue.cue, VideoCue):
                self._update_video_cue_dmx(
                    active_cue,
                    now,
                    print_dmx_debug,
                    should_trace_dmx,
                )
            elif isinstance(active_cue.cue, DowserCue):
                self._update_dowser_cue(active_cue)

        if print_dmx_debug:
            cue_engine._last_dmx_debug_time = now

        if cue_engine.callback:
            cue_engine.callback(cue_engine.active_cues)

    @staticmethod
    def _should_skip_until_video_playback_starts(active_cue: ActiveCue) -> bool:
        if isinstance(active_cue.cue, VideoCue) and not active_cue.playback_clock_started:
            active_cue.alpha = 0.0
            return True
        return False

    def _update_cue_timing(self, active_cue: ActiveCue, now: float) -> None:
        runtime = now - active_cue.cue_start_time
        self._update_fade_in(active_cue, runtime)

        duration = self._resolve_active_cue_duration(active_cue)
        if self._should_loop(active_cue):
            self._update_looping_cue(active_cue, now, runtime, duration)
        else:
            self._update_non_looping_cue(active_cue, runtime, duration)

    def _update_fade_in(self, active_cue: ActiveCue, runtime: float) -> None:
        if active_cue.media_fadeIn > 0.0:
            active_cue.alpha = runtime / active_cue.media_fadeIn
            if active_cue.alpha > 1.0:
                active_cue.alpha = 1.0
                self._apply_stomp_if_needed(active_cue)
            return

        active_cue.alpha = 1.0
        self._apply_stomp_if_needed(active_cue)

    def _apply_stomp_if_needed(self, active_cue: ActiveCue) -> None:
        if not active_cue.media_stompsOthers:
            return

        active_cue.media_stompsOthers = False
        for stomped in self.cue_engine.active_cues:
            if stomped != active_cue:
                stomped.complete = True

    @staticmethod
    def _should_loop(active_cue: ActiveCue) -> bool:
        return not active_cue.endLoop and (
            active_cue.media_loopMode == LoopMode.LoopedInfinite
            or (
                active_cue.media_loopMode == LoopMode.Looped
                and active_cue.media_loopCount > (active_cue.loop_counter + 1)
            )
        )

    def _resolve_active_cue_duration(self, active_cue: ActiveCue) -> float:
        duration = active_cue.media_duration.total_seconds()

        if (
            duration == 0
            and active_cue.video_data
            and active_cue.video_data.video_stream
            and active_cue.video_data.video_stream.duration is not None
            and active_cue.video_data.video_stream.time_base is not None
        ):
            duration = float(
                active_cue.video_data.video_stream.duration
                * active_cue.video_data.video_stream.time_base
            )
            active_cue.media_duration = timedelta(seconds=duration)

        if (
            not active_cue.endLoop
            and isinstance(active_cue.cue, VideoCue)
            and active_cue.video_data
            and active_cue.video_data.still
            and active_cue.video_data.video_stream is None
            and (
                active_cue.cue.duration is None
                or active_cue.cue.duration.total_seconds() == 0
            )
        ):
            return 10000000

        if active_cue.media_loopMode == LoopMode.HoldLastFrame:
            return 10000000

        return duration

    @staticmethod
    def _update_looping_cue(
        active_cue: ActiveCue,
        now: float,
        runtime: float,
        duration: float,
    ) -> None:
        if duration > runtime:
            return

        active_cue.loop_counter += 1
        active_cue.cue_start_time = now
        active_cue.media_fadeIn = 0
        active_cue.video_data.seek_start()

    @staticmethod
    def _update_non_looping_cue(
        active_cue: ActiveCue,
        runtime: float,
        duration: float,
    ) -> None:
        if duration <= 0.0:
            return

        fade_start_time = duration - active_cue.media_fadeOut
        if runtime < fade_start_time:
            return

        if active_cue.media_fadeOut > 0.0:
            active_cue.alpha = 1.0 - (
                (runtime - fade_start_time) / active_cue.media_fadeOut
            )
            if active_cue.alpha < 0.0:
                active_cue.alpha = 0.0
                active_cue.complete = True
            return

        active_cue.alpha = 0.0
        active_cue.complete = True

    def _update_shader_params_cue(self, active_cue: ActiveCue) -> None:
        if active_cue.cue.videoQid == "post":
            self._update_post_shader_params_cue(active_cue)
            return

        match = next(
            (cue for cue in self.cue_engine.active_cues if cue.qid == active_cue.cue.videoQid),
            None,
        )
        if not match:
            if self.cue_engine.profile_enabled:
                LOGGER.info(
                    f"[ShaderParamsCue] Missing target qid={active_cue.cue.videoQid} "
                    f"for cue={active_cue.qid}; completing."
                )
            active_cue.complete = True
            return

        alpha = self.cue_engine.apply_fade_curve(
            active_cue.alpha, active_cue.cue.fadeType
        )

        if not active_cue.shader_parameters:
            if match.shader_parameters:
                active_cue.shader_parameters = match.shader_parameters.copy()
            else:
                active_cue.shader_parameters = {}

        if active_cue.cue.shaderParameters:
            active_cue.shader_parameters = self.cue_engine.normalize_shader_parameters(
                active_cue.shader_parameters,
                self.cue_engine._get_reference_offset(match.shader_parameters),
            )
            old = match.shader_parameters_original
            new = active_cue.shader_parameters
            self.cue_engine.interpolate_dicts(match.shader_parameters, old, new, alpha)
            self._update_shader_params_layer_alpha(active_cue, match, new, alpha)

            if self.cue_engine.profile_enabled:
                target_offset = None
                if match.shader_parameters:
                    target_offset = match.shader_parameters.get("offset")
                LOGGER.info(
                    f"[ShaderParamsCue] Apply qid={active_cue.qid} "
                    f"target={active_cue.cue.videoQid} alpha={alpha:.3f} "
                    f"params={active_cue.shader_parameters} targetOffset={target_offset}"
                )

        if alpha == 1.0:
            if self.cue_engine.profile_enabled:
                LOGGER.info(
                    f"[ShaderParamsCue] Complete qid={active_cue.qid} "
                    f"target={active_cue.cue.videoQid}"
                )
            active_cue.complete = True

    def _update_post_shader_params_cue(self, active_cue: ActiveCue) -> None:
        alpha = self.cue_engine.apply_fade_curve(
            active_cue.alpha,
            active_cue.cue.fadeType,
        )

        old = active_cue.shader_parameters_original or {}
        new = active_cue.shader_parameters or {}
        blended: dict[str, Any] = {}
        for key, new_value in new.items():
            old_value = old.get(key, new_value)
            if isinstance(new_value, (int, float)) and isinstance(
                old_value, (int, float)
            ):
                blended[key] = (1 - alpha) * old_value + alpha * new_value
            else:
                blended[key] = new_value

        self.cue_engine.renderer.set_post_parameters(blended)

        if self.cue_engine.profile_enabled:
            LOGGER.info(
                f"[ShaderParamsCue] Apply qid={active_cue.qid} target=post "
                f"alpha={alpha:.3f} blended={blended}"
            )

        if alpha == 1.0:
            if self.cue_engine.profile_enabled:
                LOGGER.info(
                    f"[ShaderParamsCue] Complete qid={active_cue.qid} target=post"
                )
            active_cue.complete = True

    @staticmethod
    def _update_shader_params_layer_alpha(
        active_cue: ActiveCue,
        match: ActiveCue,
        new_parameters: dict[str, Any],
        alpha: float,
    ) -> None:
        layer_alpha_value = None
        if "layerAlpha" in new_parameters:
            layer_alpha_value = new_parameters["layerAlpha"]
        elif "alpha" in new_parameters:
            layer_alpha_value = new_parameters["alpha"]

        if layer_alpha_value is None:
            return

        if active_cue.shader_parameters_original is None:
            active_cue.shader_parameters_original = {}
        if "layerAlpha" not in active_cue.shader_parameters_original:
            active_cue.shader_parameters_original["layerAlpha"] = match.layer_alpha
        start_alpha = active_cue.shader_parameters_original["layerAlpha"]
        match.layer_alpha = (1.0 - alpha) * start_alpha + alpha * layer_alpha_value

    def _update_video_cue_dmx(
        self,
        active_cue: ActiveCue,
        now: float,
        print_dmx_debug: bool,
        should_trace_dmx: bool,
    ) -> None:
        dmx_color, dmx_layer_alpha = self.cue_engine.get_dmx_rgba(
            active_cue.cue.dmxAddress
        )
        if self.cue_engine.should_hold_dmx(active_cue, now):
            dmx_color = active_cue.dmx_latched_color
            dmx_layer_alpha = active_cue.dmx_latched_layer_alpha
        else:
            active_cue.dmx_latched_color = dmx_color
            active_cue.dmx_latched_layer_alpha = dmx_layer_alpha

        if active_cue.shader_parameters is None:
            active_cue.shader_parameters = {}
        active_cue.shader_parameters["dmxColor"] = dmx_color
        active_cue.dmx_layer_alpha = dmx_layer_alpha

        if self.cue_engine.profile_enabled and print_dmx_debug and active_cue.cue.dmxAddress:
            LOGGER.info(
                f"[DMX] cue={active_cue.qid} addr={active_cue.cue.dmxAddress} "
                f"rgb=({dmx_color[0]:.3f}, {dmx_color[1]:.3f}, {dmx_color[2]:.3f}) "
                f"layerAlpha={dmx_layer_alpha:.3f}"
            )
        if should_trace_dmx and self.cue_engine._should_trace_dmx_target(active_cue):
            self.cue_engine._print_dmx_trace(active_cue, dmx_color, dmx_layer_alpha)

    def _update_dowser_cue(self, active_cue: ActiveCue) -> None:
        if active_cue.complete:
            return

        if getattr(active_cue, "_dowser_command_sent", False):
            return

        cue = active_cue.cue
        if cue.port:
            self.cue_engine.dowser.set_port(cue.port)

        should_home = bool(cue.home)
        if cue.angle is not None and cue.angle < 0:
            should_home = True

        if should_home:
            result = self.cue_engine.dowser.send_home()
            if result.ok:
                LOGGER.info("[DowserCue] qid=%s home success: %s", active_cue.qid, result.response)
            else:
                LOGGER.warning("[DowserCue] qid=%s home failed: %s", active_cue.qid, result.response)
        else:
            angle_percent = 0.0 if cue.angle is None else float(cue.angle)
            result = self.cue_engine.dowser.send_angle_percent(angle_percent)
            if result.ok:
                LOGGER.info(
                    "[DowserCue] qid=%s angle_percent=%.2f success: %s",
                    active_cue.qid,
                    angle_percent,
                    result.response,
                )
            else:
                LOGGER.warning(
                    "[DowserCue] qid=%s angle_percent=%.2f failed: %s",
                    active_cue.qid,
                    angle_percent,
                    result.response,
                )

        active_cue._dowser_command_sent = True
        active_cue.alpha = 1.0
        active_cue.complete = True
