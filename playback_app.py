from __future__ import annotations

import logging
import os

import pygame
from pygame.locals import KEYDOWN, K_F11, K_SPACE

from app_cli import AppOptions
from app_event_bus import AppEventBus
from config_manager import ConfigManager
from cue_engine import CueEngine
from mesh_store import apply_mesh_state, load_latest_mesh
from ndi_output import NDIConfig, NDIOutput
from playback_event_router import PlaybackEventRouter
from playback_services import PlaybackServiceManager
from renderer import Renderer
from renderer_factory import create_renderer_with_fallbacks
from show_store import safe_load_show
from video_handler import VideoData, VideoHandler, load_video
from websocket_handler import WebSocketHandler


LOGGER = logging.getLogger(__name__)


class PyPlayApplication:
    def __init__(self, options: AppOptions):
        self.options = options
        self.config = ConfigManager()
        self.event_bus = AppEventBus()
        self.ws_handler = WebSocketHandler(self.event_bus)
        self.service_manager = PlaybackServiceManager(
            self.config,
            self.event_bus,
            self.ws_handler,
            log_artnet_packets=options.log_artnet_packets,
        )

        self.renderer: Renderer | None = None
        self.video_handler: VideoHandler | None = None
        self.ndi_output: NDIOutput | None = None
        self.cue_engine: CueEngine | None = None
        self.event_router: PlaybackEventRouter | None = None
        self.running = False

    def run(self) -> int:
        LOGGER.info("PyPlay starting up in: %s", os.getcwd())

        show_config = safe_load_show(self.options.cue_file)
        self.renderer = create_renderer_with_fallbacks(self.options)
        if self.renderer is None:
            LOGGER.warning("[Startup] Unable to initialize any renderer mode. Exiting cleanly.")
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
            self.event_router = PlaybackEventRouter(
                cue_file=self.options.cue_file,
                cue_engine=self.cue_engine,
                renderer=self.renderer,
                ws_handler=self.ws_handler,
            )

            self._load_background_media()
            self.service_manager.start(self.cue_engine)
            if self.service_manager.osc_handler is not None:
                self.event_router.osc_handler = self.service_manager.osc_handler
            self._restore_mesh_state()

            self.running = True
            LOGGER.info("pyPlay Started...")
            while self.running:
                for event in pygame.event.get():
                    self._handle_pygame_event(event)

                for app_event in self.event_bus.drain():
                    self.event_router.handle(app_event)

                self.service_manager.poll_dmx(self.cue_engine)
                self.cue_engine.tick()

                frame_for_ndi = self.renderer.render_frame(
                    self.cue_engine.active_cues,
                    capture_frame=self.ndi_output.enabled,
                )
                if self.ndi_output.enabled:
                    self.ndi_output.send_rgb_frame(frame_for_ndi)
        except Exception as exc:
            LOGGER.exception("[Runtime] Unhandled error: %s", exc)
        finally:
            if self.cue_engine is not None:
                self.cue_engine.close()
            if self.ndi_output is not None:
                self.ndi_output.close()
            pygame.quit()

        return 0

    def _handle_pygame_event(self, event) -> None:
        if event.type == pygame.QUIT:
            self.running = False
            return

        if event.type == KEYDOWN:
            self._handle_keydown(event)

    def _handle_keydown(self, event) -> None:
        if event.key in (pygame.K_ESCAPE, pygame.K_q):
            self.running = False
        elif event.key == K_F11:
            pygame.display.toggle_fullscreen()
        elif event.key == K_SPACE:
            self.cue_engine.go("next")

    def _load_background_media(self) -> None:
        black_video_data = VideoData()
        load_video(self.cue_engine.resolve_path("Black.jpg"), black_video_data)
        black_video_data.get_next_frame()
        self.renderer.set_background(black_video_data)

    def _restore_mesh_state(self) -> None:
        loaded_mesh = load_latest_mesh()
        if loaded_mesh:
            apply_mesh_state(self.renderer, loaded_mesh, context="startup mesh restore")
