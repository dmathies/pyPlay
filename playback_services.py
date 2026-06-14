from __future__ import annotations

import logging
import threading

from config_manager import ConfigManager
from dmx_handler import DMXHandler
from http_handler import start_http_handler
from osc_handler import OSCHandler


LOGGER = logging.getLogger(__name__)


class PlaybackServiceManager:
    def __init__(
        self,
        config: ConfigManager,
        event_bus,
        ws_handler,
        log_artnet_packets: bool = False,
    ):
        self.config = config
        self.event_bus = event_bus
        self.ws_handler = ws_handler
        self.log_artnet_packets = log_artnet_packets
        self.dmx_handler: DMXHandler | None = None
        self.osc_handler: OSCHandler | None = None

    def start(self, cue_engine) -> None:
        try:
            self.dmx_handler = DMXHandler(
                local_ip=self.config.get_ip_address(),
                log_artnet_packets=self.log_artnet_packets,
            )
        except Exception as exc:
            self.dmx_handler = None
            LOGGER.warning("[Startup] DMX disabled: %s", exc)

        try:
            self.osc_handler = OSCHandler(
                event_bus=self.event_bus,
                ip=self.config.get_ip_address(),
                rx_port=self.config.get_osc_rx_port(),
                tx_port=self.config.get_osc_tx_port(),
                name=self.config.get_osc_name(),
            )
        except Exception as exc:
            self.osc_handler = None
            LOGGER.warning("[Startup] OSC disabled: %s", exc)

        if not self.ws_handler.start():
            LOGGER.warning("[Startup] WebSocket UI sync disabled.")

        start_http_handler("ui", port=8080)

        if self.dmx_handler is not None:
            self._start_daemon(self.dmx_handler.start_listening, "DMX listener")
        if self.osc_handler is not None:
            self._start_daemon(self.osc_handler.start_server, "OSC server")
            cue_engine.register_callback(self.osc_handler.osc_tick)

    def poll_dmx(self, cue_engine) -> None:
        if self.dmx_handler is None:
            return

        latest_dmx_event = self.dmx_handler.pop_latest_event()
        if latest_dmx_event is None:
            return

        universe = latest_dmx_event.get("universe")
        packet = latest_dmx_event.get("data")
        if universe is not None and packet is not None:
            cue_engine.update_dmx_levels(int(universe), packet)

    @staticmethod
    def _start_daemon(target, label: str) -> None:
        def runner():
            try:
                target()
            except Exception as exc:
                LOGGER.exception("[Startup] %s stopped: %s", label, exc)

        threading.Thread(target=runner, daemon=True).start()
