import logging
import threading
import time

from pythonosc.dispatcher import Dispatcher
from pythonosc.osc_server import BlockingOSCUDPServer
from pythonosc import udp_client

from active_cue import ActiveCue, CueStatus
from app_event_bus import AppEventBus, CueCommandEvent, DowserCommandEvent, ShowUpdateEvent
import utils
from qplayer_config import LoopMode
from utils import get_ip


LOGGER = logging.getLogger(__name__)


class OSCHandler:
    def __init__(
        self,
        event_bus: AppEventBus,
        ip="auto",
        rx_port=8000,
        tx_port=9000,
        name="osc_handler",
    ):

        ip = get_ip(ip)

        self.event_bus = event_bus
        self.ip = ip
        self.name = name
        self.rx_port = rx_port
        self.tx_port = tx_port
        self.dispatcher = Dispatcher()
        self.dispatcher.map(
            "/qplayer/remote/*", handler=self.qplayer_handler, needs_reply_address=True
        )

        self.dispatcher.set_default_handler(self.default_handler)
        self.server = BlockingOSCUDPServer(("0.0.0.0", rx_port), self.dispatcher)

        broadcast_addr = utils.get_broadcast(ip=self.ip)
        self.client = udp_client.SimpleUDPClient(
            address=broadcast_addr, port=tx_port, allow_broadcast=True
        )
        # self.client._sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)

        LOGGER.info("Connected to OSC on %s (tx:%s) (rx:%s)", ip, tx_port, rx_port)

        self.last_update_time = time.time()
        self.received_showfile_chunks = {}

    def default_handler(self, address: str, *args):
        LOGGER.info("OSC Message Received: %s, %s", address, args)

    def qplayer_handler(self, client_address: list, address: str, *args):
        # LOGGER.info("OSC Message Received: %s, %s, myname=%s", address, args, self.name)

        if len(args) > 0:
            if args[0] == self.name:
                # For me
                address_parts = address.split("/")
                if len(address_parts) >= 3:
                    command = address_parts[3]
                    LOGGER.info("OSC command received: %s, %s, myname=%s", command, args, self.name)

                    if command in ("go", "pause", "unpause", "stop", "preload"):
                        args = args[1:]
                        self.event_bus.publish(CueCommandEvent(command=command, args=tuple(args)))
                    elif command == "dowser":
                        LOGGER.info("OSC dowser message received: %s, %s", address, args)
                        subcmd = str(args[1]).lower() if len(args) > 1 else ""
                        subcmd_args = tuple(args[2:])
                        self.event_bus.publish(DowserCommandEvent(
                            subcmd=subcmd,
                            args=subcmd_args,
                            reply_host=client_address[0] if client_address else None,
                        ))
                    elif command == "ping":
                        # Don't broadcast the pong
                        reply = udp_client.SimpleUDPClient(
                            client_address[0], self.tx_port
                        )
                        reply.send_message("/qplayer/remote/pong", self.name)
                    elif command == "update-show":
                        if len(args) == 4:
                            self.handle_showfile(
                                client_address, int(args[1]), int(args[2]), args[3]
                            )
            else:
                if address != "/qplayer/remote/discovery":
                    LOGGER.debug("[OSC] Ignoring message not for %s", self.name)


    def handle_showfile(
        self,
        client_address: list,
        block_number: int,
        total_blocks: int,
        blob: bytes,
    ):

        self.received_showfile_chunks[block_number] = blob
        # time.sleep(0.01)
        # Don't broadcast the ack
        reply = udp_client.SimpleUDPClient(client_address[0], self.tx_port)
        reply.send_message(
            "/qplayer/remote/update-show-ack", [self.name, block_number]
        )

        if len(self.received_showfile_chunks) == total_blocks:
            LOGGER.info(
                "Received file %s/%s from %s:%s",
                block_number + 1,
                total_blocks,
                client_address[0],
                self.tx_port,
            )

            reply.send_message(
                "/qplayer/remote/update-show-ack", [self.name, -1]
            )

            blob = b"".join(
                self.received_showfile_chunks[i] for i in range(total_blocks)
            )
            self.event_bus.publish(ShowUpdateEvent(payload=blob))
            self.received_showfile_chunks = {}

    def start_client_discovery(self):
        threading.Thread(target=self.client_beacon, daemon=True).start()

    def client_beacon(self):
        while True:
            try:
                self.client.send_message("/qplayer/remote/discovery", self.name)
                # print(f"Beacon: {self.name}")
            except OSError as exc:
                LOGGER.warning("[OSC] Discovery beacon send failed: %s", exc)
            time.sleep(1)

    def start_server(self):
        self.start_client_discovery()
        self.server.serve_forever()

    def osc_tick(self, cues: list[ActiveCue]):

        periodic_report = False

        if time.time() - self.last_update_time > 0.1:
            self.last_update_time = time.time()
            periodic_report = True

        for active_cue in cues:
            current_time = active_cue.position()
            cue_state = CueStatus.RUNNING
            if active_cue.cue.loopMode != LoopMode.OneShot:
                cue_state = CueStatus.LOOPING
            if active_cue.paused:
                cue_state = CueStatus.PAUSED
            if active_cue.complete:
                cue_state = CueStatus.COMPLETE
                current_time = 0

            if cue_state != active_cue.state_reported or (
                periodic_report and not (cue_state == 4 or active_cue.video_data.still)
            ):
                self.client.send_message(
                    "/qplayer/remote/fb/cue-status",
                    [self.name, active_cue.cue.qid, cue_state, current_time],
                )
                # print(
                #     f"Active Cue: {active_cue.cue.name}, state:{cue_state}, time: {current_time:.2f}"
                # )
                active_cue.state_reported = cue_state
