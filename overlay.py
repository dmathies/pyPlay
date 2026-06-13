from __future__ import annotations

import time
from typing import TYPE_CHECKING

import numpy as np
import pygame
from OpenGL.GL import *

if TYPE_CHECKING:
    from renderer import Renderer


class OverlayManager:
    def __init__(self, owner: "Renderer"):
        self.owner = owner

    def capture_output_frame_rgb(self):
        width, height = self.owner.window_size
        glBindFramebuffer(GL_FRAMEBUFFER, 0)
        glPixelStorei(GL_PACK_ALIGNMENT, 1)
        data = glReadPixels(0, 0, width, height, GL_RGBA, GL_UNSIGNED_BYTE)
        if data is None:
            if self.owner.ndi_debug:
                print("[NDI] glReadPixels returned no data")
            return None
        frame = np.frombuffer(data, dtype=np.uint8).reshape(height, width, 4)
        if self.owner.ndi_debug:
            now = time.time()
            if now - self.owner._last_ndi_capture_debug >= 1.0:
                print(f"[NDI] Captured framebuffer {width}x{height}")
                self.owner._last_ndi_capture_debug = now
        return np.flipud(frame[:, :, :3]).copy()

    def draw_fps_overlay(self):
        if self.owner.fps_font is None:
            return

        now = time.perf_counter()
        if now - self.owner.last_fps_update >= 0.25:
            self.owner.last_fps_update = now
            self.update_fps_texture(f"FPS {self.owner.last_fps_value:5.1f}")

        if self.owner.fps_texture == 0 or self.owner.fps_texture_size == (0, 0):
            return

        current_shader = self.owner.current_shader
        glEnable(GL_BLEND)
        glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
        self.owner.set_shader("overlay_text")
        self.owner.set_parameters({"overlayTex": 0})

        glActiveTexture(GL_TEXTURE0)
        glBindTexture(GL_TEXTURE_2D, self.owner.fps_texture)

        overlay_w, overlay_h = self.owner.fps_texture_size
        glViewport(12, self.owner.window_size[1] - overlay_h - 12, overlay_w, overlay_h)
        glBindVertexArray(self.owner.post_VAO)
        glDrawElements(GL_TRIANGLES, 6, GL_UNSIGNED_INT, None)
        glBindVertexArray(0)
        glBindTexture(GL_TEXTURE_2D, 0)
        glViewport(0, 0, self.owner.window_size[0], self.owner.window_size[1])

        if current_shader:
            self.owner.set_shader(current_shader)

    def update_fps_texture(self, text: str):
        if self.owner.fps_font is None:
            return

        surface = self.owner.fps_font.render(text, True, (255, 255, 255))
        rgba_surface = surface.convert_alpha()
        rgba_data = pygame.image.tostring(rgba_surface, "RGBA", False)
        width, height = rgba_surface.get_size()

        if self.owner.fps_texture == 0:
            self.owner.fps_texture = glGenTextures(1)
            glBindTexture(GL_TEXTURE_2D, self.owner.fps_texture)
            glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR)
            glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
            glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE)
            glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)
        else:
            glBindTexture(GL_TEXTURE_2D, self.owner.fps_texture)

        if self.owner.fps_texture_size != (width, height):
            glTexImage2D(
                GL_TEXTURE_2D,
                0,
                GL_RGBA8,
                width,
                height,
                0,
                GL_RGBA,
                GL_UNSIGNED_BYTE,
                rgba_data,
            )
            self.owner.fps_texture_size = (width, height)
        else:
            glTexSubImage2D(
                GL_TEXTURE_2D,
                0,
                0,
                0,
                width,
                height,
                GL_RGBA,
                GL_UNSIGNED_BYTE,
                rgba_data,
            )

        glBindTexture(GL_TEXTURE_2D, 0)
