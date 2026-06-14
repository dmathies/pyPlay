from __future__ import annotations

import pygame

from app_cli import AppOptions
from renderer import Renderer


def create_renderer_with_fallbacks(options: AppOptions) -> Renderer | None:
    attempted = set()
    attempts = [
        (
            "requested settings",
            {
                "single_screen": options.single_screen,
                "hidden_window": options.hidden_window,
                "enable_postprocess": not options.disable_postprocess,
            },
        ),
        (
            "postprocess disabled",
            {
                "single_screen": options.single_screen,
                "hidden_window": options.hidden_window,
                "enable_postprocess": False,
            },
        ),
        (
            "single-screen safe mode",
            {
                "single_screen": True,
                "hidden_window": False,
                "enable_postprocess": False,
            },
        ),
    ]

    for label, overrides in attempts:
        key = (
            overrides["single_screen"],
            overrides["hidden_window"],
            overrides["enable_postprocess"],
        )
        if key in attempted:
            continue
        attempted.add(key)

        try:
            renderer = Renderer(
                single_screen=overrides["single_screen"],
                hidden_window=overrides["hidden_window"],
                enable_postprocess=overrides["enable_postprocess"],
                profile_render=options.profile_render,
                show_fps_overlay=options.show_fps_overlay,
                warp_mesh=options.warp_mesh,
                scene_scale=options.scene_scale,
                hidden_window_size=(
                    options.ndi_size if options.ndi_size != (0, 0) else (1280, 720)
                ),
            )
        except Exception as exc:
            print(f"[Startup] Renderer init failed using {label}: {exc}")
            try:
                pygame.quit()
            except Exception:
                pass
            continue

        if label != "requested settings":
            print(f"[Startup] Renderer fallback succeeded using {label}.")
        return renderer

    return None
