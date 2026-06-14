from __future__ import annotations

from dataclasses import dataclass
from queue import Empty, SimpleQueue
from typing import Any, TypeAlias


@dataclass(frozen=True)
class CueCommandEvent:
    command: str
    args: tuple[Any, ...] = ()


@dataclass(frozen=True)
class ShowUpdateEvent:
    payload: bytes


@dataclass(frozen=True)
class WebSocketMessageEvent:
    data: dict[str, Any]


AppEvent: TypeAlias = CueCommandEvent | ShowUpdateEvent | WebSocketMessageEvent


class AppEventBus:
    def __init__(self):
        self._queue: SimpleQueue[AppEvent] = SimpleQueue()

    def publish(self, event: AppEvent) -> None:
        self._queue.put(event)

    def drain(self) -> list[AppEvent]:
        events: list[AppEvent] = []
        while True:
            try:
                events.append(self._queue.get(block=False))
            except Empty:
                return events
