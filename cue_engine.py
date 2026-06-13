from __future__ import annotations

import os
import os.path
import time
from enum import IntEnum
import re
import numpy as np
import numpy.typing as npt

import pygame

from qplayer_config import *
# from renderer import Renderer
from video_handler import VideoHandler, VideoData, VideoStatus

CUE_EVENT = pygame.USEREVENT + 3


class CueStatus(IntEnum):
    COMPLETE = 0
    LOADED = 1
    RUNNING = 2
    LOOPING = 3
    PAUSED = 4
    EMPTY = -1


class ActiveCue:
    def __init__(self, cue: CueUnion):
        self.cue = cue
        self.alpha = 0.0
        self.layer_alpha = 1.0
        self.dmx_layer_alpha = 1.0
        self.dimmer = 1.0
        self.qid = str(cue.qid)
        self.cue_order = 0
        self.cue_start_time = time.time()
        if isinstance(cue, VideoCue):
            self.z_index = cue.zIndex
        else:
            self.z_index = 0

        self.video_data = VideoData()
        self.alpha_video_data = VideoData()
        self.media_startTime = timedelta()
        self.media_duration = timedelta()
        self.media_volume = 0.0
        self.media_fadeIn = 0.0
        self.media_fadeOut = 0.0
        self.media_fadeType = FadeType.Linear
        self.media_loopMode = LoopMode.OneShot
        self.media_stompsOthers = False
        self.media_loopCount = 0
        self.loop_counter = 0
        self.endLoop = False
        self.complete = False
        self.paused = False
        self.pause_time: float = 0
        self.state_reported: Optional[CueStatus] = CueStatus.EMPTY
        self.shader_parameters: Optional[dict[str, float]] = None
        self.shader_parameters_original: Optional[dict[str, float]] = None
        self.playback_clock_started = not isinstance(cue, VideoCue)
        self.dmx_hold_until: float = 0.0
        self.dmx_latched_color: tuple[float, float, float] = (1.0, 1.0, 1.0)
        self.dmx_latched_layer_alpha: float = 1.0

    def pause(self):
        self.paused = True
        self.pause_time = time.time()

    def unpause(self):
        pause_time = time.time() - self.pause_time
        self.cue_start_time += pause_time
        self.paused = False

    def start_playback_clock(self, now: Optional[float] = None):
        if self.playback_clock_started:
            return

        start_time = time.time() if now is None else now
        if self.paused:
            self.pause_time = start_time
        self.playback_clock_started = True

    def position(self):
        if (
            self.video_data.status == VideoStatus.READY
            and self.video_data.current_frame is not None
        ):
            if self.video_data.still:
                elapsed = time.time() - self.cue_start_time
                if self.paused:
                    elapsed = self.pause_time - self.cue_start_time

                if elapsed < self.media_fadeIn:
                    return elapsed
                else:
                    return self.media_fadeIn
            else:
                pts = self.video_data.current_frame.pts
                time_base = self.video_data.current_frame.time_base
                if pts is not None and time_base is not None:
                    return float(pts * time_base)

        return 0.0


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
        self.clock = pygame.time.Clock()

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
        self.dmx_startup_hold_seconds = max(
            0.0, float(os.environ.get("PYPLAY_DMX_STARTUP_HOLD", "0.15"))
        )
        self.base_path = base_path
        self.profile_enabled = profile_enabled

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
                    except Exception as ex:
                        print(f"Error while loading custom shader: {ex}")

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

    def register_callback(self, callback):
        self.callback = callback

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
            except Exception:
                pass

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
        if cue_id is None:
            for cue in self.active_cues:
                cue.complete = True
            return

        match = next((q for q in self.active_cues if q.qid == cue_id), None)
        if match:
            self.handle_stop(
                match,
                StopMode.Immediate,
                match.media_fadeType,
                match.media_fadeOut,
                LoopMode.OneShot,
                1,
            )

    def pause(self, cue_id: str):
        match = next((q for q in self.active_cues if q.qid == cue_id), None)
        if match:
            match.pause()

    def unpause(self, cue_id: str):
        match = next((q for q in self.active_cues if q.qid == cue_id), None)
        if match:
            match.unpause()

    def preload(self, cue_id: str, start_time: float):
        cue_id = str(cue_id)
        match = next((q for q in self.active_cues if q.qid == cue_id), None)
        if not match:
            self.go(cue_id, True, start_time)
        pass

    def go(self, cue_id: str = "next", paused: bool = False, start_time: float = 0.0):
        cue_id = str(cue_id)
        if cue_id == "next":
            if not self.qid_list:
                return
            self.last_cue = (self.last_cue + 1) % len(self.qid_list)
            cue_id = self.qid_list[self.last_cue]

        cue = self.cues.get(cue_id)
        if not cue:
            return

        self.last_cue = next(
            (i for i, qid in enumerate(self.qid_list) if qid == cue_id), -1
        )

        match = next((q for q in self.active_cues if q.qid == cue_id), None)

        if match:
            if match.paused:
                self.unpause(cue_id)
            else:
                # handle already running cue
                # if not isinstance(cue, VideoCueUnion):
                #     return

                match.media_loopMode = cue.loopMode
                match.media_loopCount = cue.loopCount

                if isinstance(cue, VideoCue):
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

                    match.shader_parameters = self.normalize_shader_parameters(
                        self.shader_params_to_dict(cue.shaderParameters)
                    )
                    self.apply_initial_video_shader_parameters(match, cue)
                    self.arm_dmx_startup_hold(match, match.cue_start_time)
                elif isinstance(cue, VideoFraming):
                    match.cue_start_time = time.time()
                    match.alpha = 0.0
                    match.complete = False
                    match.endLoop = False
                    match.paused = paused
                    match.pause_time = match.cue_start_time
                    match.media_fadeIn = cue.fadeIn
                    match.media_fadeType = cue.fadeType
                elif isinstance(cue, ShaderParams):
                    match.cue_start_time = time.time()
                    match.alpha = 0.0
                    match.complete = False
                    match.endLoop = False
                    match.paused = paused
                    match.pause_time = match.cue_start_time
                    match.media_fadeIn = cue.fadeIn
                    match.media_fadeType = cue.fadeType
                    target = next(
                        (q for q in self.active_cues if q.qid == cue.videoQid),
                        None,
                    )
                    match.shader_parameters = self.normalize_shader_parameters(
                        self.shader_params_to_dict(cue.shaderParameters),
                        self._get_reference_offset(target.shader_parameters if target else None),
                    )
                    if cue.videoQid == "post":
                        old = self.renderer.get_post_parameters()
                        match.shader_parameters_original = {
                            key: old.get(key, value)
                            for key, value in match.shader_parameters.items()
                        }
                    else:
                        if target and target.shader_parameters:
                            match.shader_parameters_original = target.shader_parameters.copy()
                        else:
                            match.shader_parameters_original = match.shader_parameters.copy()

                match.loop_counter = 0
                match.state_reported = 0

        else:
            if (
                isinstance(cue, VideoCue)
                or isinstance(cue, VideoFraming)
                or isinstance(cue, ShaderParams)
            ):
                self.begin_new_playback(cue, paused=paused)

            elif isinstance(cue, StopCue):
                stop_qids = set(cue.stopQids)
                for match in self.active_cues:
                    if match.qid not in stop_qids:
                        continue
                    self.handle_stop(
                        match,
                        cue.stopMode,
                        cue.fadeType,
                        cue.fadeOutTime,
                        cue.loopMode,
                        cue.loopCount,
                    )

    def begin_new_playback(self, cue: CueUnion, paused: bool = False):
        active_cue = ActiveCue(cue)
        active_cue.cue_order = self.qid_order.get(str(cue.qid), 0)
        active_cue.video_data.seek_start_seconds = getattr(
            cue, "startTime", timedelta(0)
        ).total_seconds()

        # Local copies can be manipulated by events.
        active_cue.media_startTime = getattr(
            cue, "startTime", active_cue.media_startTime
        )
        if isinstance(cue, VideoCue):
            active_cue.media_duration = self.resolve_video_cue_duration(cue) or active_cue.media_duration
        else:
            active_cue.media_duration = getattr(cue, "duration", active_cue.media_duration)

        active_cue.media_volume = getattr(cue, "volume", 0)
        active_cue.media_fadeIn = getattr(cue, "fadeIn", 0)
        active_cue.media_fadeOut = getattr(cue, "fadeOut", 0)
        active_cue.media_fadeType = getattr(cue, "fadeType", FadeType.Linear)
        active_cue.media_loopMode = cue.loopMode
        active_cue.media_loopCount = cue.loopCount
        active_cue.media_stompsOthers = getattr(cue, "stompsOthers", False)

        active_cue.paused = paused
        active_cue.pause_time = active_cue.cue_start_time
        active_cue.shader_parameters = self.normalize_shader_parameters(
            self.shader_params_to_dict(getattr(cue, "shaderParameters", []))
        )
        active_cue.shader_parameters_original = active_cue.shader_parameters.copy()

        if isinstance(cue, VideoCue):
            active_cue.playback_clock_started = False
            self.apply_initial_video_shader_parameters(active_cue, cue)
            self.arm_dmx_startup_hold(active_cue, active_cue.cue_start_time)

            self.video_handler.load_video_async(self.resolve_path(cue.path), active_cue.video_data)
            if cue.alphaPath:
                self.video_handler.load_video_async(
                    self.resolve_path(cue.alphaPath), active_cue.alpha_video_data
                )
        elif isinstance(cue, ShaderParams):
            if cue.videoQid == "post":
                old = self.renderer.get_post_parameters()
                active_cue.shader_parameters_original = {
                    key: old.get(key, value)
                    for key, value in active_cue.shader_parameters.items()
                }
                if self.profile_enabled:
                    print(
                        f"[ShaderParamsCue] Started qid={active_cue.qid} target=post "
                        f"fadeIn={active_cue.media_fadeIn} params={active_cue.shader_parameters}"
                    )
            else:
                if self.profile_enabled:
                    print(
                        f"[ShaderParamsCue] Started qid={active_cue.qid} target={cue.videoQid} "
                        f"fadeIn={active_cue.media_fadeIn} params={active_cue.shader_parameters}"
                    )

        pygame.event.post(pygame.event.Event(CUE_EVENT, data=active_cue))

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
    ):
        if stop_mode == StopMode.Immediate:
            if fade_out_time == 0.0:
                match.complete = True
            else:
                # Make this a one shot fading cue starting now.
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

    def tick(self) -> None:
        now = time.time()
        print_dmx_debug = (now - self._last_dmx_debug_time) >= 1.0
        self._dmx_trace_counter += 1
        should_trace_dmx = (
            bool(self.dmx_trace_cues or self.dmx_trace_addresses)
            and (self._dmx_trace_counter % self.dmx_trace_every) == 0
        )

        for active_cue in self.active_cues:
            if isinstance(active_cue.cue, VideoCue) and not active_cue.playback_clock_started:
                active_cue.alpha = 0.0
                continue

            if not active_cue.paused:
                runtime: float = now - active_cue.cue_start_time
                if active_cue.media_fadeIn > 0.0:
                    active_cue.alpha = runtime / active_cue.media_fadeIn
                    if active_cue.alpha > 1.0:
                        active_cue.alpha = 1.0
                        if active_cue.media_stompsOthers:
                            active_cue.media_stompsOthers = False
                            for stomped in self.active_cues:
                                if stomped != active_cue:
                                    stomped.complete = True

                else:
                    active_cue.alpha = 1.0
                    if active_cue.media_stompsOthers:
                        active_cue.media_stompsOthers = False
                        for stomped in self.active_cues:
                            if stomped != active_cue:
                                stomped.complete = True

                # How long is the video?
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

                # Still-image VideoCues with no explicit cue duration should persist until stopped.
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
                    duration = 10000000

                if active_cue.media_loopMode == LoopMode.HoldLastFrame:
                    duration = 10000000                  # If hold last frame, pretend video is very long
                if active_cue.media_loopMode == LoopMode.HoldLastFrame:
                    duration = 10000000                  # If hold last frame, pretend video is very long

                # Check if we are looping
                if (
                    not active_cue.endLoop and
                    (
                        active_cue.media_loopMode == LoopMode.LoopedInfinite or  # looping forever?
                        (
                            active_cue.media_loopMode == LoopMode.Looped and     # Within loop limit?
                            active_cue.media_loopCount > (active_cue.loop_counter + 1)
                        )
                    )
                ):
                    # Looping
                    if duration <= runtime:
                        active_cue.loop_counter += 1
                        active_cue.cue_start_time = now
                        active_cue.media_fadeIn = 0
                        active_cue.video_data.seek_start()
                else:  # Not looping
                    if duration > 0.0:
                        fade_start_time = duration - active_cue.media_fadeOut
                        if runtime >= fade_start_time:
                            if active_cue.media_fadeOut > 0.0:
                                active_cue.alpha = 1.0 - (
                                    (runtime - fade_start_time) / active_cue.media_fadeOut
                                )
                                if active_cue.alpha < 0.0:
                                    active_cue.alpha = 0.0
                                    active_cue.complete = True
                            else:
                                active_cue.alpha = 0.0
                                active_cue.complete = True

            if isinstance(active_cue.cue, ShaderParams):
                if active_cue.cue.videoQid == "post":
                    alpha = self.apply_fade_curve(
                        active_cue.alpha, active_cue.cue.fadeType
                    )

                    old = active_cue.shader_parameters_original or {}
                    new = active_cue.shader_parameters or {}
                    blended = {}
                    for key, new_val in new.items():
                        old_val = old.get(key, new_val)
                        if isinstance(new_val, (int, float)) and isinstance(
                            old_val, (int, float)
                        ):
                            blended[key] = (1 - alpha) * old_val + alpha * new_val
                        else:
                            blended[key] = new_val

                    self.renderer.set_post_parameters(blended)
                    
                    if self.profile_enabled:
                        print(
                            f"[ShaderParamsCue] Apply qid={active_cue.qid} target=post "
                            f"alpha={alpha:.3f} blended={blended}"
                        )

                    if alpha == 1.0:
                        if self.profile_enabled:
                            print(
                                f"[ShaderParamsCue] Complete qid={active_cue.qid} target=post"
                            )
                        active_cue.complete = True
                    continue

                match = next(
                    (q for q in self.active_cues if q.qid == active_cue.cue.videoQid),
                    None,
                )
                if match:
                    alpha = self.apply_fade_curve(
                        active_cue.alpha, active_cue.cue.fadeType
                    )

                    if not active_cue.shader_parameters:
                        # Make a copy of the current values
                        if match.shader_parameters:
                            active_cue.shader_parameters = (
                                match.shader_parameters.copy()
                            )
                        else:
                            active_cue.shader_parameters = {}

                    if active_cue.cue.shaderParameters:
                        active_cue.shader_parameters = self.normalize_shader_parameters(
                            active_cue.shader_parameters,
                            self._get_reference_offset(match.shader_parameters),
                        )
                        old = match.shader_parameters_original
                        new = active_cue.shader_parameters
                        self.interpolate_dicts(match.shader_parameters, old, new, alpha)

                        # ShaderParams layerAlpha is a separate layer-opacity multiplier,
                        # not the cue's internal fade timer alpha. Keep "alpha" as an alias.
                        layer_alpha_value = None
                        if "layerAlpha" in new:
                            layer_alpha_value = new["layerAlpha"]
                        elif "alpha" in new:
                            layer_alpha_value = new["alpha"]

                        if layer_alpha_value is not None:
                            if active_cue.shader_parameters_original is None:
                                active_cue.shader_parameters_original = {}
                            if "layerAlpha" not in active_cue.shader_parameters_original:
                                active_cue.shader_parameters_original["layerAlpha"] = match.layer_alpha
                            start_alpha = active_cue.shader_parameters_original["layerAlpha"]
                            match.layer_alpha = (1.0 - alpha) * start_alpha + alpha * layer_alpha_value

                        if self.profile_enabled:
                            target_offset = None
                            if match.shader_parameters:
                                target_offset = match.shader_parameters.get("offset")
                            print(
                                f"[ShaderParamsCue] Apply qid={active_cue.qid} "
                                f"target={active_cue.cue.videoQid} alpha={alpha:.3f} "
                                f"params={active_cue.shader_parameters} targetOffset={target_offset}"
                            )
                        # print(f"Interpolated shader parameters: {match.shader_parameters}")

                    if alpha == 1.0:
                        if self.profile_enabled:
                            print(
                                f"[ShaderParamsCue] Complete qid={active_cue.qid} "
                            f"target={active_cue.cue.videoQid}"
                        )
                        active_cue.complete = True
                else:
                    if self.profile_enabled:
                        print(
                            f"[ShaderParamsCue] Missing target qid={active_cue.cue.videoQid} "
                            f"for cue={active_cue.qid}; completing."
                        )
                    active_cue.complete = True
            elif isinstance(active_cue.cue, VideoCue):
                # Optional per-cue DMX RGB + layer alpha control. Missing/invalid address means no change.
                dmx_color, dmx_layer_alpha = self.get_dmx_rgba(active_cue.cue.dmxAddress)
                if self.should_hold_dmx(active_cue, now):
                    dmx_color = active_cue.dmx_latched_color
                    dmx_layer_alpha = active_cue.dmx_latched_layer_alpha
                else:
                    active_cue.dmx_latched_color = dmx_color
                    active_cue.dmx_latched_layer_alpha = dmx_layer_alpha
                if active_cue.shader_parameters is None:
                    active_cue.shader_parameters = {}
                active_cue.shader_parameters["dmxColor"] = dmx_color
                active_cue.dmx_layer_alpha = dmx_layer_alpha
                if self.profile_enabled and print_dmx_debug and active_cue.cue.dmxAddress:
                    print(
                        f"[DMX] cue={active_cue.qid} addr={active_cue.cue.dmxAddress} "
                        f"rgb=({dmx_color[0]:.3f}, {dmx_color[1]:.3f}, {dmx_color[2]:.3f}) "
                        f"layerAlpha={dmx_layer_alpha:.3f}"
                    )
                if should_trace_dmx and self._should_trace_dmx_target(active_cue):
                    self._print_dmx_trace(active_cue, dmx_color, dmx_layer_alpha)

        if print_dmx_debug:
            self._last_dmx_debug_time = now

        if self.callback:
            self.callback(self.active_cues)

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
        # keys = set(old) | set(new)  # Union of keys
        # interp = {}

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

    @staticmethod
    def smooth_step(alpha):
        return alpha * alpha * (3 - 2 * alpha)

    @classmethod
    def apply_fade_curve(cls, alpha: float, fade_type: FadeType) -> float:
        alpha = max(0.0, min(1.0, alpha))
        if fade_type == FadeType.SCurve:
            return cls.smooth_step(alpha)
        if fade_type == FadeType.Square:
            return alpha * alpha
        if fade_type == FadeType.InverseSquare:
            return 1.0 - (1.0 - alpha) * (1.0 - alpha)
        return alpha

    @staticmethod
    def shader_params_to_dict(
        shader_params: Optional[list[ShaderParam]],
    ) -> dict[str, float]:
        if not shader_params:
            return {}
        return {p.name: p.value for p in shader_params}

    @staticmethod
    def _coerce_offset_tuple(
        value: Any,
        fallback: tuple[float, float] = (0.0, 0.0),
    ) -> tuple[float, float]:
        if isinstance(value, Point):
            return (float(value.x), float(value.y))
        if isinstance(value, (tuple, list)) and len(value) >= 2:
            return (float(value[0]), float(value[1]))
        return fallback

    @classmethod
    def _get_reference_offset(
        cls,
        parameters: Optional[dict[str, Any]],
        fallback: tuple[float, float] = (0.0, 0.0),
    ) -> tuple[float, float]:
        if not parameters:
            return fallback
        return cls._coerce_offset_tuple(parameters.get("offset"), fallback)

    @classmethod
    def normalize_shader_parameters(
        cls,
        parameters: Optional[dict[str, Any]],
        reference_offset: tuple[float, float] = (0.0, 0.0),
    ) -> dict[str, Any]:
        normalized = dict(parameters or {})
        offset = cls._coerce_offset_tuple(normalized.get("offset"), reference_offset)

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

    def get_dmx_rgb(self, dmx_address: Optional[int]) -> tuple[float, float, float]:
        return self.get_dmx_rgba(dmx_address)[0]

    def get_dmx_rgba(self, dmx_address: Optional[int]) -> tuple[tuple[float, float, float], float]:
        # No DMX address means cue is unaffected.
        if not dmx_address:
            return (1.0, 1.0, 1.0), 1.0

        channel = int(dmx_address)
        universe = self.active_dmx_universe
        if universe is None and self.dmx_state:
            universe = next(iter(sorted(self.dmx_state.keys())))  # r/programminghorror finding the lowest universe in O(n log n)

        if universe is None:
            return (1.0, 1.0, 1.0), 1.0

        values = self.dmx_state.get(universe)
        if values is None:
            return (1.0, 1.0, 1.0), 1.0

        if channel < 1 or channel > 510:
            return (1.0, 1.0, 1.0), 1.0

        i = channel - 1
        rgb = (values[i] / 255.0, values[i + 1] / 255.0, values[i + 2] / 255.0)
        layer_alpha = values[i + 3] / 255.0 if (i + 3) < len(values) else 1.0
        return rgb, layer_alpha

    def _should_trace_dmx_target(self, active_cue: ActiveCue) -> bool:
        cue_addr = getattr(active_cue.cue, "dmxAddress", None)
        if self.dmx_trace_cues and active_cue.qid in self.dmx_trace_cues:
            return True
        if self.dmx_trace_addresses and cue_addr in self.dmx_trace_addresses:
            return True
        return False

    def _print_dmx_trace(
        self,
        active_cue: ActiveCue,
        dmx_color: tuple[float, float, float],
        dmx_layer_alpha: float,
    ) -> None:
        cue_addr = getattr(active_cue.cue, "dmxAddress", None)
        raw = self._get_dmx_raw_values(cue_addr)
        print(
            f"[DMXTrace] cue={active_cue.qid} addr={cue_addr} "
            f"raw={raw} rgb=({dmx_color[0]:.3f},{dmx_color[1]:.3f},{dmx_color[2]:.3f}) "
            f"layer={dmx_layer_alpha:.3f} alpha={active_cue.alpha:.3f} "
            f"layerAlpha={active_cue.layer_alpha:.3f} dmxLayer={active_cue.dmx_layer_alpha:.3f}"
        )

    def _get_dmx_raw_values(self, dmx_address: Optional[int]) -> tuple[int, int, int, int] | None:
        if not dmx_address:
            return None

        universe = self.active_dmx_universe
        if universe is None and self.dmx_state:
            universe = next(iter(sorted(self.dmx_state.keys())))
        if universe is None:
            return None

        values = self.dmx_state.get(universe)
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
