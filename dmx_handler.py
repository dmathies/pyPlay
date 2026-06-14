import logging
import ArtNet
import os
import time
import threading
import numpy as np
from ArtNet.client import ArtNetClient
from dmx_storage import (
    DEFAULT_ARTNET_CONFIG,
    load_artnet_config,
    load_device_info,
    save_artnet_config,
    save_device_info,
)
from utils import get_ip


LOGGER = logging.getLogger(__name__)


class DMXHandler:
    def __init__(
        self,
        config=None,
        local_ip="auto",
        config_path: str = "config.json",
        device_info_path: str = "device_config.json",
        log_artnet_packets: bool = False,
    ):
        # "config" is retained for compatibility with older callers; runtime DMX config
        # is loaded from config.json so the active universe stays aligned with the
        # app's persisted settings.
        self.dmx_state = {}
        self._latest_event_data = None
        self._latest_lock = threading.Lock()
        self._last_sequence_by_source = {}
        self.config_path = config_path
        self.device_info_path = device_info_path
        self.rdm_debug = os.environ.get("PYPLAY_RDM_DEBUG", "0") in (
            "1",
            "true",
            "True",
        )
        self.sequence_debug = os.environ.get("PYPLAY_DMX_SEQUENCE_DEBUG", "0") in (
            "1",
            "true",
            "True",
        )
        self.log_artnet_packets = log_artnet_packets
        self._accepted_packet_count = 0

        local_ip = get_ip(local_ip)
        self.client = ArtNetClient(ip=local_ip)

        try:
            self.DEVICE_INFO = load_device_info(self.device_info_path)
        except (OSError, ValueError) as exc:
            LOGGER.warning(
                f"[DMX] Failed to load {self.device_info_path}: {exc}. "
                "Starting with DMX input disabled."
            )
            self.DEVICE_INFO = []

        try:
            config = load_artnet_config(self.config_path)
        except (OSError, ValueError) as exc:
            LOGGER.warning(
                f"[DMX] Failed to load {self.config_path}: {exc}. "
                "Using default Art-Net config."
            )
            config = dict(DEFAULT_ARTNET_CONFIG)

        try:
            self.client.set_config(config, self.DEVICE_INFO)
        except Exception as exc:
            LOGGER.warning("[DMX] Failed to apply Art-Net config: %s", exc)
        self.config = config

        if self.rdm_debug:
            LOGGER.info(
                "[RDM] Debug logging enabled "
                "(PYPLAY_RDM_DEBUG=1, optional PYPLAY_RDM_DEBUG_MAX_BYTES=64)"
            )

    def _get_listen_target(self) -> tuple[int, int, int, int, int]:
        universe = int(self.config.get("universe", 0) or 0)
        net = int(self.config.get("net", 0) or 0)
        sub = int(self.config.get("sub", 0) or 0)
        universe15 = self.client.artnet.to_universe15bit(universe, net, sub)
        pyplay_universe = universe + 1
        return net, sub, universe, universe15, pyplay_universe

    def _log_listen_target(self, prefix: str) -> None:
        net, sub, universe, universe15, pyplay_universe = self._get_listen_target()
        LOGGER.info(
            f"{prefix} net={net} sub={sub} universe={universe} "
            f"(Art-Net 15-bit={universe15}, pyPlay universe={pyplay_universe})"
        )

    def _log_packet_received(
        self,
        ip: str,
        port: int,
        universe15: int,
        sequence: int,
        data_len: int,
    ) -> None:
        if not self.log_artnet_packets:
            return

        self._accepted_packet_count += 1
        _, _, universe, _, pyplay_universe = self._get_listen_target()
        LOGGER.info(
            f"[DMX] Accepted ArtDmx packet #{self._accepted_packet_count} "
            f"from {ip}:{port} universe={universe} "
            f"(Art-Net 15-bit={universe15}, pyPlay universe={pyplay_universe}) "
            f"seq={sequence} data_len={data_len}"
        )

    def dmx_receive(self, op_code, ip, port, reply):
        if not self.DEVICE_INFO:
            return

        try:
            base_addr = (
                self.DEVICE_INFO[0]
                .get("parameters")
                .get(ArtNet.rdm.RdmParameterID.RdmParamDmxStartAddress)
            )
            uni = self.config.get("universe")
            net = self.config.get("net")
            sub = self.config.get("sub")

            universe = ArtNet.ArtNet.to_universe15bit(None, uni, net, sub)

            if reply.get("Universe") != universe:
                return

            sequence = int(reply.get("Sequence") or 0) & 0xFF
            if not self._accept_sequence(ip, universe, sequence):
                return

            dmx_data: bytes = reply.get("Data") or bytes()
            required_length = base_addr + 23
            if base_addr is None or base_addr <= 0 or len(dmx_data) < required_length:
                LOGGER.warning(
                    f"[DMX] Ignoring short/invalid packet: base_addr={base_addr}, "
                    f"data_len={len(dmx_data)}"
                )
                return

            fade_time = dmx_data[base_addr + 2] / 10.0
            if fade_time == 0:
                fade_time = 0.1

            self._log_packet_received(
                ip=ip,
                port=port,
                universe15=universe,
                sequence=sequence,
                data_len=len(dmx_data),
            )

            event_data = {
                "universe": int(uni) + 1,
                "data": dmx_data,
                "dimmer": dmx_data[base_addr - 1] / 255.0,
                "video_index": dmx_data[base_addr],
                "video_mode": dmx_data[base_addr + 1],
                "fade_time": fade_time,
                "scale": [
                    dmx_data[base_addr + 3] / 128.0,
                    dmx_data[base_addr + 4] / 128.0,
                ],
                "rotation": dmx_data[base_addr + 5] / 255.0 * np.pi * 2,
                "offset": [
                    (dmx_data[base_addr + 6] - 128.0) / 128.0,
                    (dmx_data[base_addr + 7] - 128) / 128.0,
                ],
                "brightness": dmx_data[base_addr + 8] / 256.0,
                "contrast": 1 - dmx_data[base_addr + 9] / 256.0,
                "gamma": 1 + dmx_data[base_addr + 10] / 64.0,
                "fr0_rotation": dmx_data[base_addr + 11] / 256.0 * np.pi * 2,
                "fr0_maskStart": 1.5 - dmx_data[base_addr + 12] / 200.0,
                "fr0_softness": dmx_data[base_addr + 13] / 512.0,
                "fr1_rotation": dmx_data[base_addr + 14] / 256.0 * np.pi * 2,
                "fr1_maskStart": 1.5 - dmx_data[base_addr + 15] / 200.0,
                "fr1_softness": dmx_data[base_addr + 16] / 512.0,
                "fr2_rotation": dmx_data[base_addr + 17] / 256.0 * np.pi * 2,
                "fr2_maskStart": 1.5 - dmx_data[base_addr + 18] / 200.0,
                "fr2_softness": dmx_data[base_addr + 19] / 512.0,
                "fr3_rotation": dmx_data[base_addr + 20] / 256.0 * np.pi * 2,
                "fr3_maskStart": 1.5 - dmx_data[base_addr + 21] / 200.0,
                "fr3_softness": dmx_data[base_addr + 22] / 512.0,
            }

            if self.dmx_state != event_data:
                self.dmx_state = event_data
                with self._latest_lock:
                    self._latest_event_data = event_data
        except (AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
            LOGGER.warning("[DMX] Failed to process packet from %s:%s: %s", ip, port, exc)

    def _accept_sequence(self, ip: str, universe: int, sequence: int) -> bool:
        # Sequence 0 disables ordering checks per the Art-Net spec.
        if sequence == 0:
            return True

        key = (ip, universe)
        last_sequence = self._last_sequence_by_source.get(key)
        if last_sequence is None or last_sequence == 0:
            self._last_sequence_by_source[key] = sequence
            return True

        if sequence == last_sequence:
            if self.sequence_debug:
                LOGGER.info(
                    f"[DMXSeq] Drop duplicate ip={ip} universe={universe} seq={sequence}"
                )
            return False

        delta = (sequence - last_sequence) & 0xFF
        is_newer = 0 < delta < 128
        if is_newer:
            self._last_sequence_by_source[key] = sequence
            return True

        if self.sequence_debug:
            LOGGER.info(
                f"[DMXSeq] Drop out-of-order ip={ip} universe={universe} "
                f"seq={sequence} last={last_sequence}"
            )
        return False

    def pop_latest_event(self):
        # DMX input is consumed by polling from the main loop so we only keep the latest packet.
        with self._latest_lock:
            event_data = self._latest_event_data
            self._latest_event_data = None
        return event_data

    def rdm_callback(self, device_id: int, parameter_id: int, device_info: dict):
        LOGGER.info("[RDM] device_id=%s parameter_id=%s", device_id, parameter_id)
        save_device_info(device_info, self.device_info_path)

    def config_changed_callback(self, config: dict):
        self.config = dict(config)
        save_artnet_config(config, self.config_path)
        self._log_listen_target("[DMX] Updated listen target:")

    def start_listening(self):
        self.client.artnet.subscribe(ArtNet.OpCode.ArtDmx, self.dmx_receive)
        self.client.register_rdm_config_callback(self.rdm_callback)
        self.client.register_config_callback(self.config_changed_callback)
        self._log_listen_target("[DMX] Listening for ArtDmx on")
        while True:
            try:
                self.client.artnet.listen(timeout=30.0)
            except Exception as exc:
                LOGGER.warning("[DMX] Listener crashed, retrying: %s", exc)
                time.sleep(1.0)
