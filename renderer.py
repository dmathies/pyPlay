from __future__ import annotations

import os
import time
from typing import TYPE_CHECKING, Any

import numpy as np
import pygame
from OpenGL.GL import *

from compositor import Compositor
from mesh_warp import MeshWarpManager
from overlay import OverlayManager
from postprocess import PostprocessManager
from qplayer_config import AlphaMode, FadeType, FramingShutter, Point, VideoCue
from shader_manager import ShaderManager
from texture_manager import TextureManager
from video_handler import VideoData, VideoStatus

if TYPE_CHECKING:
    from cue_engine import ActiveCue


class Renderer:
    @staticmethod
    def _is_effectively_black(color) -> bool:
        if color is None:
            return False
        try:
            return all(float(channel) <= 0.0 for channel in color[:3])
        except (TypeError, ValueError, IndexError):
            return False

    @classmethod
    def _get_skip_video_cue_reason(
        cls,
        active_cue: "ActiveCue",
        alpha: float,
        scene_shader_name: str,
    ) -> str | None:
        if alpha <= 0.0:
            return "alpha<=0"

        if getattr(active_cue, "dmx_layer_alpha", 1.0) <= 0.0:
            return "dmx_layer_alpha<=0"

        if "dmx_group" in scene_shader_name:
            return None

        if "additive" not in scene_shader_name:
            return None

        shader_parameters = getattr(active_cue, "shader_parameters", None) or {}
        if cls._is_effectively_black(shader_parameters.get("dmxColor")):
            return "dmxColor=black"
        return None

    @classmethod
    def _should_skip_video_cue_draw(
        cls,
        active_cue: "ActiveCue",
        alpha: float,
        scene_shader_name: str,
    ) -> bool:
        return cls._get_skip_video_cue_reason(active_cue, alpha, scene_shader_name) is not None

    def __init__(
        self,
        single_screen: bool = False,
        hidden_window: bool = False,
        enable_postprocess: bool = True,
        profile_render: bool = False,
        show_fps_overlay: bool = False,
        warp_mesh: tuple[int, int] = (16, 16),
        scene_scale: float = 1.0,
        hidden_window_size: tuple[int, int] = (1280, 720),
    ):
        self.mask_data = None
        self.bg_video = None
        self.homography_left = None
        self.homography_right = None
        self.corners = []
        self.old_corners = []
        self.framing = []
        self.old_framing = []
        self.transitioning = None
        self.transition_duration = None
        self.dimmer = 1.0
        self.alpha = 0.0
        self.SHADERS: dict[str, Any] = {}
        self.current_shader = None
        self.hidden_window = hidden_window
        self.single_screen = single_screen or hidden_window
        self.enable_postprocess = enable_postprocess
        self.profile_render = profile_render
        self.warp_mesh = warp_mesh
        self.scene_scale = scene_scale
        self.hidden_window_size = hidden_window_size
        self.scene_fbo = 0
        self.scene_color_tex = 0
        self.output_fbo = 0
        self.output_color_tex = 0
        self.post_VAO = 0
        self.post_VBO = 0
        self.post_EBO = 0
        self.post_parameters: dict[str, float] = {
            "exposure": 0.7,
            "gammaOut": 2.2,
            "whitePoint": 1.0,
            "bloomStrength": 0.25,
            "bloomThreshold": 1.0,
            "bloomKnee": 0.5,
        }
        self.bloom_fbo = 0
        self.bloom_tex = 0
        self.bloom_output_tex = 0
        self.bloom_mip_count = 1
        self.bloom_downsample_fbo: list[int] = []
        self.bloom_downsample_tex: list[int] = []
        self.bloom_upsample_fbo: list[int] = []
        self.bloom_upsample_tex: list[int] = []
        self.bloom_mip_sizes: list[tuple[int, int]] = []
        self.fps_font = None
        self.fps_texture = 0
        self.fps_texture_size = (0, 0)
        self.last_fps_update = 0.0
        self.last_fps_value = 0.0
        self.bloom_w = 0
        self.bloom_h = 0
        self.dmx_lookup_texture = 0
        self.dmx_lookup_size = (128, 1)
        self.dmx_lookup_pixels = np.full((1, 128, 4), 255, dtype=np.uint8)
        self.bloom_mip_cap = max(1, int(os.environ.get("PYPLAY_BLOOM_MIPS", "6")))
        self.bloom_scale_divisor = max(1, int(os.environ.get("PYPLAY_BLOOM_DIV", "2")))
        self.show_fps_overlay = show_fps_overlay or (
            os.environ.get("PYPLAY_SHOW_FPS", "0") not in ("0", "false", "False")
        )
        self.profile_interval = max(0.1, float(os.environ.get("PYPLAY_PROFILE_INTERVAL", "1.0")))
        self._last_profile_print = 0.0
        self.profile_cues = os.environ.get("PYPLAY_PROFILE_CUES", "0") in ("1", "true", "True")
        self.profile_gpu = os.environ.get("PYPLAY_PROFILE_GPU", "0") in ("1", "true", "True")
        self.ndi_debug = os.environ.get("PYPLAY_NDI_DEBUG", "0") in ("1", "true", "True")
        self.max_fps = max(0, int(os.environ.get("PYPLAY_MAX_FPS", "60")))
        self._last_ndi_capture_debug = 0.0
        self.identity_homography = np.eye(3, dtype=np.float32).flatten()
        self.show_mesh_grid = False

        pygame.init()
        pygame.font.init()
        pygame.display.gl_set_attribute(pygame.GL_CONTEXT_MAJOR_VERSION, 3)
        pygame.display.gl_set_attribute(pygame.GL_CONTEXT_MINOR_VERSION, 0)
        pygame.display.gl_set_attribute(
            pygame.GL_CONTEXT_PROFILE_MASK, pygame.GL_CONTEXT_PROFILE_ES
        )

        info = pygame.display.Info()
        self.window_size = (info.current_w, info.current_h)

        num_displays = pygame.display.get_num_displays()
        print("num displays:", num_displays)

        for i in range(num_displays):
            name = None
            if hasattr(pygame.display, "get_display_name"):
                name = pygame.display.get_display_name(i)

            desktop_sizes = pygame.display.get_desktop_sizes()
            w, h = desktop_sizes[i]
            if name is None:
                name = f"Display {i} ({w}x{h})"
            print(name)

        sizes = pygame.display.get_desktop_sizes()
        self.left_w, self.left_h = sizes[0]

        if self.hidden_window:
            hidden_w = max(1, self.hidden_window_size[0])
            hidden_h = max(1, self.hidden_window_size[1])
            self.window_size = (hidden_w, hidden_h)
            self.left_w, self.height = self.window_size
            self.right_w, self.right_h = 0, self.height
            self.screen = pygame.display.set_mode(
                self.window_size, pygame.DOUBLEBUF | pygame.OPENGL | pygame.HIDDEN, vsync=1
            )
        elif self.single_screen or len(sizes) < 2:
            debug_w = min(1280, self.left_w)
            debug_h = min(720, self.left_h)
            self.window_size = (debug_w, debug_h)
            self.left_w, self.height = self.window_size
            self.right_w, self.right_h = 0, self.height
            self.screen = pygame.display.set_mode(
                self.window_size, pygame.DOUBLEBUF | pygame.OPENGL, vsync=1
            )
        else:
            self.right_w, self.right_h = sizes[1]
            self.height = max(self.left_h, self.right_h)

            total_width = sum(w for (w, _h) in sizes)
            max_height = max(h for (_w, h) in sizes)
            os.environ["SDL_VIDEO_WINDOW_POS"] = "0,1"
            self.window_size = (total_width, max_height)
            self.screen = pygame.display.set_mode(
                self.window_size, pygame.NOFRAME | pygame.OPENGL
            )

        base_scene_size = self.window_size if self.single_screen else (self.left_w, self.left_h)
        self.scene_size = (
            max(1, int(base_scene_size[0] * self.scene_scale)),
            max(1, int(base_scene_size[1] * self.scene_scale)),
        )

        pygame.display.set_caption("GAOS ArtNet Video Player")
        glViewport(0, 0, self.window_size[0], self.window_size[1])

        print("GL version:", glGetString(GL_VERSION))
        print(f"Driver {pygame.display.get_driver()}")

        self.shader_manager = ShaderManager(self)
        self.texture_manager = TextureManager(self)
        self.mesh_warp = MeshWarpManager(self)
        self.postprocess_manager = PostprocessManager(self)
        self.overlay_manager = OverlayManager(self)
        self.compositor = Compositor(self)

        self.register_shader_program("default")
        self.register_shader_program("default_additive")
        self.register_shader_program("default_additive_dmx_group")
        self.register_shader_program("default_additive_dmx_group_debug")
        self.register_shader_program("default_multiply")
        self.register_shader_program("light_additive")
        self.register_shader_program("holdout_alpha")
        self.register_shader_program("light_multiply")
        self.register_shader_program("framing_shutter")
        self.register_shader_program("grid_wire")
        self.register_shader_program("mask")
        self.register_shader_program("tonemap")
        self.register_shader_program("bloom_extract")
        self.register_shader_program("bloom_downsample")
        self.register_shader_program("bloom_upsample")
        self.register_shader_program("overlay_text")
        self.register_shader_program("output_warp")
        self.set_shader("default")

        self.setup_geometry(rows=self.warp_mesh[1], cols=self.warp_mesh[0])
        self.setup_postprocess_resources()
        self.setup_dmx_lookup_texture()

        self.src_pts = np.array([[0, 0], [1, 0], [0, 1], [1, 1]], dtype=np.float32)
        self.set_corners([Point(0, 0), Point(1, 0), Point(0, 1), Point(1, 1)], "left")
        self.set_corners([Point(0, 0), Point(1, 0), Point(0, 1), Point(1, 1)], "right")

        self.clock = pygame.time.Clock()
        self.fps_font = pygame.font.SysFont("Consolas", 22)

        self.set_parameters(
            {
                "dimmer": 1.0,
                "alpha": 0.5,
                "alphaMode": 0,
                "alphaSoftness": 0.0,
                "scale": (1, 1),
                "brightness": 0.0,
                "contrast": 1.0,
                "gamma": 1.0,
                "homographyMatrix": self.identity_homography,
                "resolution": self.scene_size,
            }
        )

    def render_frame(self, active_cues: list["ActiveCue"], capture_frame: bool = False):
        frame_start = time.perf_counter()
        warp_time = 0.0
        flip_time = 0.0

        scene_bind_start = time.perf_counter()
        target_fbo = self.scene_fbo if (self.enable_postprocess or not self.single_screen) else 0
        glBindFramebuffer(GL_FRAMEBUFFER, target_fbo)
        glViewport(0, 0, self.scene_size[0], self.scene_size[1])
        glClearColor(0.0, 0.0, 0.0, 0.0)
        glClear(GL_COLOR_BUFFER_BIT)
        glEnable(GL_BLEND)
        glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
        scene_bind_time = time.perf_counter() - scene_bind_start

        scene_stats = self.compositor.render_scene(active_cues)

        post_start = time.perf_counter()
        if self.enable_postprocess:
            self.draw_bloom_pass()
            self.draw_tonemap_pass()
            warp_start = time.perf_counter()
            self.draw_output_warp(self.output_color_tex, flip_y=True)
            warp_time += time.perf_counter() - warp_start
        elif not self.single_screen:
            warp_start = time.perf_counter()
            self.draw_output_warp(self.scene_color_tex, flip_y=True)
            warp_time += time.perf_counter() - warp_start
        post_time = time.perf_counter() - post_start

        if self.show_fps_overlay:
            self.draw_fps_overlay()
        captured_frame = self.capture_output_frame_rgb() if capture_frame else None

        flip_start = time.perf_counter()
        pygame.display.flip()
        flip_time = time.perf_counter() - flip_start

        if self.max_fps > 0:
            self.clock.tick(self.max_fps)

        frame_end = time.perf_counter()
        frame_time = frame_end - frame_start
        frame_ms = frame_time * 1000.0
        decode_ms = scene_stats.decode_upload_time * 1000.0
        texture_create_ms = scene_stats.texture_create_time * 1000.0
        other_ms = frame_ms - decode_ms
        post_ms = post_time * 1000.0
        setup_ms = scene_bind_time * 1000.0
        cue_draw_ms = scene_stats.cue_draw_time * 1000.0
        framing_ms = scene_stats.framing_time * 1000.0
        mask_ms = scene_stats.mask_time * 1000.0
        warp_ms = warp_time * 1000.0
        flip_ms = flip_time * 1000.0
        fps_inst = 1.0 / frame_time if frame_time > 0 else 0.0
        self.last_fps_value = fps_inst

        if self.profile_render and (frame_end - self._last_profile_print) >= self.profile_interval:
            video_cue_count = sum(1 for cue in active_cues if isinstance(cue.cue, VideoCue))
            still_count = sum(
                1
                for cue in active_cues
                if isinstance(cue.cue, VideoCue) and cue.video_data and cue.video_data.still
            )
            alpha_video_count = sum(
                1
                for cue in active_cues
                if isinstance(cue.cue, VideoCue) and cue.alpha_video_data.status != VideoStatus.EMPTY
            )
            print(
                "[RenderProfile] "
                f"fps={fps_inst:5.1f} frame={frame_ms:6.2f}ms "
                f"tex_create={texture_create_ms:6.2f}ms decode_upload={decode_ms:6.2f}ms post={post_ms:6.2f}ms "
                f"scene_draw={cue_draw_ms:6.2f}ms warp={warp_ms:6.2f}ms flip={flip_ms:6.2f}ms "
                f"mask={mask_ms:5.2f}ms framing={framing_ms:5.2f}ms "
                f"other={max(0.0, other_ms - texture_create_ms - post_ms - setup_ms - cue_draw_ms - mask_ms - framing_ms - warp_ms - flip_ms):6.2f}ms "
                f"cues={len(active_cues)} video={video_cue_count} still={still_count} alpha={alpha_video_count} "
                f"post={'on' if self.enable_postprocess else 'off'} bloom_mips={self.bloom_mip_count} "
                f"warp_mesh={self.warp_mesh[0]}x{self.warp_mesh[1]} scene_scale={self.scene_scale:.2f}"
            )
            if self.profile_cues and scene_stats.cue_timings:
                slowest = sorted(scene_stats.cue_timings, reverse=True)[:3]
                slow_text = " ".join(
                    f"qid={qid} shader={shader} ms={elapsed * 1000.0:5.2f}"
                    for elapsed, qid, shader in slowest
                )
                print(f"[RenderProfile:Cues] {slow_text}")
            self._last_profile_print = frame_end
        return captured_frame

    @staticmethod
    def smooth_step(alpha):
        return alpha * alpha * (3 - 2 * alpha)

    def set_show_mesh_grid(self, enabled: bool):
        self.mesh_warp.set_show_mesh_grid(enabled)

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

    def maybe_profile_sync(self):
        if self.profile_gpu:
            glFinish()

    def get_scene_shader_name(self, active_cue) -> str:
        return self.compositor.get_scene_shader_name(active_cue)

    def draw_additive_holdout_to_scene(
        self,
        video: VideoData,
        alpha: float,
        shader_parameters: dict | None,
    ):
        self.compositor.draw_additive_holdout_to_scene(video, alpha, shader_parameters)

    def draw_texture_to_scene(
        self,
        video: VideoData,
        alpha: float,
        alpha_video: VideoData | None = None,
        alphaMode=AlphaMode.Opaque,
        alphaSoftness=0.0,
        shader_parameters: dict | None = None,
    ):
        self.compositor.draw_texture_to_scene(
            video,
            alpha,
            alpha_video,
            alphaMode,
            alphaSoftness,
            shader_parameters,
        )

    def compute_content_scissor(
        self,
        video: VideoData,
        shader_parameters: dict | None = None,
    ) -> tuple[int, int, int, int] | None:
        return self.compositor.compute_content_scissor(video, shader_parameters)

    def draw_output_warp(self, texture_id: int, flip_y: bool = False):
        self.mesh_warp.draw_output_warp(texture_id, flip_y)

    def set_framing(self, framing: list[FramingShutter], alpha: float):
        self.compositor.set_framing(framing, alpha)

    def set_corners(self, corners: list[Point], screen: str = "left"):
        self.mesh_warp.set_corners(corners, screen)

    def set_parameters(self, parameters):
        self.shader_manager.set_parameters(parameters)

    def set_shader(self, shader_name):
        self.shader_manager.set_shader(shader_name)

    def load_shader_source(self, path: str, quiet: bool = False) -> str | None:
        return self.shader_manager.load_shader_source(path, quiet)

    def register_shader_program(self, shader_name):
        return self.shader_manager.register_shader_program(shader_name)

    def get_shader_blend_mode(self, shader_source):
        return self.shader_manager.get_shader_blend_mode(shader_source)

    def bind_texture(self, alpha, dimmer, video_data):
        self.texture_manager.bind_texture(alpha, dimmer, video_data)

    @staticmethod
    def create_texture(
        width: int,
        height: int,
        data: np.ndarray,
        internal_format: int,
        external_format: int,
        border: list[float],
        data_type: int = GL_UNSIGNED_BYTE,
    ):
        return TextureManager.create_texture(
            width, height, data, internal_format, external_format, border, data_type
        )

    @staticmethod
    def release_video_textures(video_data: VideoData):
        TextureManager.release_video_textures(video_data)

    def setup_dmx_lookup_texture(self):
        self.texture_manager.setup_dmx_lookup_texture()

    def update_dmx_lookup(self, values):
        self.texture_manager.update_dmx_lookup(values)

    def bind_dmx_lookup_texture(self, texture_unit: int = 6):
        self.texture_manager.bind_dmx_lookup_texture(texture_unit)

    @staticmethod
    def extract_float_rgb_frame(frame):
        return TextureManager.extract_float_rgb_frame(frame)

    def create_textures(self, video_data: VideoData):
        self.texture_manager.create_textures(video_data)

    @staticmethod
    def get_video_plane_size(frame, plane: int):
        return TextureManager.get_video_plane_size(frame, plane)

    def update_textures(self, video_data: VideoData, frame):
        self.texture_manager.update_textures(video_data, frame)

    def bind_texture_layer(self, video_data, layer, texture_filter=GL_LINEAR):
        self.texture_manager.bind_texture_layer(video_data, layer, texture_filter)

    @staticmethod
    def compute_homography_manual(src, dst):
        return MeshWarpManager.compute_homography_manual(src, dst)

    @staticmethod
    def setup_pygame():
        return MeshWarpManager.setup_pygame()

    def create_grid_mesh(self, cols=16, rows=16):
        return self.mesh_warp.create_grid_mesh(cols, rows)

    def setup_geometry(self, rows=16, cols=16):
        return self.mesh_warp.setup_geometry(rows, cols)

    def update_vbo_vertex(self, screen: str, i: int, j: int, x: float, y: float):
        self.mesh_warp.update_vbo_vertex(screen, i, j, x, y)

    def set_background(self, bg_video_data):
        self.compositor.set_background(bg_video_data)

    def set_mask(self, mask_data):
        self.compositor.set_mask(mask_data)

    def get_post_parameters(self) -> dict[str, float]:
        return self.postprocess_manager.get_post_parameters()

    def set_post_parameters(self, parameters: dict[str, float]):
        self.postprocess_manager.set_post_parameters(parameters)

    def setup_postprocess_resources(self):
        self.postprocess_manager.setup_postprocess_resources()

    @staticmethod
    def create_scene_fbo(width: int, height: int, hdr: bool = True):
        return PostprocessManager.create_scene_fbo(width, height, hdr)

    @staticmethod
    def create_postprocess_quad():
        return PostprocessManager.create_postprocess_quad()

    @staticmethod
    def create_bloom_mip_chain(width: int, height: int, mip_count: int):
        return PostprocessManager.create_bloom_mip_chain(width, height, mip_count)

    def draw_bloom_pass(self):
        self.postprocess_manager.draw_bloom_pass()

    def draw_tonemap_pass(self):
        self.postprocess_manager.draw_tonemap_pass()

    def capture_output_frame_rgb(self):
        return self.overlay_manager.capture_output_frame_rgb()

    def draw_fps_overlay(self):
        self.overlay_manager.draw_fps_overlay()

    def update_fps_texture(self, text: str):
        self.overlay_manager.update_fps_texture(text)
