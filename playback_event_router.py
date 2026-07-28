from __future__ import annotations

import logging
import math
import threading
from dataclasses import asdict

from app_event_bus import CueCommandEvent, DowserCommandEvent, ShowUpdateEvent, WebSocketMessageEvent

LOGGER = logging.getLogger(__name__)
from cue_commands import dispatch_cue_command
from mesh_store import (
    apply_mesh_state,
    load_previous_mesh,
    mesh_data_payload,
    perspective_payload,
    save_mesh_version,
    saved_mesh_perspective_payload,
)
from qplayer_config import FramingShutter, Point
from show_store import apply_show_update


class PlaybackEventRouter:
    def __init__(self, cue_file: str, cue_engine, renderer, ws_handler):
        self.cue_file = cue_file
        self.cue_engine = cue_engine
        self.renderer = renderer
        self.ws_handler = ws_handler
        self.osc_handler = None  # set after service_manager.start()

    def handle(self, event) -> None:
        if isinstance(event, CueCommandEvent):
            self._handle_cue_command(event)
            return

        if isinstance(event, ShowUpdateEvent):
            self._handle_show_update(event)
            return

        if isinstance(event, DowserCommandEvent):
            self._handle_dowser_command(event)
            return

        if isinstance(event, WebSocketMessageEvent):
            self._handle_ws_message(event.data)

    def _handle_cue_command(self, event: CueCommandEvent) -> None:
        try:
            dispatch_cue_command(self.cue_engine, event.command, event.args)
        except Exception as exc:
            print(f"[OSC] Failed to dispatch command '{event.command}': {exc}")

    def _handle_dowser_command(self, event: DowserCommandEvent) -> None:
        threading.Thread(
            target=self._execute_dowser_command,
            args=(event,),
            daemon=True,
        ).start()

    def _execute_dowser_command(self, event: DowserCommandEvent) -> None:
        try:
            dowser = self.cue_engine.dowser
            subcmd = event.subcmd.lower()

            if subcmd == "angle":
                try:
                    pct = float(event.args[0]) if event.args else 0.0
                except (TypeError, ValueError):
                    pct = 0.0
                result = dowser.send_angle_percent(pct)
            elif subcmd == "home":
                result = dowser.send_home()
            elif subcmd in ("speed", "accel"):
                if len(event.args) != 1:
                    LOGGER.warning(
                        "[Dowser OSC] '%s' requires exactly one numeric parameter",
                        subcmd,
                    )
                    return
                try:
                    value = float(event.args[0])
                except (TypeError, ValueError):
                    LOGGER.warning(
                        "[Dowser OSC] Invalid numeric parameter for '%s': %r",
                        subcmd,
                        event.args[0],
                    )
                    return
                if not math.isfinite(value):
                    LOGGER.warning(
                        "[Dowser OSC] Non-finite numeric parameter for '%s': %r",
                        subcmd,
                        event.args[0],
                    )
                    return
                result = dowser.send_numeric_command(subcmd, value)
            elif subcmd in ("status", "reboot", "help"):
                result = dowser.send_raw_command(subcmd)
            else:
                LOGGER.warning("[Dowser OSC] Unknown subcmd '%s'", subcmd)
                return

            LOGGER.info(
                "[Dowser OSC] subcmd=%s ok=%s response=%s",
                subcmd, result.ok, result.response or "(none)",
            )

            osc_handler = self.osc_handler
            if osc_handler is None:
                return
            try:
                from pythonosc import udp_client as _udp_client
                if event.reply_host:
                    reply = _udp_client.SimpleUDPClient(event.reply_host, osc_handler.tx_port)
                else:
                    reply = osc_handler.client
                reply.send_message(
                    "/qplayer/remote/fb/dowser",
                    [osc_handler.name, subcmd, int(result.ok), result.response or ""],
                )
            except Exception as exc:
                LOGGER.warning("[Dowser OSC] Failed to send feedback: %s", exc)
        except Exception as exc:
            LOGGER.exception("[Dowser OSC] Unexpected command handler failure: %s", exc)

    def _handle_show_update(self, event: ShowUpdateEvent) -> None:
        try:
            result = apply_show_update(self.cue_file, event.payload)
            self.cue_engine.set_cues(result.config.cues)
            if result.applied_from_memory_only:
                print("Applied update-show from in-memory payload only; disk file was not updated.")
            else:
                print("Applied update-show from disk and in-memory payload.")
        except Exception as exc:
            print(f"Error during processing cue_file {exc}")

    def _handle_ws_message(self, data: dict) -> None:
        if data.get("corners"):
            corners = [Point(x, y) for x, y in data["corners"]]
            corners[2], corners[3] = corners[3], corners[2]
            self.renderer.set_corners(
                corners=corners,
                screen=data.get("screen", "left"),
            )
            return

        if data.get("shutters"):
            shutters: list[FramingShutter] = self.ws_handler.shutters_to_framing_list(data)
            self.renderer.set_framing(shutters, 1.0)
            return

        message_type = data.get("type")
        if message_type == "mesh_request":
            self.ws_handler.send_to_clients(
                mesh_data_payload(self.renderer, data.get("screen"))
            )
            return

        if message_type == "mesh_grid_toggle":
            self.renderer.set_show_mesh_grid(bool(data.get("enabled", False)))
            self.broadcast_mesh_grid_state()
            return

        if message_type == "mesh_grid_status":
            self.broadcast_mesh_grid_state()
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
            self._handle_mesh_revert()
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

    def _handle_mesh_revert(self) -> None:
        loaded_mesh = load_previous_mesh()
        if not loaded_mesh:
            self.ws_handler.send_to_clients(
                {"type": "mesh_error", "error": "No previous version to revert to."}
            )
            return

        if not apply_mesh_state(self.renderer, loaded_mesh, context="mesh revert"):
            self.ws_handler.send_to_clients(
                {"type": "mesh_error", "error": "Previous mesh version is invalid."}
            )
            return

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

    def broadcast_mesh_grid_state(self) -> None:
        self.ws_handler.send_to_clients(
            {"type": "mesh_grid_state", "enabled": self.renderer.show_mesh_grid}
        )
