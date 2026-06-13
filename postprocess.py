from __future__ import annotations

import ctypes
import math
from typing import TYPE_CHECKING

import numpy as np
from OpenGL.GL import *

if TYPE_CHECKING:
    from renderer import Renderer


class PostprocessManager:
    def __init__(self, owner: "Renderer"):
        self.owner = owner

    def get_post_parameters(self) -> dict[str, float]:
        return self.owner.post_parameters.copy()

    def set_post_parameters(self, parameters: dict[str, float]):
        for key, value in parameters.items():
            if key in self.owner.post_parameters:
                self.owner.post_parameters[key] = float(value)

    def setup_postprocess_resources(self):
        self.owner.scene_fbo, self.owner.scene_color_tex = self.create_scene_fbo(
            self.owner.scene_size[0], self.owner.scene_size[1], hdr=True
        )
        self.owner.output_fbo, self.owner.output_color_tex = self.create_scene_fbo(
            self.owner.scene_size[0], self.owner.scene_size[1], hdr=False
        )
        self.owner.bloom_w = max(1, self.owner.scene_size[0] // self.owner.bloom_scale_divisor)
        self.owner.bloom_h = max(1, self.owner.scene_size[1] // self.owner.bloom_scale_divisor)
        self.owner.bloom_mip_count = min(
            self.owner.bloom_mip_cap,
            max(1, int(math.floor(math.log2(max(self.owner.bloom_w, self.owner.bloom_h))))) + 1,
        )
        (
            self.owner.bloom_downsample_fbo,
            self.owner.bloom_downsample_tex,
            self.owner.bloom_upsample_fbo,
            self.owner.bloom_upsample_tex,
            self.owner.bloom_mip_sizes,
        ) = self.create_bloom_mip_chain(
            self.owner.bloom_w, self.owner.bloom_h, self.owner.bloom_mip_count
        )
        self.owner.bloom_fbo = self.owner.bloom_downsample_fbo[0]
        self.owner.bloom_tex = self.owner.bloom_downsample_tex[0]
        self.owner.bloom_output_tex = self.owner.bloom_upsample_tex[0]
        (
            self.owner.post_VAO,
            self.owner.post_VBO,
            self.owner.post_EBO,
        ) = self.create_postprocess_quad()

    @staticmethod
    def create_scene_fbo(width: int, height: int, hdr: bool = True):
        fbo = glGenFramebuffers(1)
        glBindFramebuffer(GL_FRAMEBUFFER, fbo)

        color_tex = glGenTextures(1)
        glBindTexture(GL_TEXTURE_2D, color_tex)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)
        glTexImage2D(
            GL_TEXTURE_2D,
            0,
            GL_RGBA16F if hdr else GL_RGBA8,
            width,
            height,
            0,
            GL_RGBA,
            GL_HALF_FLOAT if hdr else GL_UNSIGNED_BYTE,
            None,
        )
        glFramebufferTexture2D(
            GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, color_tex, 0
        )

        status = glCheckFramebufferStatus(GL_FRAMEBUFFER)
        if hdr and status != GL_FRAMEBUFFER_COMPLETE:
            print(
                f"[Renderer] RGBA16F FBO unsupported (0x{status:04X}), falling back to RGBA8."
            )
            glTexImage2D(
                GL_TEXTURE_2D,
                0,
                GL_RGBA8,
                width,
                height,
                0,
                GL_RGBA,
                GL_UNSIGNED_BYTE,
                None,
            )
            glFramebufferTexture2D(
                GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, color_tex, 0
            )

            status = glCheckFramebufferStatus(GL_FRAMEBUFFER)
        if status != GL_FRAMEBUFFER_COMPLETE:
            raise RuntimeError(f"Scene FBO incomplete: 0x{status:04X}")

        glBindTexture(GL_TEXTURE_2D, 0)
        glBindFramebuffer(GL_FRAMEBUFFER, 0)
        return fbo, color_tex

    @staticmethod
    def create_postprocess_quad():
        vertices = np.array(
            [
                -1.0,
                1.0,
                0.0,
                0.0,
                -1.0,
                -1.0,
                0.0,
                1.0,
                1.0,
                -1.0,
                1.0,
                1.0,
                1.0,
                1.0,
                1.0,
                0.0,
            ],
            dtype=np.float32,
        )
        indices = np.array([0, 1, 2, 2, 3, 0], dtype=np.uint32)

        vao = glGenVertexArrays(1)
        vbo = glGenBuffers(1)
        ebo = glGenBuffers(1)

        glBindVertexArray(vao)
        glBindBuffer(GL_ARRAY_BUFFER, vbo)
        glBufferData(GL_ARRAY_BUFFER, vertices.nbytes, vertices, GL_STATIC_DRAW)
        glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, ebo)
        glBufferData(GL_ELEMENT_ARRAY_BUFFER, indices.nbytes, indices, GL_STATIC_DRAW)

        glVertexAttribPointer(0, 2, GL_FLOAT, GL_FALSE, 4 * vertices.itemsize, ctypes.c_void_p(0))
        glEnableVertexAttribArray(0)
        glVertexAttribPointer(
            1, 2, GL_FLOAT, GL_FALSE, 4 * vertices.itemsize, ctypes.c_void_p(2 * vertices.itemsize)
        )
        glEnableVertexAttribArray(1)

        glBindVertexArray(0)
        return vao, vbo, ebo

    @staticmethod
    def create_bloom_mip_chain(width: int, height: int, mip_count: int):
        def make_level(level_w: int, level_h: int):
            tex = glGenTextures(1)
            glBindTexture(GL_TEXTURE_2D, tex)
            glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR)
            glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
            glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE)
            glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)
            glTexImage2D(
                GL_TEXTURE_2D,
                0,
                GL_RGBA16F,
                level_w,
                level_h,
                0,
                GL_RGBA,
                GL_HALF_FLOAT,
                None,
            )

            fbo = glGenFramebuffers(1)
            glBindFramebuffer(GL_FRAMEBUFFER, fbo)
            glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, tex, 0)
            status = glCheckFramebufferStatus(GL_FRAMEBUFFER)
            if status != GL_FRAMEBUFFER_COMPLETE:
                raise RuntimeError(f"Bloom FBO incomplete: 0x{status:04X}")
            return fbo, tex

        glBindTexture(GL_TEXTURE_2D, 0)
        glBindFramebuffer(GL_FRAMEBUFFER, 0)
        sizes = [(max(1, width >> level), max(1, height >> level)) for level in range(mip_count)]
        downsample = [make_level(level_w, level_h) for level_w, level_h in sizes]
        upsample = [make_level(level_w, level_h) for level_w, level_h in sizes]
        downsample_fbo = [fbo for fbo, _ in downsample]
        downsample_tex = [tex for _, tex in downsample]
        upsample_fbo = [fbo for fbo, _ in upsample]
        upsample_tex = [tex for _, tex in upsample]
        return downsample_fbo, downsample_tex, upsample_fbo, upsample_tex, sizes

    def draw_bloom_pass(self):
        glDisable(GL_BLEND)
        glBindVertexArray(self.owner.post_VAO)

        self.owner.set_shader("bloom_extract")
        self.owner.set_parameters(
            {
                "hdrScene": 0,
                "threshold": self.owner.post_parameters["bloomThreshold"],
                "knee": self.owner.post_parameters["bloomKnee"],
            }
        )
        glViewport(0, 0, self.owner.bloom_w, self.owner.bloom_h)
        glBindFramebuffer(GL_FRAMEBUFFER, self.owner.bloom_downsample_fbo[0])
        glClearColor(0.0, 0.0, 0.0, 1.0)
        glClear(GL_COLOR_BUFFER_BIT)
        glActiveTexture(GL_TEXTURE0)
        glBindTexture(GL_TEXTURE_2D, self.owner.scene_color_tex)
        glDrawElements(GL_TRIANGLES, 6, GL_UNSIGNED_INT, None)

        self.owner.set_shader("bloom_downsample")
        self.owner.set_parameters({"sourceTex": 0})
        for level in range(1, self.owner.bloom_mip_count):
            src_w, src_h = self.owner.bloom_mip_sizes[level - 1]
            dst_w, dst_h = self.owner.bloom_mip_sizes[level]
            glViewport(0, 0, dst_w, dst_h)
            glBindFramebuffer(GL_FRAMEBUFFER, self.owner.bloom_downsample_fbo[level])
            glClear(GL_COLOR_BUFFER_BIT)
            glActiveTexture(GL_TEXTURE0)
            glBindTexture(GL_TEXTURE_2D, self.owner.bloom_downsample_tex[level - 1])
            self.owner.set_parameters({"sourceTexelSize": (1.0 / src_w, 1.0 / src_h)})
            glDrawElements(GL_TRIANGLES, 6, GL_UNSIGNED_INT, None)

        self.owner.set_shader("bloom_upsample")
        self.owner.set_parameters({"baseTex": 0, "lowTex": 1})
        smallest = self.owner.bloom_mip_count - 1
        glViewport(0, 0, *self.owner.bloom_mip_sizes[smallest])
        glBindFramebuffer(GL_FRAMEBUFFER, self.owner.bloom_upsample_fbo[smallest])
        glClear(GL_COLOR_BUFFER_BIT)
        glActiveTexture(GL_TEXTURE0)
        glBindTexture(GL_TEXTURE_2D, self.owner.bloom_downsample_tex[smallest])
        glActiveTexture(GL_TEXTURE1)
        glBindTexture(GL_TEXTURE_2D, self.owner.bloom_downsample_tex[smallest])
        self.owner.set_parameters(
            {
                "baseTexelSize": (
                    1.0 / self.owner.bloom_mip_sizes[smallest][0],
                    1.0 / self.owner.bloom_mip_sizes[smallest][1],
                ),
                "lowTexelSize": (
                    1.0 / self.owner.bloom_mip_sizes[smallest][0],
                    1.0 / self.owner.bloom_mip_sizes[smallest][1],
                ),
                "baseWeight": 0.0,
            }
        )
        glDrawElements(GL_TRIANGLES, 6, GL_UNSIGNED_INT, None)

        for level in range(self.owner.bloom_mip_count - 2, -1, -1):
            level_w, level_h = self.owner.bloom_mip_sizes[level]
            low_w, low_h = self.owner.bloom_mip_sizes[level + 1]
            glViewport(0, 0, level_w, level_h)
            glBindFramebuffer(GL_FRAMEBUFFER, self.owner.bloom_upsample_fbo[level])
            glClear(GL_COLOR_BUFFER_BIT)
            glActiveTexture(GL_TEXTURE0)
            glBindTexture(GL_TEXTURE_2D, self.owner.bloom_downsample_tex[level])
            glActiveTexture(GL_TEXTURE1)
            glBindTexture(GL_TEXTURE_2D, self.owner.bloom_upsample_tex[level + 1])
            self.owner.set_parameters(
                {
                    "baseTexelSize": (1.0 / level_w, 1.0 / level_h),
                    "lowTexelSize": (1.0 / low_w, 1.0 / low_h),
                    "baseWeight": 1.0,
                }
            )
            glDrawElements(GL_TRIANGLES, 6, GL_UNSIGNED_INT, None)

        self.owner.bloom_output_tex = self.owner.bloom_upsample_tex[0]
        glBindVertexArray(0)
        glBindTexture(GL_TEXTURE_2D, 0)
        glActiveTexture(GL_TEXTURE1)
        glBindTexture(GL_TEXTURE_2D, 0)
        glActiveTexture(GL_TEXTURE0)
        glBindFramebuffer(GL_FRAMEBUFFER, 0)

    def draw_tonemap_pass(self):
        current_shader = self.owner.current_shader
        glDisable(GL_BLEND)
        glBindFramebuffer(GL_FRAMEBUFFER, self.owner.output_fbo)
        glViewport(0, 0, self.owner.scene_size[0], self.owner.scene_size[1])
        glClearColor(0.0, 0.0, 0.0, 1.0)
        glClear(GL_COLOR_BUFFER_BIT)

        self.owner.set_shader("tonemap")
        self.owner.set_parameters(
            {
                "hdrScene": 0,
                "bloomTex": 1,
                "exposure": self.owner.post_parameters["exposure"],
                "gammaOut": self.owner.post_parameters["gammaOut"],
                "whitePoint": self.owner.post_parameters["whitePoint"],
                "bloomStrength": self.owner.post_parameters["bloomStrength"],
            }
        )

        glActiveTexture(GL_TEXTURE0)
        glBindTexture(GL_TEXTURE_2D, self.owner.scene_color_tex)
        glActiveTexture(GL_TEXTURE1)
        glBindTexture(GL_TEXTURE_2D, self.owner.bloom_output_tex)
        glBindVertexArray(self.owner.post_VAO)
        glDrawElements(GL_TRIANGLES, 6, GL_UNSIGNED_INT, None)
        glBindVertexArray(0)
        glBindTexture(GL_TEXTURE_2D, 0)
        glBindFramebuffer(GL_FRAMEBUFFER, 0)

        if current_shader:
            self.owner.set_shader(current_shader)
