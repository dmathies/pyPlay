from __future__ import annotations

import ctypes
from typing import TYPE_CHECKING

import numpy as np
import pygame
from OpenGL.GL import *
from pygame.locals import DOUBLEBUF, OPENGL

from qplayer_config import Point

if TYPE_CHECKING:
    from renderer import Renderer


class MeshWarpManager:
    def __init__(self, owner: "Renderer"):
        self.owner = owner

    def set_show_mesh_grid(self, enabled: bool):
        self.owner.show_mesh_grid = bool(enabled)

    def draw_output_warp(self, texture_id: int, flip_y: bool = False):
        self.owner.maybe_profile_sync()
        glBindFramebuffer(GL_FRAMEBUFFER, 0)
        glDisable(GL_BLEND)
        glClearColor(0.0, 0.0, 0.0, 1.0)
        glClear(GL_COLOR_BUFFER_BIT)

        self.owner.set_shader("output_warp")
        self.owner.set_parameters({"sceneTex": 0, "flipY": 1 if flip_y else 0})
        glActiveTexture(GL_TEXTURE0)
        glBindTexture(GL_TEXTURE_2D, texture_id)

        glViewport(0, 0, self.owner.left_w, self.owner.height)
        self.owner.set_parameters({"homographyMatrix": self.owner.homography_left})
        glBindVertexArray(self.owner.left_VAO)
        glDrawElements(GL_TRIANGLES, self.owner.left_index_count, GL_UNSIGNED_INT, None)
        if self.owner.show_mesh_grid:
            self.owner.set_shader("grid_wire")
            glEnable(GL_BLEND)
            glBlendFunc(GL_SRC_ALPHA, GL_ONE)
            self.owner.set_parameters(
                {
                    "homographyMatrix": self.owner.homography_left,
                    "gridColor": [1.0, 0.5, 1.0],
                    "opacity": 0.7,
                }
            )
            glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, self.owner.grid_line_ebo)
            glDrawElements(GL_LINES, self.owner.grid_line_count, GL_UNSIGNED_INT, None)
            glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, self.owner.left_EBO)
            glDisable(GL_BLEND)
            self.owner.set_shader("output_warp")
            self.owner.set_parameters({"sceneTex": 0, "flipY": 1 if flip_y else 0})

        if not self.owner.single_screen and self.owner.right_w > 0:
            glViewport(self.owner.left_w, 0, self.owner.right_w, self.owner.height)
            self.owner.set_parameters({"homographyMatrix": self.owner.homography_right})
            glBindVertexArray(self.owner.right_VAO)
            glDrawElements(GL_TRIANGLES, self.owner.right_index_count, GL_UNSIGNED_INT, None)
            if self.owner.show_mesh_grid:
                self.owner.set_shader("grid_wire")
                glEnable(GL_BLEND)
                glBlendFunc(GL_SRC_ALPHA, GL_ONE)
                self.owner.set_parameters(
                    {
                        "homographyMatrix": self.owner.homography_right,
                        "gridColor": [0.0, 1.0, 0.0],
                        "opacity": 0.7,
                    }
                )
                glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, self.owner.grid_line_ebo)
                glDrawElements(GL_LINES, self.owner.grid_line_count, GL_UNSIGNED_INT, None)
                glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, self.owner.right_EBO)
                glDisable(GL_BLEND)
                self.owner.set_shader("output_warp")
                self.owner.set_parameters({"sceneTex": 0, "flipY": 1 if flip_y else 0})

        glBindVertexArray(0)
        glBindTexture(GL_TEXTURE_2D, 0)
        self.owner.maybe_profile_sync()

    def set_corners(self, corners: list[Point], screen: str = "left"):
        if screen == "right":
            self.owner.right_corners = corners
        else:
            self.owner.left_corners = corners

        try:
            corners_np = np.array(
                [
                    [corners[0].x, corners[0].y],
                    [corners[1].x, corners[1].y],
                    [corners[2].x, corners[2].y],
                    [corners[3].x, corners[3].y],
                ],
                dtype=np.float32,
            )
            h = self.compute_homography_manual(corners_np, self.owner.src_pts).T.flatten()
            if screen == "right":
                self.owner.homography_right = h
            else:
                self.owner.homography_left = h

            self.owner.set_parameters({"homographyMatrix": h})
        except Exception:
            pass

    @staticmethod
    def compute_homography_manual(src, dst):
        a = []
        for i in range(4):
            mx, y = src[i][0], src[i][1]
            u, v = dst[i][0], dst[i][1]
            a.append([-mx, -y, -1, 0, 0, 0, mx * u, y * u, u])
            a.append([0, 0, 0, -mx, -y, -1, mx * v, y * v, v])

        a[2], a[3] = a[3], a[2]

        a = np.array(a)
        u, s, v = np.linalg.svd(a)
        h = v[-1, :].reshape(3, 3)
        return h / h[2, 2]

    @staticmethod
    def setup_pygame():
        pygame.init()
        pygame.display.gl_set_attribute(pygame.GL_CONTEXT_MAJOR_VERSION, 3)
        pygame.display.gl_set_attribute(pygame.GL_CONTEXT_MINOR_VERSION, 0)
        pygame.display.gl_set_attribute(
            pygame.GL_CONTEXT_PROFILE_MASK, pygame.GL_CONTEXT_PROFILE_ES
        )
        window_size = (1024, 640)
        pygame.display.set_mode(window_size, DOUBLEBUF | OPENGL, vsync=0)
        pygame.display.set_caption("GAOS ArtNet Video Player")
        glViewport(0, 0, window_size[0], window_size[1])
        print("GL version:", glGetString(GL_VERSION))
        print(f"Driver {pygame.display.get_driver()}")

    def create_grid_mesh(self, cols=16, rows=16):
        verts = []
        for j in range(rows + 1):
            v = j / rows
            for i in range(cols + 1):
                u = i / cols
                verts.extend([u, v, 0.0, u, v])

        verts = np.array(verts, dtype=np.float32)

        indices = []
        for j in range(rows):
            for i in range(cols):
                i0 = j * (cols + 1) + i
                i1 = i0 + 1
                i2 = i0 + (cols + 1)
                i3 = i2 + 1
                indices.extend([i0, i1, i2])
                indices.extend([i1, i3, i2])

        indices = np.array(indices, dtype=np.uint32)

        vao = glGenVertexArrays(1)
        vbo = glGenBuffers(1)
        ebo = glGenBuffers(1)

        glBindVertexArray(vao)

        glBindBuffer(GL_ARRAY_BUFFER, vbo)
        glBufferData(GL_ARRAY_BUFFER, verts.nbytes, verts, GL_DYNAMIC_DRAW)

        glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, ebo)
        glBufferData(GL_ELEMENT_ARRAY_BUFFER, indices.nbytes, indices, GL_STATIC_DRAW)

        self.owner.vertex_stride = 5 * 4
        glVertexAttribPointer(0, 3, GL_FLOAT, GL_FALSE, self.owner.vertex_stride, ctypes.c_void_p(0))
        glEnableVertexAttribArray(0)
        glVertexAttribPointer(1, 2, GL_FLOAT, GL_FALSE, self.owner.vertex_stride, ctypes.c_void_p(12))
        glEnableVertexAttribArray(1)

        glBindVertexArray(0)

        index_count = len(indices)
        grid = [[(j / cols, i / rows) for j in range(cols + 1)] for i in range(rows + 1)]

        return vao, vbo, ebo, index_count, grid

    def setup_geometry(self, rows=16, cols=16):
        (
            self.owner.left_VAO,
            self.owner.left_VBO,
            self.owner.left_EBO,
            self.owner.left_index_count,
            self.owner.left_grid,
        ) = self.create_grid_mesh(rows, cols)

        (
            self.owner.right_VAO,
            self.owner.right_VBO,
            self.owner.right_EBO,
            self.owner.right_index_count,
            self.owner.right_grid,
        ) = self.create_grid_mesh(rows, cols)

        self.owner.cols = cols
        self.owner.rows = rows

        num_cols = cols + 1
        num_rows = rows + 1

        line_indices = []
        for y in range(num_rows):
            for x in range(cols):
                i0 = y * num_cols + x
                i1 = i0 + 1
                line_indices += [i0, i1]

        for y in range(rows):
            for x in range(num_cols):
                i0 = y * num_cols + x
                i1 = i0 + num_cols
                line_indices += [i0, i1]

        self.owner.line_indices = np.array(line_indices, dtype=np.uint32)

        self.owner.grid_line_ebo = glGenBuffers(1)
        glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, self.owner.grid_line_ebo)
        glBufferData(
            GL_ELEMENT_ARRAY_BUFFER,
            self.owner.line_indices.nbytes,
            self.owner.line_indices,
            GL_STATIC_DRAW,
        )
        glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, 0)
        self.owner.grid_line_count = len(self.owner.line_indices)

        print("VAO, VBO, and EBO created")

    def update_vbo_vertex(self, screen: str, i: int, j: int, x: float, y: float):
        grid = self.owner.left_grid if screen == "left" else self.owner.right_grid
        grid[i][j] = (x, y)

        idx = i * (self.owner.cols + 1) + j
        offset_bytes = idx * self.owner.vertex_stride
        data = np.array([x, y], dtype=np.float32)

        glBindBuffer(
            GL_ARRAY_BUFFER, self.owner.left_VBO if screen == "left" else self.owner.right_VBO
        )
        glBufferSubData(GL_ARRAY_BUFFER, offset_bytes, data.nbytes, data)
        glBindBuffer(GL_ARRAY_BUFFER, 0)
