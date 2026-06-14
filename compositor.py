from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np
from OpenGL.GL import (
    GL_DST_COLOR,
    GL_LINEAR,
    GL_NEAREST,
    GL_SCISSOR_TEST,
    GL_TRIANGLES,
    GL_UNSIGNED_INT,
    GL_ZERO,
    glBindVertexArray,
    glBlendFunc,
    glDisable,
    glDrawElements,
    glEnable,
    glScissor,
    glViewport,
)

from qplayer_config import AlphaMode, FramingShutter, VideoCue, VideoFraming
from video_handler import VideoData, VideoStatus

if TYPE_CHECKING:
    from active_cue import ActiveCue
    from renderer import Renderer


@dataclass
class SceneRenderStats:
    decode_upload_time: float = 0.0
    texture_create_time: float = 0.0
    cue_draw_time: float = 0.0
    framing_time: float = 0.0
    mask_time: float = 0.0
    cue_timings: list[tuple[float, object, str]] = field(default_factory=list)


class Compositor:
    def __init__(self, owner: "Renderer"):
        self.owner = owner

    def render_scene(self, active_cues: list["ActiveCue"]) -> SceneRenderStats:
        stats = SceneRenderStats()
        self._cleanup_completed_cues(active_cues)

        for active_cue in active_cues:
            alpha = self.owner.apply_fade_curve(
                active_cue.alpha,
                getattr(active_cue.cue, "fadeType", None),
            )
            alpha = max(
                0.0,
                min(
                    1.0,
                    alpha
                    * getattr(active_cue, "layer_alpha", 1.0)
                    * getattr(active_cue, "dmx_layer_alpha", 1.0),
                ),
            )

            if isinstance(active_cue.cue, VideoCue):
                self._render_video_cue(active_cue, alpha, stats)
            elif isinstance(active_cue.cue, VideoFraming):
                framing_start = time.perf_counter()
                if active_cue.cue.framing:
                    self.set_framing(active_cue.cue.framing, alpha)
                if active_cue.cue.corners:
                    self.owner.set_corners(active_cue.cue.corners, "left")
                if active_cue.alpha == 1.0:
                    active_cue.complete = True
                stats.framing_time += time.perf_counter() - framing_start

        self._draw_framing_overlay()
        self._draw_mask_overlay(stats)
        return stats

    def _cleanup_completed_cues(self, active_cues: list["ActiveCue"]) -> None:
        completed = [cue for cue in active_cues if cue.complete]
        for cue in completed:
            if cue.video_data:
                self.owner.release_video_textures(cue.video_data)
                cue.video_data.release()

            if cue.alpha_video_data:
                self.owner.release_video_textures(cue.alpha_video_data)
                cue.alpha_video_data.release()

        active_cues[:] = [cue for cue in active_cues if not cue.complete]

    def _render_video_cue(
        self,
        active_cue: "ActiveCue",
        alpha: float,
        stats: SceneRenderStats,
    ) -> None:
        if active_cue.video_data.status == VideoStatus.LOADED:
            create_start = time.perf_counter()
            self.owner.create_textures(active_cue.video_data)
            stats.texture_create_time += time.perf_counter() - create_start
            active_cue.video_data.status = VideoStatus.READY

        if active_cue.alpha_video_data.status == VideoStatus.LOADED:
            create_start = time.perf_counter()
            self.owner.create_textures(active_cue.alpha_video_data)
            stats.texture_create_time += time.perf_counter() - create_start
            active_cue.alpha_video_data.status = VideoStatus.READY

        cue_ready_for_playback = (
            active_cue.video_data.status == VideoStatus.READY
            and active_cue.alpha_video_data.status in (VideoStatus.EMPTY, VideoStatus.READY)
        )
        if cue_ready_for_playback and hasattr(active_cue, "start_playback_clock"):
            active_cue.start_playback_clock()

        scene_shader_name = self.get_scene_shader_name(active_cue)
        skip_reason = self.owner._get_skip_video_cue_reason(active_cue, alpha, scene_shader_name)
        if skip_reason is not None:
            return

        if (
            active_cue.video_data.status == VideoStatus.READY
            and active_cue.paused is False
            and not active_cue.video_data.still
        ):
            t0 = time.perf_counter()
            frame = active_cue.video_data.get_next_frame()
            self.owner.update_textures(active_cue.video_data, frame)
            stats.decode_upload_time += time.perf_counter() - t0

        if (
            active_cue.alpha_video_data.status == VideoStatus.READY
            and active_cue.paused is False
            and not active_cue.alpha_video_data.still
        ):
            t0 = time.perf_counter()
            frame = active_cue.alpha_video_data.get_next_frame()
            self.owner.update_textures(active_cue.alpha_video_data, frame)
            stats.decode_upload_time += time.perf_counter() - t0

        cue_start = time.perf_counter()
        if active_cue.alpha_video_data.status == VideoStatus.EMPTY:
            if active_cue.video_data.status == VideoStatus.READY:
                self._draw_video_cue(
                    active_cue.video_data,
                    alpha,
                    scene_shader_name,
                    active_cue.shader_parameters,
                )
        elif (
            active_cue.video_data.status == VideoStatus.READY
            and active_cue.alpha_video_data.status == VideoStatus.READY
        ):
            self._draw_video_cue(
                active_cue.video_data,
                alpha,
                scene_shader_name,
                active_cue.shader_parameters,
                active_cue.alpha_video_data,
                active_cue.cue.alphaMode,
                (
                    active_cue.shader_parameters.get("alphaSoftness", active_cue.cue.alphaSoftness)
                    if active_cue.shader_parameters
                    else active_cue.cue.alphaSoftness
                ),
            )
        else:
            return

        cue_elapsed = time.perf_counter() - cue_start
        stats.cue_draw_time += cue_elapsed
        if self.owner.profile_cues:
            stats.cue_timings.append((cue_elapsed, active_cue.qid, scene_shader_name))

    def _draw_video_cue(
        self,
        video_data: VideoData,
        alpha: float,
        scene_shader_name: str,
        shader_parameters: dict | None,
        alpha_video_data: VideoData | None = None,
        alpha_mode=AlphaMode.Opaque,
        alpha_softness: float = 0.0,
    ) -> None:
        if scene_shader_name == "light_additive_holdout":
            self.draw_additive_holdout_to_scene(video_data, alpha, shader_parameters)
            return

        self.owner.set_shader(scene_shader_name)
        if shader_parameters:
            self.owner.set_parameters(shader_parameters)
        self.owner.set_parameters(
            {
                "resolution": self.owner.scene_size,
                "time": self.owner.clock.get_time() / 1000,
            }
        )
        self.draw_texture_to_scene(
            video_data,
            alpha,
            alpha_video_data,
            alpha_mode,
            alpha_softness,
            shader_parameters,
        )

    def _draw_framing_overlay(self) -> None:
        if self.owner.framing is None:
            return

        params = {}
        offset_angle = 0.0
        current_shader = self.owner.current_shader
        self.owner.set_shader("framing_shutter")

        for shutter in self.owner.framing:
            params["fr_rotation"] = (shutter.rotation / 180.0 * np.pi) + offset_angle
            params["fr_maskStart"] = 1.0 - shutter.maskStart - (shutter.softness / 2)
            params["fr_softness"] = shutter.softness
            self.owner.set_parameters(params)
            glBindVertexArray(self.owner.left_VAO)
            glDrawElements(GL_TRIANGLES, self.owner.left_index_count, GL_UNSIGNED_INT, None)
            glBindVertexArray(0)
            offset_angle += np.pi / 2

        self.owner.set_shader(current_shader)

    def _draw_mask_overlay(self, stats: SceneRenderStats) -> None:
        if not self.owner.mask_data:
            return

        if self.owner.mask_data.status == VideoStatus.LOADED:
            create_start = time.perf_counter()
            self.owner.create_textures(self.owner.mask_data)
            stats.texture_create_time += time.perf_counter() - create_start
            self.owner.mask_data.status = VideoStatus.READY

            t0 = time.perf_counter()
            frame = self.owner.mask_data.get_next_frame()
            self.owner.update_textures(self.owner.mask_data, frame)
            stats.decode_upload_time += time.perf_counter() - t0

        current_shader = self.owner.current_shader
        self.owner.set_shader("mask")

        glBlendFunc(GL_DST_COLOR, GL_ZERO)
        mask_start = time.perf_counter()
        self.draw_texture_to_scene(self.owner.mask_data, 1.0)
        stats.mask_time += time.perf_counter() - mask_start
        self.owner.set_shader(current_shader)

    def get_scene_shader_name(self, active_cue: "ActiveCue") -> str:
        cue = active_cue.cue
        shader_name = getattr(cue, "shader", "default")

        if (
            shader_name == "default_additive_holdout"
            and getattr(cue, "alphaPath", "") in (None, "")
            and float(getattr(cue, "alphaSoftness", 0.0) or 0.0) == 0.0
            and float(getattr(cue, "rotation", 0.0) or 0.0) == 0.0
            and float(getattr(cue, "contrast", 1.0) or 1.0) == 1.0
            and float(getattr(cue, "gamma", 1.0) or 1.0) == 1.0
        ):
            return "light_additive_holdout"

        if (
            shader_name == "default_additive"
            and getattr(cue, "alphaPath", "") in (None, "")
            and float(getattr(cue, "alphaSoftness", 0.0) or 0.0) == 0.0
            and float(getattr(cue, "rotation", 0.0) or 0.0) == 0.0
            and float(getattr(cue, "contrast", 1.0) or 1.0) == 1.0
            and float(getattr(cue, "gamma", 1.0) or 1.0) == 1.0
        ):
            return "light_additive"

        if (
            shader_name == "default_multiply"
            and getattr(cue, "alphaPath", "") in (None, "")
            and float(getattr(cue, "alphaSoftness", 0.0) or 0.0) == 0.0
            and float(getattr(cue, "rotation", 0.0) or 0.0) == 0.0
            and float(getattr(cue, "contrast", 1.0) or 1.0) == 1.0
            and float(getattr(cue, "gamma", 1.0) or 1.0) == 1.0
        ):
            return "light_multiply"

        if shader_name in self.owner.SHADERS:
            return shader_name
        return shader_name

    def draw_additive_holdout_to_scene(
        self,
        video: VideoData,
        alpha: float,
        shader_parameters: dict | None,
    ) -> None:
        self.owner.set_shader("holdout_alpha")
        if shader_parameters:
            self.owner.set_parameters(shader_parameters)
        self.owner.set_parameters(
            {
                "resolution": self.owner.scene_size,
                "time": self.owner.clock.get_time() / 1000,
            }
        )
        self.draw_texture_to_scene(video, alpha, shader_parameters=shader_parameters)

        self.owner.set_shader("light_additive")
        if shader_parameters:
            self.owner.set_parameters(shader_parameters)
        self.owner.set_parameters(
            {
                "resolution": self.owner.scene_size,
                "time": self.owner.clock.get_time() / 1000,
            }
        )
        self.draw_texture_to_scene(video, alpha, shader_parameters=shader_parameters)

    def draw_texture_to_scene(
        self,
        video: VideoData,
        alpha: float,
        alpha_video: VideoData | None = None,
        alphaMode=AlphaMode.Opaque,
        alphaSoftness=0.0,
        shader_parameters: dict | None = None,
    ) -> None:
        uses_dmx_group_map = "dmx_group" in (self.owner.current_shader or "")

        if video.current_frame is None:
            return

        self.owner.maybe_profile_sync()
        self.owner.bind_texture(alpha, self.owner.dimmer, video)
        self.owner.set_parameters(
            {"video1Format": video.frame_pix_format, "video1Linear": int(video.hdr_still)}
        )
        self.owner.set_parameters({"dmxGroupMapEnabled": 0})

        if alpha_video:
            if alpha_video.status == VideoStatus.READY:
                texture_filter = GL_NEAREST if uses_dmx_group_map else GL_LINEAR
                self.owner.bind_texture_layer(alpha_video, 1, texture_filter)
                self.owner.set_parameters(
                    {
                        "alphaMode": AlphaMode.to_number(alphaMode),
                        "alphaSoftness": alphaSoftness,
                        "video2Format": alpha_video.frame_pix_format,
                        "video2ColourSpace": alpha_video.colour_space,
                        "video1Format": video.frame_pix_format,
                        "video1ColourSpace": video.colour_space,
                        "video1Linear": int(video.hdr_still),
                    }
                )
                if uses_dmx_group_map:
                    self.owner.bind_dmx_lookup_texture()
                    self.owner.set_parameters({"dmxGroupMapEnabled": 1})
        else:
            self.owner.set_parameters(
                {
                    "alphaMode": 0,
                    "video1Format": video.frame_pix_format,
                    "video1ColourSpace": video.colour_space,
                    "video1Linear": int(video.hdr_still),
                }
            )
            if uses_dmx_group_map:
                self.owner.bind_dmx_lookup_texture()

        glViewport(0, 0, self.owner.scene_size[0], self.owner.scene_size[1])
        scissor_box = self.compute_content_scissor(video, shader_parameters)
        if scissor_box is not None:
            glEnable(GL_SCISSOR_TEST)
            glScissor(*scissor_box)
        glBindVertexArray(self.owner.post_VAO)
        glDrawElements(GL_TRIANGLES, 6, GL_UNSIGNED_INT, None)
        glBindVertexArray(0)
        if scissor_box is not None:
            glDisable(GL_SCISSOR_TEST)
        self.owner.maybe_profile_sync()

    def compute_content_scissor(
        self,
        video: VideoData,
        shader_parameters: dict | None = None,
    ) -> tuple[int, int, int, int] | None:
        bounds = getattr(video, "content_bounds_uv", (0.0, 0.0, 1.0, 1.0))
        if bounds == (0.0, 0.0, 1.0, 1.0):
            return None

        scale = (1.0, 1.0)
        offset = (0.0, 0.0)
        rotation = 0.0
        if shader_parameters:
            scale = shader_parameters.get("scale", scale)
            offset = shader_parameters.get("offset", offset)
            rotation = shader_parameters.get("rotation", rotation)

        scale_x = float(scale[0]) if scale[0] != 0 else 1e-6
        scale_y = float(scale[1]) if scale[1] != 0 else 1e-6
        offset_x = float(offset[0])
        offset_y = float(offset[1])
        cos_r = np.cos(rotation)
        sin_r = np.sin(rotation)

        crop_points = (
            (bounds[0], bounds[1]),
            (bounds[2], bounds[1]),
            (bounds[2], bounds[3]),
            (bounds[0], bounds[3]),
        )

        scene_points = []
        for tex_u, tex_v in crop_points:
            shifted_x = tex_u - 0.5 - offset_x
            shifted_y = tex_v - 0.5 - offset_y
            base_x = cos_r * shifted_x + sin_r * shifted_y
            base_y = -sin_r * shifted_x + cos_r * shifted_y
            uv_x = (base_x / scale_x) + 0.5
            uv_y = (base_y / scale_y) + 0.5
            scene_points.append((uv_x, uv_y))

        min_u = max(0.0, min(point[0] for point in scene_points))
        max_u = min(1.0, max(point[0] for point in scene_points))
        min_v = max(0.0, min(point[1] for point in scene_points))
        max_v = min(1.0, max(point[1] for point in scene_points))

        if min_u >= max_u or min_v >= max_v:
            return None

        width = self.owner.scene_size[0]
        height = self.owner.scene_size[1]
        x = int(np.floor(min_u * width))
        y = int(np.floor((1.0 - max_v) * height))
        w = int(np.ceil((max_u - min_u) * width))
        h = int(np.ceil((max_v - min_v) * height))

        if w <= 0 or h <= 0:
            return None

        return (x, y, w, h)

    def set_background(self, bg_video_data: VideoData) -> None:
        self.owner.bg_video = bg_video_data

    def set_mask(self, mask_data: VideoData) -> None:
        self.owner.mask_data = mask_data

    def set_framing(self, framing: list[FramingShutter], alpha: float) -> None:
        target_len = max(len(self.owner.framing), len(framing))

        if alpha <= 0.0:
            if len(self.owner.framing) < target_len:
                padded_old = self.owner.framing + [FramingShutter(0.0, 0.0, 0.0)] * (
                    target_len - len(self.owner.framing)
                )
                self.owner.framing = padded_old

            self.owner.old_framing = self.owner.framing
            return
        if alpha >= 1.0:
            self.owner.framing = framing[:]
            return

        if len(framing) < target_len:
            padded_new = framing + [FramingShutter(0.0, 0.0, 0.0)] * (
                target_len - len(framing)
            )
        else:
            padded_new = framing[:target_len]

        interpolated = []
        for old_shutter, new_shutter in zip(self.owner.old_framing, padded_new):
            interpolated.append(
                FramingShutter(
                    rotation=(1 - alpha) * old_shutter.rotation + alpha * new_shutter.rotation,
                    maskStart=(1 - alpha) * old_shutter.maskStart + alpha * new_shutter.maskStart,
                    softness=(1 - alpha) * old_shutter.softness + alpha * new_shutter.softness,
                )
            )

        self.owner.framing = interpolated
