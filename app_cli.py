from __future__ import annotations

from dataclasses import dataclass
import os
import platform
from typing import Sequence


USAGE_TEXT = """\
Usage:
  python main.py [options] [cue_file]

Options:
  --single-screen        Render to a single debug window.
  --no-post              Disable bloom/tonemap postprocessing.
  --profile              Print periodic render timing breakdowns.
  --show-fps             Show on-screen FPS overlay.
  --log-artnet-rx        Log each accepted ArtDmx packet.
  --warp-mesh NxM        Set output warp mesh resolution, e.g. 16x16 or 8.
  --scene-scale S        Internal scene scale from 0.1 to 1.0, e.g. 0.8.
  --ndi                  Enable NDI output.
  --ndi-only             Hidden-window NDI-only mode. Implies --ndi and --single-screen.
  --ndi-name NAME        Set the NDI stream name.
  --ndi-size WxH         Downscale NDI output before sending, e.g. 320x180.
  --ndi-fps N            Limit NDI send rate, e.g. 10.
  --help                 Show this help text.

Profile environment variables:
  PYPLAY_BLOOM_PASSES    Bloom blur passes. Default: 6.
  PYPLAY_SHOW_FPS        Enable on-screen FPS overlay. Default: 0.
  PYPLAY_PROFILE_INTERVAL
                         Seconds between profile prints. Default: 1.0.
  PYPLAY_PROFILE_CUES    Include slowest per-cue timings. Default: 0.
  PYPLAY_PROFILE_GPU     Insert glFinish around measured stages. Default: 0.
  PYPLAY_NDI_DEBUG       Print NDI capture/send debug logs. Default: 0.
"""


@dataclass(frozen=True)
class AppOptions:
    cue_file: str = "Cues.qproj"
    single_screen: bool = False
    hidden_window: bool = False
    disable_postprocess: bool = False
    profile_render: bool = False
    show_fps_overlay: bool = False
    log_artnet_packets: bool = False
    warp_mesh: tuple[int, int] = (16, 16)
    scene_scale: float = 1.0
    ndi_enabled: bool = False
    ndi_name: str = "pyPlay NDI"
    ndi_size: tuple[int, int] = (0, 0)
    ndi_fps: int = 25

    @property
    def base_path(self) -> str:
        return os.path.dirname(self.cue_file)


def parse_cli_options(argv: Sequence[str]) -> AppOptions:
    args = list(argv)
    if "--help" in args:
        print(USAGE_TEXT)
        raise SystemExit(0)

    single_screen = _extract_flag(args, "--single-screen")

    ndi_only = _extract_flag(args, "--ndi-only")
    hidden_window = ndi_only
    if ndi_only:
        single_screen = True

    disable_postprocess = _extract_flag(args, "--no-post")
    profile_render = _extract_flag(args, "--profile")
    show_fps_overlay = _extract_flag(args, "--show-fps")
    log_artnet_packets = _extract_flag(args, "--log-artnet-rx")

    warp_mesh = _parse_warp_mesh(_extract_value(args, "--warp-mesh"), default=(16, 16))
    scene_scale = _parse_scene_scale(_extract_value(args, "--scene-scale"), default=1.0)

    ndi_enabled = _extract_flag(args, "--ndi") or ndi_only
    ndi_name = _extract_value(args, "--ndi-name") or "pyPlay NDI"
    ndi_size = _parse_ndi_size(_extract_value(args, "--ndi-size"), default=(0, 0))
    ndi_fps = _parse_ndi_fps(_extract_value(args, "--ndi-fps"), default=25)

    cue_file = args[0] if args else "Cues.qproj"

    return AppOptions(
        cue_file=cue_file,
        single_screen=single_screen,
        hidden_window=hidden_window,
        disable_postprocess=disable_postprocess,
        profile_render=profile_render,
        show_fps_overlay=show_fps_overlay,
        log_artnet_packets=log_artnet_packets,
        warp_mesh=warp_mesh,
        scene_scale=scene_scale,
        ndi_enabled=ndi_enabled,
        ndi_name=ndi_name,
        ndi_size=ndi_size,
        ndi_fps=ndi_fps,
    )


def configure_platform_environment(system_name: str | None = None) -> None:
    if (system_name or platform.system()) != "Linux":
        return

    print("Linux EGL setup")
    os.environ["SDL_VIDEO_X11_FORCE_EGL"] = "1"
    os.environ["PYOPENGL_PLATFORM"] = "egl"
    os.environ["MESA_D3D12_DEFAULT_ADAPTER_NAME"] = "nvidia"
    os.environ["DISPLAY"] = ":0.0"


def _extract_flag(args: list[str], flag: str) -> bool:
    if flag not in args:
        return False
    args[:] = [arg for arg in args if arg != flag]
    return True


def _extract_value(args: list[str], flag: str) -> str | None:
    if flag not in args:
        return None

    idx = args.index(flag)
    if idx + 1 >= len(args):
        args[:] = args[:idx]
        return None

    value = args[idx + 1]
    args[:] = args[:idx] + args[idx + 2 :]
    return value


def _parse_warp_mesh(value: str | None, default: tuple[int, int]) -> tuple[int, int]:
    if not value:
        return default

    mesh_value = value.lower()
    try:
        if "x" in mesh_value:
            cols_text, rows_text = mesh_value.split("x", 1)
            return max(1, int(cols_text)), max(1, int(rows_text))
        size = max(1, int(mesh_value))
        return size, size
    except ValueError:
        return default


def _parse_scene_scale(value: str | None, default: float) -> float:
    if value is None:
        return default

    try:
        parsed = float(value)
    except ValueError:
        return default
    return max(0.1, min(1.0, parsed))


def _parse_ndi_size(value: str | None, default: tuple[int, int]) -> tuple[int, int]:
    if not value:
        return default

    try:
        width_text, height_text = value.lower().split("x", 1)
        return max(1, int(width_text)), max(1, int(height_text))
    except ValueError:
        return default


def _parse_ndi_fps(value: str | None, default: int) -> int:
    if value is None:
        return default

    try:
        return max(1, int(value))
    except ValueError:
        return default
