import logging
import threading
import asyncio
import json
import websockets
from websockets.legacy.server import WebSocketServerProtocol

from app_event_bus import AppEventBus, WebSocketMessageEvent
from qplayer_config import FramingShutter


LOGGER = logging.getLogger(__name__)


class WebSocketHandler:
    def __init__(self, event_bus: AppEventBus, host="0.0.0.0", port=8765):
        self.event_bus = event_bus
        self.host = host
        self.port = port
        self.clients = set()
        self.loop = None  # Will hold event loop reference
        self.server = None
        self.running = False
        self.start_error = None
        self._started = threading.Event()

    def start(self):
        """Start the websocket server in its own thread."""
        def thread_entry():
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
            try:
                self.loop.run_until_complete(self.run_server())
            except Exception as exc:
                self.start_error = exc
                LOGGER.warning(
                    f"[WS] Failed to start WebSocket server on "
                    f"{self.host}:{self.port}: {exc}"
                )
                self._started.set()

        threading.Thread(target=thread_entry, daemon=True).start()
        self._started.wait(timeout=1.0)
        return self.running and self.start_error is None

    async def handler(self, websocket: WebSocketServerProtocol):
        self.clients.add(websocket)
        try:
            async for message in websocket:
                data = json.loads(message)
                self.event_bus.publish(WebSocketMessageEvent(data=data))
        except websockets.exceptions.ConnectionClosed:
            pass
        finally:
            self.clients.discard(websocket)

    async def run_server(self):
        async with websockets.serve(self.handler, self.host, self.port) as server:  # type: ignore
            self.server = server
            self.running = True
            self._started.set()
            await asyncio.Future()  # run forever

    def send_to_clients(self, message: dict):
        """Call this from any thread (e.g. main.py) to send a message."""
        if self.loop is not None and self.running:
            asyncio.run_coroutine_threadsafe(self._broadcast(message), self.loop)

    async def _broadcast(self, message: dict):
        msg = json.dumps(message)
        for i, ws in enumerate(tuple(self.clients)):
            try:
                await ws.send(msg)
            except (OSError, websockets.exceptions.ConnectionClosed) as exc:
                LOGGER.warning("[WS] Failed to send to client %s: %s", i, exc)
                self.clients.discard(ws)

        # await asyncio.gather(*(ws.send(msg) for ws in self.clients if ws.open))

    @staticmethod
    def shutters_to_framing_list(data: dict) -> list[FramingShutter]:
        shutters = data["shutters"]
        order = ["right", "top", "left", "bottom"]
        return [
            FramingShutter(
                rotation=-shutters[side]["angle"],
                maskStart=shutters[side]["in"] / 100.0,
                softness=shutters[side]["softness"]
            )
            for side in order
        ]
