from __future__ import annotations

import time
from typing import TYPE_CHECKING

import av
import numpy as np
import numpy.typing as npt
from OpenGL.GL import *

from video_handler import VideoData, VideoFrameFormat, VideoStatus

if TYPE_CHECKING:
    from renderer import Renderer


TEXTURE_UNIT_LOOKUP = [
    GL_TEXTURE0,
    GL_TEXTURE1,
    GL_TEXTURE2,
    GL_TEXTURE3,
    GL_TEXTURE4,
    GL_TEXTURE5,
    GL_TEXTURE6,
    GL_TEXTURE7,
    GL_TEXTURE8,
    GL_TEXTURE9,
    GL_TEXTURE10,
    GL_TEXTURE11,
    GL_TEXTURE12,
    GL_TEXTURE13,
    GL_TEXTURE14,
    GL_TEXTURE15,
]


class TextureManager:
    def __init__(self, owner: "Renderer"):
        self.owner = owner

    @staticmethod
    def _estimate_texture_bytes(frame: np.ndarray, data_type) -> int:
        if data_type == GL_HALF_FLOAT:
            bytes_per_channel = 2
        elif data_type == GL_FLOAT:
            bytes_per_channel = 4
        else:
            bytes_per_channel = frame.dtype.itemsize if hasattr(frame, "dtype") else 1

        channels = frame.shape[2] if frame.ndim >= 3 else 1
        return int(frame.shape[0] * frame.shape[1] * channels * bytes_per_channel)

    @staticmethod
    def _log_texture_metric(
        video_data: VideoData,
        stage: str,
        elapsed_seconds: float,
        bytes_uploaded: int,
    ) -> None:
        source_path = getattr(video_data, "source_path", "") or "<unknown>"
        load_kind = getattr(video_data, "load_kind", "") or "unknown"
        load_ms = getattr(video_data, "load_ms", 0.0)
        print(
            f"[TextureLoad] stage={stage} kind={load_kind} "
            f"dims={video_data.width}x{video_data.height} "
            f"bytes={bytes_uploaded} mb={bytes_uploaded / (1024.0 * 1024.0):.2f} "
            f"upload_ms={elapsed_seconds * 1000.0:.2f} source_load_ms={load_ms:.2f} "
            f"half={int(getattr(video_data, 'hdr_half_still', False))} path={source_path}"
        )

    def bind_texture(self, alpha, dimmer, video_data):
        self.owner.set_parameters({"dimmer": dimmer, "alpha": alpha})

        if video_data.status == VideoStatus.READY:
            self.bind_texture_layer(video_data, 0)
        else:
            self.owner.set_parameters({"dimmer": 0.0})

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
        tex = glGenTextures(1)
        glBindTexture(GL_TEXTURE_2D, tex)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)

        glTexImage2D(
            GL_TEXTURE_2D,
            0,
            internal_format,
            width,
            height,
            0,
            external_format,
            data_type,
            data,
        )
        glBindTexture(GL_TEXTURE_2D, 0)

        return tex

    @staticmethod
    def release_video_textures(video_data: VideoData):
        texture_map = getattr(video_data, "textures", None) or {}
        texture_ids = [
            texture_id
            for key, texture_id in texture_map.items()
            if key != "filter" and texture_id
        ]
        if not texture_ids:
            video_data.textures = {}
            return

        try:
            glBindTexture(GL_TEXTURE_2D, 0)
            glDeleteTextures(texture_ids)
        except Exception as exc:
            print(f"[Renderer] Error deleting textures for {video_data.source_path}: {exc}")
        finally:
            video_data.textures = {}

    def setup_dmx_lookup_texture(self):
        if self.owner.dmx_lookup_texture:
            return

        self.owner.dmx_lookup_texture = glGenTextures(1)
        glBindTexture(GL_TEXTURE_2D, self.owner.dmx_lookup_texture)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)
        glTexImage2D(
            GL_TEXTURE_2D,
            0,
            GL_RGBA8,
            self.owner.dmx_lookup_size[0],
            self.owner.dmx_lookup_size[1],
            0,
            GL_RGBA,
            GL_UNSIGNED_BYTE,
            self.owner.dmx_lookup_pixels,
        )
        glBindTexture(GL_TEXTURE_2D, 0)

    def update_dmx_lookup(self, values: npt.NDArray[np.byte]):
        if not self.owner.dmx_lookup_texture:
            self.setup_dmx_lookup_texture()

        pixels = self.owner.dmx_lookup_pixels.view(dtype=np.uint8).reshape((512,))
        pixels[: len(values)] = values
        pixels[len(values) :] = 255

        glBindTexture(GL_TEXTURE_2D, self.owner.dmx_lookup_texture)
        glTexSubImage2D(
            GL_TEXTURE_2D,
            0,
            0,
            0,
            self.owner.dmx_lookup_size[0],
            self.owner.dmx_lookup_size[1],
            GL_RGBA,
            GL_UNSIGNED_BYTE,
            self.owner.dmx_lookup_pixels,
        )
        glBindTexture(GL_TEXTURE_2D, 0)

    def bind_dmx_lookup_texture(self, texture_unit: int = 6):
        if not self.owner.dmx_lookup_texture:
            self.setup_dmx_lookup_texture()

        glActiveTexture(TEXTURE_UNIT_LOOKUP[texture_unit])
        glBindTexture(GL_TEXTURE_2D, self.owner.dmx_lookup_texture)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)
        self.owner.set_parameters({"dmxLookup": texture_unit})

    @staticmethod
    def extract_float_rgb_frame(frame: av.VideoFrame) -> np.ndarray | None:
        frame_format = frame.format.name.lower()
        if "gbr" not in frame_format or "pf32" not in frame_format:
            return None

        data = frame.to_ndarray()
        if data.ndim != 3:
            return None

        if data.shape[0] in (3, 4):
            image = np.moveaxis(data, 0, -1).astype(np.float32, copy=False)
        elif data.shape[2] in (3, 4):
            image = data.astype(np.float32, copy=False)
        else:
            return None

        if image.shape[2] == 3:
            alpha = np.ones((image.shape[0], image.shape[1], 1), dtype=np.float32)
            image = np.concatenate([image, alpha], axis=2)
        return image

    def create_textures(self, video_data: VideoData):
        if video_data.textures:
            self.release_video_textures(video_data)

        textures = {}
        textures["filter"] = None

        frame = video_data.get_next_frame()
        if frame is None:
            print("create_textures: no frame available, skipping texture creation")
            return

        if isinstance(frame, np.ndarray):
            channels = frame.shape[2] if frame.ndim == 3 else 1
            if channels == 4:
                external_format = GL_RGBA
                internal_format = GL_RGBA16F if video_data.hdr_still else GL_RGBA8
            elif channels == 3:
                external_format = GL_RGB
                internal_format = GL_RGB16F if video_data.hdr_still else GL_RGB8
            else:
                raise ValueError(f"Unsupported ndarray channel count: {channels}")
            data_type = (
                GL_HALF_FLOAT
                if video_data.hdr_half_still
                else GL_FLOAT if video_data.hdr_still else GL_UNSIGNED_BYTE
            )
            upload_start = time.perf_counter()
            textures["RGB"] = self.create_texture(
                video_data.width,
                video_data.height,
                frame,
                internal_format,
                external_format,
                [0, 0, 0, 1.0],
                data_type,
            )
            self._log_texture_metric(
                video_data,
                "create",
                time.perf_counter() - upload_start,
                self._estimate_texture_bytes(frame, data_type),
            )
            video_data.frame_pix_format = VideoFrameFormat.RGB
            video_data.textures = textures
            return

        frame_format = frame.format.name.lower()
        float_rgb = self.extract_float_rgb_frame(frame)

        if float_rgb is not None:
            textures["RGB"] = self.create_texture(
                video_data.width,
                video_data.height,
                float_rgb,
                GL_RGBA16F,
                GL_RGBA,
                [0, 0, 0, 1.0],
                GL_FLOAT,
            )
            video_data.frame_pix_format = VideoFrameFormat.RGB
        elif frame_format == "nv12":
            y_plane = np.frombuffer(frame.planes[0], dtype=np.uint8).reshape(
                video_data.height, video_data.width
            )
            uv_raw = np.frombuffer(frame.planes[1], dtype=np.uint8).reshape(
                video_data.height // 2, video_data.width // 2
            )
            uv_plane = uv_raw.reshape(video_data.height // 2, video_data.width // 2)
            textures["Y"] = self.create_texture(
                video_data.width,
                video_data.height,
                y_plane,
                GL_R8,
                GL_RED,
                [0, 0, 0, 1.0],
            )

            textures["UV"] = self.create_texture(
                video_data.width // 2,
                video_data.height // 2,
                uv_plane,
                GL_RG8,
                GL_RG,
                [0.5, 0.5, 0.5, 1.0],
            )
            video_data.frame_pix_format = VideoFrameFormat.NV12
        elif "yuv420p" in frame_format or "yuvj420p" in frame_format:
            planes = ["Y", "U", "V"]
            for p in range(3):
                plane = np.frombuffer(frame.planes[p], dtype=np.uint8).reshape(
                    self.get_video_plane_size(frame, p)
                )
                textures[planes[p]] = self.create_texture(
                    plane.shape[1],
                    plane.shape[0],
                    plane,
                    GL_R8,
                    GL_RED,
                    [0, 0, 0, 1.0] if p == 0 else [0.5, 0.5, 0.5, 1.0],
                )

            video_data.frame_pix_format = VideoFrameFormat.YUVJ420p
        elif "rgba" in frame_format or "rgb" in frame_format:
            rgba_data = frame.to_ndarray(format="rgba")
            textures["RGB"] = self.create_texture(
                video_data.width,
                video_data.height,
                rgba_data,
                GL_RGBA8,
                GL_RGBA,
                [0, 0, 0, 1.0],
            )
            video_data.frame_pix_format = VideoFrameFormat.RGB
        elif "gray" in frame_format:
            rgb_data = frame.to_ndarray()
            textures["Y"] = self.create_texture(
                video_data.width,
                video_data.height,
                rgb_data,
                GL_R8,
                GL_RED,
                [0, 0, 0, 1.0],
            )
            video_data.frame_pix_format = VideoFrameFormat.GRAY

        video_data.textures = textures

    @staticmethod
    def get_video_plane_size(frame: av.VideoFrame, plane: int):
        (h, w) = (
            frame.planes[plane].buffer_size // frame.planes[plane].line_size,
            frame.planes[plane].line_size,
        )
        return h, w

    def update_textures(self, video_data: VideoData, frame: av.VideoFrame):
        if frame is None:
            return

        if isinstance(frame, np.ndarray):
            channels = frame.shape[2] if frame.ndim == 3 else 1
            if channels == 4:
                external_format = GL_RGBA
            elif channels == 3:
                external_format = GL_RGB
            else:
                raise ValueError(f"Unsupported ndarray channel count: {channels}")
            data_type = (
                GL_HALF_FLOAT
                if video_data.hdr_half_still
                else GL_FLOAT if video_data.hdr_still else GL_UNSIGNED_BYTE
            )
            upload_start = time.perf_counter()
            glBindTexture(GL_TEXTURE_2D, video_data.textures["RGB"])
            glTexSubImage2D(
                GL_TEXTURE_2D,
                0,
                0,
                0,
                video_data.width,
                video_data.height,
                external_format,
                data_type,
                frame,
            )
            glBindTexture(GL_TEXTURE_2D, 0)
            self._log_texture_metric(
                video_data,
                "update",
                time.perf_counter() - upload_start,
                self._estimate_texture_bytes(frame, data_type),
            )
            return

        frame_format = frame.format.name.lower()
        float_rgb = self.extract_float_rgb_frame(frame)

        if float_rgb is not None:
            glBindTexture(GL_TEXTURE_2D, video_data.textures["RGB"])
            glTexSubImage2D(
                GL_TEXTURE_2D,
                0,
                0,
                0,
                video_data.width,
                video_data.height,
                GL_RGBA,
                GL_FLOAT,
                float_rgb,
            )
            glBindTexture(GL_TEXTURE_2D, 0)
        elif frame_format == "nv12":
            y_plane = np.frombuffer(frame.planes[0], dtype=np.uint8).reshape(
                video_data.height, video_data.width
            )
            uv_raw = np.frombuffer(frame.planes[1], dtype=np.uint8).reshape(
                video_data.height // 2, video_data.width // 2
            )
            uv_plane = uv_raw.reshape(video_data.height // 2, video_data.width // 2)

            glBindTexture(GL_TEXTURE_2D, video_data.textures["Y"])
            glTexSubImage2D(
                GL_TEXTURE_2D,
                0,
                0,
                0,
                video_data.width,
                video_data.height,
                GL_RED,
                GL_UNSIGNED_BYTE,
                y_plane,
            )
            glBindTexture(GL_TEXTURE_2D, video_data.textures["UV"])
            glTexSubImage2D(
                GL_TEXTURE_2D,
                0,
                0,
                0,
                video_data.width // 2,
                video_data.height // 2,
                GL_RG,
                GL_UNSIGNED_BYTE,
                uv_plane,
            )
            glBindTexture(GL_TEXTURE_2D, 0)
        elif "yuv420p" in frame_format or "yuvj420p" in frame_format:
            planes = ["Y", "U", "V"]
            for p in range(3):
                (h, w) = self.get_video_plane_size(frame, p)
                plane = np.frombuffer(frame.planes[p], dtype=np.uint8).reshape(
                    self.get_video_plane_size(frame, p)
                )
                glBindTexture(GL_TEXTURE_2D, video_data.textures[planes[p]])
                glTexSubImage2D(
                    GL_TEXTURE_2D, 0, 0, 0, w, h, GL_RED, GL_UNSIGNED_BYTE, plane
                )

            glBindTexture(GL_TEXTURE_2D, 0)
        elif "rgba" in frame_format or "rgb" in frame_format:
            rgba_data = frame.to_ndarray(format="rgba")
            glBindTexture(GL_TEXTURE_2D, video_data.textures["RGB"])
            glTexSubImage2D(
                GL_TEXTURE_2D,
                0,
                0,
                0,
                video_data.width,
                video_data.height,
                GL_RGBA,
                GL_UNSIGNED_BYTE,
                rgba_data,
            )
            glBindTexture(GL_TEXTURE_2D, 0)
        elif "gray" in frame_format:
            rgb_data = frame.to_ndarray()
            glBindTexture(GL_TEXTURE_2D, video_data.textures["Y"])
            glTexSubImage2D(
                GL_TEXTURE_2D,
                0,
                0,
                0,
                video_data.width,
                video_data.height,
                GL_RED,
                GL_UNSIGNED_BYTE,
                rgb_data,
            )
            glBindTexture(GL_TEXTURE_2D, 0)
        else:
            print(f"Unsupported video frame format: '{frame.format.name}'!")

    def bind_texture_layer(
        self,
        video_data,
        layer,
        texture_filter=GL_LINEAR,
    ):
        if len(video_data.textures) == 0:
            return

        tex_unit = layer * 3
        locator_base = f"video{(layer + 1)}"

        params = {locator_base + "Format": video_data.frame_pix_format}

        def bind_unit(unit_index, texture_id):
            glActiveTexture(TEXTURE_UNIT_LOOKUP[unit_index])
            glBindTexture(GL_TEXTURE_2D, texture_id)
            if video_data.textures["filter"] != texture_filter:
                glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, texture_filter)
                glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, texture_filter)
                video_data.textures["filter"] = texture_filter

        if video_data.frame_pix_format == VideoFrameFormat.RGB:
            bind_unit(tex_unit, video_data.textures["RGB"])
            params[locator_base + "RGB"] = tex_unit
        elif video_data.frame_pix_format == VideoFrameFormat.NV12:
            bind_unit(tex_unit, video_data.textures["Y"])
            params[locator_base + "Y"] = tex_unit
            bind_unit(tex_unit + 1, video_data.textures["UV"])
            params[locator_base + "UV"] = tex_unit + 1
        elif video_data.frame_pix_format == VideoFrameFormat.GRAY:
            bind_unit(tex_unit, video_data.textures["Y"])
            params[locator_base + "Y"] = tex_unit
        else:
            bind_unit(tex_unit, video_data.textures["Y"])
            params[locator_base + "Y"] = tex_unit
            bind_unit(tex_unit + 1, video_data.textures["U"])
            params[locator_base + "U"] = tex_unit + 1
            bind_unit(tex_unit + 2, video_data.textures["V"])
            params[locator_base + "V"] = tex_unit + 2

        self.owner.set_parameters(params)
