from __future__ import annotations

from dataclasses import asdict
import os
import threading

import pygame
from pygame.locals import KEYDOWN, K_F11, K_SPACE

from app_cli import AppOptions
from config_manager import ConfigManager
from cue_commands import dispatch_cue_command
from cue_engine import CUE_EVENT, CueEngine
from dmx_handler import DMXHandler
from http_handler import start_http_handler
from mesh_store import (
    apply_mesh_state,
    load_latest_mesh,
    load_previous_mesh,
    mesh_data_payload,
    perspective_payload,
    save_mesh_version,
    saved_mesh_perspective_payload,
)
from ndi_output import NDIConfig, NDIOutput
from osc_handler import OSCHandler, OSC_MESSAGE
from qplayer_config import FramingShutter, Point
from renderer import Renderer
from show_store import apply_show_update, safe_load_show
from video_handler import VideoData, VideoHandler, load_video
from websocket_handler import WS_EVENT, WebSocketHandler


class PyPlayApplication:
    def __init__(self, options: AppOptions):
        self.options = options
        self.config = ConfigManager()
        self.renderer: Renderer | None = None
        self.video_handler: VideoHandler | None = None
        self.ndi_output: NDIOutput | None = None
        self.cue_engine: CueEngine | None = None
        self.dmx_handler: DMXHandler | None = None
        self.osc_handler: OSCHandler | None = None
        self.ws_handler = WebSocketHandler()
        self.running = False

    def run(self) -> int:
        print(f"PyPlay starting up in: {os.getcwd()}")

        show_config = safe_load_show(self.options.cue_file)
        self.renderer = self._create_renderer_with_fallbacks()
        if self.renderer is None:
            print("[Startup] Unable to initialize any renderer mode. Exiting cleanly.")
            return 1

        try:
            self.video_handler = VideoHandler()
            self.ndi_output = NDIOutput(
                NDIConfig(
                    enabled=self.options.ndi_enabled,
                    name=self.options.ndi_name,
                    width=self.options.ndi_size[0],
                    height=self.options.ndi_size[1],
                    fps=self.options.ndi_fps,
                )
            )
            self.cue_engine = CueEngine(
                show_config.cues,
                self.renderer,
                self.video_handler,
                self.options.base_path,
                profile_enabled=self.options.profile_render,
            )

            self._load_background_media()
            self._start_services()
            self._restore_mesh_state()

            self.running = True
            print("pyPlay Started...")
            while self.running:
                for event in pygame.event.get():
                    self._handle_event(event)

                self._poll_latest_dmx_event()
                self.cue_engine.tick()

                frame_for_ndi = self.renderer.render_frame(
                    self.cue_engine.active_cues,
                    capture_frame=self.ndi_output.enabled,
                )
                if self.ndi_output.enabled:
                    self.ndi_output.send_rgb_frame(frame_for_ndi)
        except Exception as exc:
            print(f"[Runtime] Unhandled error: {exc}")
        finally:
            if self.ndi_output is not None:
                self.ndi_output.close()
            pygame.quit()

        return 0

    def _handle_event(self, event) -> None:
        if event.type == pygame.QUIT:
            self.running = False
            return

        if event.type == KEYDOWN:
            self._handle_keydown(event)
            return

        if event.type == CUE_EVENT:
            self.cue_engine.active_cues.append(event.data)
            self.cue_engine.active_cues.sort(
                key=lambda obj: (obj.z_index, getattr(obj, "cue_order", 0))
            )
            return

        if event.type == OSC_MESSAGE:
            self._handle_osc_message(event.data)
            return

        if event.type == WS_EVENT:
            self._handle_ws_message(event.data)

    def _handle_keydown(self, event) -> None:
        if event.key in (pygame.K_ESCAPE, pygame.K_q):
            self.running = False
        elif event.key == K_F11:
            pygame.display.toggle_fullscreen()
        elif event.key == K_SPACE:
            self.cue_engine.go("next")

    def _handle_osc_message(self, data: dict) -> None:
        command = data["command"]
        if command == "update-show":
            try:
                result = apply_show_update(self.options.cue_file, data["args"])
                self.cue_engine.set_cues(result.config.cues)
                if result.applied_from_memory_only:
                    print("Applied update-show from in-memory payload only; disk file was not updated.")
                else:
                    print("Applied update-show from disk and in-memory payload.")
            except Exception as exc:
                print(f"Error during processing cue_file {exc}")
            return

        try:
            dispatch_cue_command(self.cue_engine, command, data.get("args", ()))
        except Exception as exc:
            print(f"[OSC] Failed to dispatch command '{command}': {exc}")

    def _handle_ws_message(self, data: dict) -> None:
        if data.get("corners"):
            corners = [Point(x, y) for x, y in data["corners"]]
            corners[2], corners[3] = corners[3], corners[2]
            self.renderer.set_corners(corners=corners, screen=data.get("screen", "left"))
            return

        if data.get("shutters"):
            shutters: list[FramingShutter] = self.ws_handler.shutters_to_framing_list(data)
            self.renderer.set_framing(shutters, 1.0)
            return

        message_type = data.get("type")
        if message_type == "mesh_request":
            self.ws_handler.send_to_clients(mesh_data_payload(self.renderer, data.get("screen")))
            return

        if message_type == "mesh_grid_toggle":
            self.renderer.set_show_mesh_grid(bool(data.get("enabled", False)))
            self._broadcast_mesh_grid_state()
            return

        if message_type == "mesh_grid_status":
            self._broadcast_mesh_grid_state()
            return

        if message_type == "mesh_update":
            self.renderer.update_vbo_vertex(
                data["screen"],
                data["i"],
                data["j"],
                data["x"],
                data["y"],
            )
            return

        if message_type == "mesh_save":
            version = save_mesh_version(self.renderer)
            self.ws_handler.send_to_clients({"type": "mesh_saved", "version": version})
            return

        if message_type == "mesh_revert":
            loaded_mesh = load_previous_mesh()
            if not loaded_mesh:
                self.ws_handler.send_to_clients(
                    {"type": "mesh_error", "error": "No previous version to revert to."}
                )
                return

            if apply_mesh_state(self.renderer, loaded_mesh, context="mesh revert"):
                self.ws_handler.send_to_clients(
                    {
                        "type": "mesh_data",
                        "screen": "left",
                        "points": loaded_mesh["left_grid"],
                        "version": loaded_mesh["version"],
                    }
                )
                self.ws_handler.send_to_clients(
                    {
                        "type": "mesh_data",
                        "screen": "right",
                        "points": loaded_mesh["right_grid"],
                        "version": loaded_mesh["version"],
                    }
                )
                self.ws_handler.send_to_clients(saved_mesh_perspective_payload(loaded_mesh))
            else:
                self.ws_handler.send_to_clients(
                    {"type": "mesh_error", "error": "Previous mesh version is invalid."}
                )
            return

        status_page = data.get("status")
        if status_page == "update":
            self.ws_handler.send_to_clients(self.cue_engine.get_status())
        elif status_page == "perspective":
            self.ws_handler.send_to_clients(perspective_payload(self.renderer))
        elif status_page == "framing":
            self.ws_handler.send_to_clients(
                {"framing": [asdict(shutter) for shutter in self.renderer.framing]}
            )

    def _poll_latest_dmx_event(self) -> None:
        if self.dmx_handler is None:
            return

        # DMX currently enters the app through the handler's latest-packet queue, not pygame events.
        latest_dmx_event = self.dmx_handler.pop_latest_event()
        if latest_dmx_event is None:
            return

        universe = latest_dmx_event.get("universe")
        packet = latest_dmx_event.get("data")
        if universe is not None and packet is not None:
            self.cue_engine.update_dmx_levels(int(universe), packet)

    def _load_background_media(self) -> None:
        black_video_data = VideoData()
        load_video(self.cue_engine.resolve_path("Black.jpg"), black_video_data)
        black_video_data.get_next_frame()
        self.renderer.set_background(black_video_data)

    def _start_services(self) -> None:
        try:
            self.dmx_handler = DMXHandler(local_ip=self.config.get_ip_address())
        except Exception as exc:
            self.dmx_handler = None
            print(f"[Startup] DMX disabled: {exc}")

        try:
            self.osc_handler = OSCHandler(
                ip=self.config.get_ip_address(),
                rx_port=self.config.get_osc_rx_port(),
                tx_port=self.config.get_osc_tx_port(),
                name=self.config.get_osc_name(),
            )
        except Exception as exc:
            self.osc_handler = None
            print(f"[Startup] OSC disabled: {exc}")

        if not self.ws_handler.start():
            print("[Startup] WebSocket UI sync disabled.")

        start_http_handler("ui", port=8080)

        if self.dmx_handler is not None:
            self._start_daemon(self.dmx_handler.start_listening, "DMX listener")
        if self.osc_handler is not None:
            self._start_daemon(self.osc_handler.start_server, "OSC server")
            self.cue_engine.register_callback(self.osc_handler.osc_tick)

    def _restore_mesh_state(self) -> None:
        loaded_mesh = load_latest_mesh()
        if loaded_mesh:
            apply_mesh_state(self.renderer, loaded_mesh, context="startup mesh restore")

    def _broadcast_mesh_grid_state(self) -> None:
        self.ws_handler.send_to_clients(
            {"type": "mesh_grid_state", "enabled": self.renderer.show_mesh_grid}
        )

    def _create_renderer_with_fallbacks(self) -> Renderer | None:
        attempted = set()
        attempts = [
            (
                "requested settings",
                {
                    "single_screen": self.options.single_screen,
                    "hidden_window": self.options.hidden_window,
                    "enable_postprocess": not self.options.disable_postprocess,
                },
            ),
            (
                "postprocess disabled",
                {
                    "single_screen": self.options.single_screen,
                    "hidden_window": self.options.hidden_window,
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
                    profile_render=self.options.profile_render,
                    show_fps_overlay=self.options.show_fps_overlay,
                    warp_mesh=self.options.warp_mesh,
                    scene_scale=self.options.scene_scale,
                    hidden_window_size=(
                        self.options.ndi_size if self.options.ndi_size != (0, 0) else (1280, 720)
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

    @staticmethod
    def _start_daemon(target, label: str) -> None:
        def runner():
            try:
                target()
            except Exception as exc:
                print(f"[Startup] {label} stopped: {exc}")

        threading.Thread(target=runner, daemon=True).start()
