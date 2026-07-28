from __future__ import annotations

import logging
import time
from datetime import timedelta
from typing import TYPE_CHECKING, Optional

from active_cue import ActiveCue, CueStatus
from qplayer_config import (
    CueUnion,
    DowserCue,
    FadeType,
    LoopMode,
    ShaderParams,
    StopCue,
    StopMode,
    VideoCue,
    VideoFraming,
)

if TYPE_CHECKING:
    from cue_engine import CueEngine


LOGGER = logging.getLogger(__name__)


class CueActivationManager:
    def __init__(self, cue_engine: "CueEngine"):
        self.cue_engine = cue_engine

    def stop(self, cue_id: Optional[str] = None) -> None:
        if cue_id is None:
            for cue in self.cue_engine.active_cues:
                cue.complete = True
            return

        match = self._find_active_cue(str(cue_id))
        if match:
            self.handle_stop(
                match,
                StopMode.Immediate,
                match.media_fadeType,
                match.media_fadeOut,
                LoopMode.OneShot,
                1,
            )

    def pause(self, cue_id: str) -> None:
        match = self._find_active_cue(cue_id)
        if match:
            match.pause()

    def unpause(self, cue_id: str) -> None:
        match = self._find_active_cue(cue_id)
        if match:
            match.unpause()

    def preload(self, cue_id: str, start_time: float) -> None:
        cue_id = str(cue_id)
        match = self._find_active_cue(cue_id)
        if not match:
            self.go(cue_id, True, start_time)

    def go(self, cue_id: str = "next", paused: bool = False, start_time: float = 0.0) -> None:
        del start_time

        cue_engine = self.cue_engine
        cue_id = str(cue_id)
        if cue_id == "next":
            if not cue_engine.qid_list:
                return
            cue_engine.last_cue = (cue_engine.last_cue + 1) % len(cue_engine.qid_list)
            cue_id = cue_engine.qid_list[cue_engine.last_cue]

        cue = cue_engine.cues.get(cue_id)
        if not cue:
            return

        cue_engine.last_cue = next(
            (index for index, qid in enumerate(cue_engine.qid_list) if qid == cue_id),
            -1,
        )

        match = self._find_active_cue(cue_id)
        if match:
            if match.paused:
                self.unpause(cue_id)
            else:
                self._restart_existing_playback(match, cue, paused)
            return

        if isinstance(cue, (VideoCue, VideoFraming, ShaderParams, DowserCue)):
            self.begin_new_playback(cue, paused=paused)
            return

        if isinstance(cue, StopCue):
            stop_qids = set(cue.stopQids)
            for active_cue in cue_engine.active_cues:
                if active_cue.qid not in stop_qids:
                    continue
                self.handle_stop(
                    active_cue,
                    cue.stopMode,
                    cue.fadeType,
                    cue.fadeOutTime,
                    cue.loopMode,
                    cue.loopCount,
                )

    def begin_new_playback(self, cue: CueUnion, paused: bool = False) -> None:
        cue_engine = self.cue_engine
        active_cue = ActiveCue(cue)
        active_cue.cue_order = cue_engine.qid_order.get(str(cue.qid), 0)
        active_cue.video_data.seek_start_seconds = getattr(
            cue, "startTime", timedelta(0)
        ).total_seconds()

        self._initialize_active_cue(active_cue, cue, paused)

        if isinstance(cue, VideoCue):
            self._start_new_video_cue(active_cue, cue)
        elif isinstance(cue, ShaderParams):
            self._start_new_shader_params_cue(active_cue, cue)
        elif isinstance(cue, DowserCue):
            self._start_new_dowser_cue(active_cue)

        cue_engine.add_active_cue(active_cue)

    @staticmethod
    def resolve_video_cue_duration(cue: VideoCue) -> Optional[timedelta]:
        if cue.playbackDuration is not None:
            return cue.playbackDuration
        return cue.duration

    def handle_stop(
        self,
        match: ActiveCue,
        stop_mode: StopMode,
        fade_type: FadeType,
        fade_out_time: float,
        loop_mode: LoopMode,
        loop_count: int,
    ) -> None:
        if stop_mode == StopMode.Immediate:
            if fade_out_time == 0.0:
                match.complete = True
            else:
                match.endLoop = True
                match.media_duration = timedelta(seconds=fade_out_time)
                match.media_fadeIn = 0.0
                match.media_fadeOut = fade_out_time
                match.media_fadeType = fade_type
                match.media_loopMode = loop_mode
                match.media_loopCount = loop_count
                match.cue_start_time = time.time()
        else:
            match.endLoop = True
            match.media_loopMode = LoopMode.OneShot
            if match.media_duration == 0:
                match.media_duration = timedelta(seconds=fade_out_time)
                match.cue_start_time = time.time()

    def _find_active_cue(self, cue_id: str) -> Optional[ActiveCue]:
        return next((cue for cue in self.cue_engine.active_cues if cue.qid == cue_id), None)

    def _restart_existing_playback(
        self,
        match: ActiveCue,
        cue: CueUnion,
        paused: bool,
    ) -> None:
        match.media_loopMode = cue.loopMode
        match.media_loopCount = cue.loopCount

        if isinstance(cue, VideoCue):
            self._restart_existing_video_cue(match, cue)
        elif isinstance(cue, VideoFraming):
            self._restart_existing_framing_cue(match, cue, paused)
        elif isinstance(cue, ShaderParams):
            self._restart_existing_shader_params_cue(match, cue, paused)
        elif isinstance(cue, DowserCue):
            self._restart_existing_dowser_cue(match, paused)

        match.loop_counter = 0
        match.state_reported = CueStatus.EMPTY

    def _restart_existing_video_cue(self, match: ActiveCue, cue: VideoCue) -> None:
        cue_engine = self.cue_engine

        match.video_data.seek_start_seconds = (
            cue.startTime.total_seconds() if cue.startTime else 0
        )
        match.video_data.seek_start()
        match.alpha_video_data.seek_start()

        match.cue_start_time = time.time()
        match.playback_clock_started = False
        match.alpha = 0.0
        match.layer_alpha = 1.0
        match.dmx_layer_alpha = 1.0

        match.media_startTime = cue.startTime or timedelta()
        match.media_duration = self.resolve_video_cue_duration(cue) or timedelta()
        match.media_volume = cue.volume or 1
        match.media_fadeIn = cue.fadeIn or 0
        match.media_fadeOut = cue.fadeOut or 0
        match.media_fadeType = cue.fadeType or FadeType.Linear
        match.media_stompsOthers = cue.stompsOthers

        match.shader_parameters = cue_engine.normalize_shader_parameters(
            cue_engine.shader_params_to_dict(cue.shaderParameters)
        )
        cue_engine.apply_initial_video_shader_parameters(match, cue)
        cue_engine.arm_dmx_startup_hold(match, match.cue_start_time)

    @staticmethod
    def _restart_existing_framing_cue(
        match: ActiveCue,
        cue: VideoFraming,
        paused: bool,
    ) -> None:
        match.cue_start_time = time.time()
        match.alpha = 0.0
        match.complete = False
        match.endLoop = False
        match.paused = paused
        match.pause_time = match.cue_start_time
        match.media_fadeIn = cue.fadeIn
        match.media_fadeType = cue.fadeType

    def _restart_existing_shader_params_cue(
        self,
        match: ActiveCue,
        cue: ShaderParams,
        paused: bool,
    ) -> None:
        cue_engine = self.cue_engine

        match.cue_start_time = time.time()
        match.alpha = 0.0
        match.complete = False
        match.endLoop = False
        match.paused = paused
        match.pause_time = match.cue_start_time
        match.media_fadeIn = cue.fadeIn
        match.media_fadeType = cue.fadeType

        target = self._find_active_cue(cue.videoQid)
        match.shader_parameters = cue_engine.normalize_shader_parameters(
            cue_engine.shader_params_to_dict(cue.shaderParameters),
            cue_engine._get_reference_offset(target.shader_parameters if target else None),
        )
        if cue.videoQid == "post":
            old = cue_engine.renderer.get_post_parameters()
            match.shader_parameters_original = {
                key: old.get(key, value)
                for key, value in match.shader_parameters.items()
            }
        elif target and target.shader_parameters:
            match.shader_parameters_original = target.shader_parameters.copy()
        else:
            match.shader_parameters_original = match.shader_parameters.copy()

    def _initialize_active_cue(
        self,
        active_cue: ActiveCue,
        cue: CueUnion,
        paused: bool,
    ) -> None:
        cue_engine = self.cue_engine

        active_cue.media_startTime = getattr(
            cue, "startTime", active_cue.media_startTime
        )
        if isinstance(cue, VideoCue):
            active_cue.media_duration = (
                self.resolve_video_cue_duration(cue) or active_cue.media_duration
            )
        else:
            active_cue.media_duration = getattr(
                cue, "duration", active_cue.media_duration
            )

        active_cue.media_volume = getattr(cue, "volume", 0)
        active_cue.media_fadeIn = getattr(cue, "fadeIn", 0)
        active_cue.media_fadeOut = getattr(cue, "fadeOut", 0)
        active_cue.media_fadeType = getattr(cue, "fadeType", FadeType.Linear)
        active_cue.media_loopMode = cue.loopMode
        active_cue.media_loopCount = cue.loopCount
        active_cue.media_stompsOthers = getattr(cue, "stompsOthers", False)

        active_cue.paused = paused
        active_cue.pause_time = active_cue.cue_start_time
        active_cue.shader_parameters = cue_engine.normalize_shader_parameters(
            cue_engine.shader_params_to_dict(getattr(cue, "shaderParameters", []))
        )
        active_cue.shader_parameters_original = active_cue.shader_parameters.copy()

    def _start_new_video_cue(self, active_cue: ActiveCue, cue: VideoCue) -> None:
        cue_engine = self.cue_engine

        active_cue.playback_clock_started = False
        cue_engine.apply_initial_video_shader_parameters(active_cue, cue)
        cue_engine.arm_dmx_startup_hold(active_cue, active_cue.cue_start_time)

        cue_engine.video_handler.load_video_async(
            cue_engine.resolve_path(cue.path),
            active_cue.video_data,
        )
        if cue.alphaPath:
            cue_engine.video_handler.load_video_async(
                cue_engine.resolve_path(cue.alphaPath),
                active_cue.alpha_video_data,
            )

    def _start_new_shader_params_cue(
        self,
        active_cue: ActiveCue,
        cue: ShaderParams,
    ) -> None:
        cue_engine = self.cue_engine

        if cue.videoQid == "post":
            old = cue_engine.renderer.get_post_parameters()
            active_cue.shader_parameters_original = {
                key: old.get(key, value)
                for key, value in active_cue.shader_parameters.items()
            }
            if cue_engine.profile_enabled:
                LOGGER.info(
                    f"[ShaderParamsCue] Started qid={active_cue.qid} target=post "
                    f"fadeIn={active_cue.media_fadeIn} params={active_cue.shader_parameters}"
                )
        elif cue_engine.profile_enabled:
            LOGGER.info(
                f"[ShaderParamsCue] Started qid={active_cue.qid} target={cue.videoQid} "
                f"fadeIn={active_cue.media_fadeIn} params={active_cue.shader_parameters}"
            )

    @staticmethod
    def _start_new_dowser_cue(active_cue: ActiveCue) -> None:
        active_cue.playback_clock_started = True
        active_cue.alpha = 1.0
        active_cue.complete = False
        active_cue.endLoop = True

    @staticmethod
    def _restart_existing_dowser_cue(
        match: ActiveCue,
        paused: bool,
    ) -> None:
        match.cue_start_time = time.time()
        match.alpha = 1.0
        match.complete = False
        match.endLoop = True
        match.paused = paused
        match.pause_time = match.cue_start_time
