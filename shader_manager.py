from __future__ import annotations

import ctypes
import os
import re
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np
from OpenGL.GL import *
from OpenGL.GL.shaders import ShaderProgram, compileProgram, compileShader

if sys.version_info >= (3, 9):
    from importlib.resources import files, read_text
else:
    from importlib.resources import read_text

if TYPE_CHECKING:
    from renderer import Renderer


@dataclass
class Shader:
    shader: ShaderProgram
    uniforms: list[str]
    uniform_locators: dict[str, int]
    uniform_types: dict[str, int]
    uniform_values: dict[str, Any]
    blend_mode: tuple[int, int]
    hash: int


class ShaderManager:
    def __init__(self, owner: "Renderer"):
        self.owner = owner

    def set_parameters(self, parameters):
        if parameters.get("dimmer", None) is not None:
            self.owner.dimmer = parameters.get("dimmer")
        if parameters.get("fade_time", None) is not None:
            self.owner.transition_duration = parameters.get("fade_time")

        shader = self.owner.SHADERS[self.owner.current_shader]
        for parameter in parameters:
            location = shader.uniform_locators.get(parameter, None)
            if location is None:
                continue

            value = parameters.get(parameter)
            prev_val = shader.uniform_values[parameter]
            if isinstance(value, np.ndarray):
                if prev_val is not None and np.array_equal(prev_val, value):
                    continue
                shader.uniform_values[parameter] = value.copy()
            else:
                if prev_val is not None and prev_val == value:
                    continue
                shader.uniform_values[parameter] = value

            uniform_type = shader.uniform_types.get(parameter)
            if uniform_type is None:
                continue

            if uniform_type == GL_FLOAT:
                glUniform1f(location, float(value))
            elif uniform_type == GL_FLOAT_VEC2:
                glUniform2f(location, *value)
            elif uniform_type == GL_FLOAT_VEC3:
                glUniform3f(location, *value)
            elif uniform_type == GL_FLOAT_VEC4:
                glUniform4f(location, *value)
            elif uniform_type == GL_INT:
                glUniform1i(location, int(value))
            elif uniform_type == GL_INT_VEC2:
                glUniform2i(location, *value)
            elif uniform_type == GL_INT_VEC3:
                glUniform3i(location, *value)
            elif uniform_type == GL_INT_VEC4:
                glUniform4i(location, *value)
            elif uniform_type == GL_FLOAT_MAT2:
                glUniformMatrix2fv(location, 1, GL_FALSE, value)
            elif uniform_type == GL_FLOAT_MAT3:
                glUniformMatrix3fv(location, 1, GL_FALSE, value)
            elif uniform_type == GL_FLOAT_MAT4:
                glUniformMatrix4fv(location, 1, GL_FALSE, value)
            elif uniform_type == GL_SAMPLER_2D or uniform_type == GL_SAMPLER_CUBE:
                glUniform1i(location, int(value))
            else:
                print(
                    f"Warning: Unsupported uniform type {hex(uniform_type)} for '{parameter}'"
                )

    def set_shader(self, shader_name):
        if shader_name not in self.owner.SHADERS:
            raise KeyError(f"Shader '{shader_name}' is not registered")

        if self.owner.current_shader != shader_name:
            self.owner.current_shader = shader_name
            glUseProgram(self.owner.SHADERS[shader_name].shader)

            if self.owner.SHADERS[shader_name].blend_mode:
                glBlendFunc(*self.owner.SHADERS[shader_name].blend_mode)

    def load_shader_source(self, path: str, quiet: bool = False) -> str | None:
        try:
            if os.path.isfile(path):
                with open(path, "r", encoding="utf-8") as f:
                    return f.read()

            if sys.version_info >= (3, 9):
                template_traversable = files("shaders").joinpath(path)
                return template_traversable.read_text()
            return read_text("shaders", path)
        except Exception as exc:
            if not quiet:
                print(
                    f"Couldn't find/read the shader: '{path}'. \nInner exception: {exc}"
                )
        return None

    def register_shader_program(self, shader_name):
        shader_aliases = {
            "default_additive_holdout": "default_additive",
        }
        source_shader_name = shader_aliases.get(shader_name, shader_name)

        vertex_shader = self.load_shader_source(f"{source_shader_name}.vs.glsl", quiet=True)
        fragment_shader = self.load_shader_source(f"{source_shader_name}.fs.glsl")
        if not vertex_shader:
            raise FileNotFoundError(f"Missing vertex shader: {source_shader_name}.vs.glsl")
        if not fragment_shader:
            raise FileNotFoundError(f"Missing fragment shader: {source_shader_name}.fs.glsl")

        shader_hash = hash(vertex_shader + fragment_shader)
        existing_shader = self.owner.SHADERS.get(shader_name)
        if existing_shader:
            if existing_shader.hash == shader_hash:
                return
            try:
                glDeleteProgram(existing_shader.shader)
            except Exception as exc:
                print(f"[Renderer] Error deleting shader program '{shader_name}': {exc}")

        shader = compileProgram(
            compileShader(vertex_shader, GL_VERTEX_SHADER),
            compileShader(fragment_shader, GL_FRAGMENT_SHADER),
        )

        uniforms = []
        locators = {}
        uniform_types = {}
        uniform_values = {}

        num_uniforms = glGetProgramiv(shader, GL_ACTIVE_UNIFORMS)
        for i in range(num_uniforms):
            name_buffer = ctypes.create_string_buffer(256)
            length = ctypes.c_int()
            size = ctypes.c_int()
            uniform_type = ctypes.c_uint()

            glGetActiveUniform(shader, i, 256, length, size, uniform_type, name_buffer)
            uni_name = name_buffer.value.decode("utf-8")

            location = glGetUniformLocation(shader, uni_name)
            locators[uni_name] = location
            uniform_types[uni_name] = int(uniform_type.value)
            uniforms.append(uni_name)
            uniform_values[uni_name] = None

        blend_mode = self.get_shader_blend_mode(fragment_shader)

        self.owner.SHADERS[shader_name] = Shader(
            shader=shader,
            uniforms=uniforms,
            uniform_locators=locators,
            uniform_types=uniform_types,
            uniform_values=uniform_values,
            blend_mode=blend_mode,
            hash=hash(vertex_shader + fragment_shader),
        )

        return shader

    def get_shader_blend_mode(self, shader_source):
        matches = re.findall(
            r"^\s*#pragma\s+blend\s+([A-Za-z0-9_]+)\s+([A-Za-z0-9_]+)",
            shader_source,
            re.MULTILINE,
        )

        if matches:
            src_tok, dst_tok = matches[-1]
            src = src_tok.lstrip("_").upper()
            dst = dst_tok.lstrip("_").upper()

            mapping = {
                "ZERO": GL_ZERO,
                "ONE": GL_ONE,
                "SRC_COLOR": GL_SRC_COLOR,
                "ONE_MINUS_SRC_COLOR": GL_ONE_MINUS_SRC_COLOR,
                "DST_COLOR": GL_DST_COLOR,
                "ONE_MINUS_DST_COLOR": GL_ONE_MINUS_DST_COLOR,
                "SRC_ALPHA": GL_SRC_ALPHA,
                "ONE_MINUS_SRC_ALPHA": GL_ONE_MINUS_SRC_ALPHA,
                "DST_ALPHA": GL_DST_ALPHA,
                "ONE_MINUS_DST_ALPHA": GL_ONE_MINUS_DST_ALPHA,
                "CONSTANT_COLOR": GL_CONSTANT_COLOR,
                "ONE_MINUS_CONSTANT_COLOR": GL_ONE_MINUS_CONSTANT_COLOR,
                "CONSTANT_ALPHA": GL_CONSTANT_ALPHA,
                "ONE_MINUS_CONSTANT_ALPHA": GL_ONE_MINUS_CONSTANT_ALPHA,
                "SRC_ALPHA_SATURATE": GL_SRC_ALPHA_SATURATE,
            }

            try:
                return mapping[src], mapping[dst]
            except KeyError:
                print(f"Unknown blend factor tokens: '{src_tok}' or '{dst_tok}'")

        return GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA
