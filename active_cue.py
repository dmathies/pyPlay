from __future__ import annotations

import time
from datetime import timedelta
from enum import IntEnum
from typing import Any, Optional

from qplayer_config import CueUnion, FadeType, VideoCue
from video_handler import VideoData, VideoStatus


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
        self.z_index = cue.zIndex if isinstance(cue, VideoCue) else 0

        self.video_data = VideoData()
        self.alpha_video_data = VideoData()
        self.media_startTime = timedelta()
        self.media_duration = timedelta()
        self.media_volume = 0.0
        self.media_fadeIn = 0.0
        self.media_fadeOut = 0.0
        self.media_fadeType = FadeType.Linear
        self.media_loopMode = cue.loopMode
        self.media_stompsOthers = False
        self.media_loopCount = cue.loopCount
        self.loop_counter = 0
        self.endLoop = False
        self.complete = False
        self.paused = False
        self.pause_time: float = 0
        self.state_reported: Optional[CueStatus] = CueStatus.EMPTY
        self.shader_parameters: Optional[dict[str, Any]] = None
        self.shader_parameters_original: Optional[dict[str, Any]] = None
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
                return self.media_fadeIn

            pts = self.video_data.current_frame.pts
            time_base = self.video_data.current_frame.time_base
            if pts is not None and time_base is not None:
                return float(pts * time_base)

        return 0.0
