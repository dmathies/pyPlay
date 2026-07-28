from __future__ import annotations

import logging
import os
import re
import threading
import time
import importlib
from dataclasses import dataclass
from typing import Any, Callable, Optional

try:
    _SERIAL_MODULE: Any = importlib.import_module("serial")
    SerialException = _SERIAL_MODULE.SerialException
except Exception:  # pragma: no cover
    _SERIAL_MODULE = None

    class SerialException(Exception):
        pass


LOGGER = logging.getLogger(__name__)

ANGLE_RESPONSE_PATTERN = re.compile(r"\bangle\s*=\s*(-?\d+(?:\.\d+)?)\b", re.IGNORECASE)
DEFAULT_DOWSER_PORT = "/dev/ttyACM0"
AUTO_DISCOVERY_PORTS = tuple(f"/dev/ttyACM{index}" for index in range(4))


@dataclass
class DowserResult:
    ok: bool
    response: str


class VideoDowserController:
    def __init__(
        self,
        port: str = DEFAULT_DOWSER_PORT,
        baudrate: int = 115200,
        read_timeout: float = 0.1,
        command_timeout: float = 2.0,
    ) -> None:
        self.port = port
        self.baudrate = baudrate
        self.read_timeout = read_timeout
        self.command_timeout = command_timeout
        self._serial: Optional[Any] = None
        self._io_lock = threading.Lock()

    @classmethod
    def from_environment(cls) -> "VideoDowserController":
        port = os.environ.get("PYPLAY_DOWSER_PORT", DEFAULT_DOWSER_PORT)
        baudrate = int(os.environ.get("PYPLAY_DOWSER_BAUD", "115200"))
        read_timeout = float(os.environ.get("PYPLAY_DOWSER_READ_TIMEOUT", "0.1"))
        command_timeout = float(os.environ.get("PYPLAY_DOWSER_COMMAND_TIMEOUT", "2.0"))
        return cls(
            port=port,
            baudrate=baudrate,
            read_timeout=max(0.01, read_timeout),
            command_timeout=max(0.1, command_timeout),
        )

    def close(self) -> None:
        if self._serial is None:
            return
        try:
            self._serial.close()
        except SerialException:
            pass
        self._serial = None

    def set_port(self, port: str) -> None:
        if not port or port == self.port:
            return
        self.port = port
        self.close()

    def send_angle_percent(self, percent: float) -> DowserResult:
        # Cue angle is expressed as 0..100 reveal. Convert to 0..180 device angle.
        clamped = max(0.0, min(100.0, float(percent)))
        physical_angle = (clamped / 100.0) * 180.0
        command = f"angle {physical_angle:.1f}"
        with self._io_lock:
            response = self._send_command_waiting_for(
                command,
                self._is_angle_response,
                self._is_angle_likely_success,
            )
        if response is None:
            return DowserResult(False, "angle command timed out")
        return DowserResult(True, response)

    def send_home(self) -> DowserResult:
        with self._io_lock:
            response = self._send_command_waiting_for(
                "home",
                self._is_home_response,
                self._is_home_likely_success,
            )
        if response is None:
            return DowserResult(False, "home command timed out")

        normalized = response.strip().lower()
        if "failed" in normalized:
            return DowserResult(False, response)
        return DowserResult(True, response)

    def send_numeric_command(self, command: str, value: float) -> DowserResult:
        """Send a device command whose sole argument is numeric."""
        return self.send_raw_command(f"{command} {value:g}")

    def send_raw_command(self, command: str) -> DowserResult:
        """Send any command and return the first non-empty response line.
        Returns ok=False only if the serial port could not be opened or written.
        No response within the timeout is treated as ok=True (e.g. reboot).
        """
        with self._io_lock:
            response = self._send_command_waiting_for(
                command,
                lambda line: bool(line.strip()),
            )
        if response is None:
            return DowserResult(True, "")
        return DowserResult(True, response)

    def _ensure_serial(self) -> bool:
        if self._serial is not None and self._serial.is_open:
            return True

        if _SERIAL_MODULE is None:
            LOGGER.warning("[Dowser] pyserial is not installed; cannot open serial port %s", self.port)
            return False

        candidates = (self.port,) + tuple(
            port for port in AUTO_DISCOVERY_PORTS if port != self.port
        )
        for port in candidates:
            try:
                self._serial = _SERIAL_MODULE.Serial(
                    port,
                    baudrate=self.baudrate,
                    timeout=self.read_timeout,
                    write_timeout=1.0,
                )
                self.port = port
                LOGGER.info("[Dowser] Connected serial port %s @ %s", self.port, self.baudrate)
                return True
            except (SerialException, OSError, ValueError) as exc:
                LOGGER.debug("[Dowser] Failed to open serial port %s: %s", port, exc)
                self._serial = None

        LOGGER.warning("[Dowser] Could not open any serial port: %s", ", ".join(candidates))
        return False

    def _send_command_waiting_for(
        self,
        command: str,
        is_target_response: Callable[[str], bool],
        is_likely_success: Optional[Callable[[str], bool]] = None,
    ) -> Optional[str]:
        if not self._ensure_serial():
            return None

        assert self._serial is not None
        ser = self._serial

        try:
            ser.reset_input_buffer()
            ser.write((command + "\n").encode("utf-8"))
            ser.flush()
        except (SerialException, OSError, TypeError, AttributeError) as exc:
            LOGGER.warning("[Dowser] Failed to write '%s': %s", command, exc)
            self.close()
            return None

        deadline = time.time() + self.command_timeout
        fallback_response: Optional[str] = None
        while time.time() < deadline:
            try:
                if self._serial is not ser or not ser.is_open:
                    LOGGER.warning("[Dowser] Serial port changed/closed during '%s'", command)
                    self.close()
                    return None
                raw = ser.readline()
            except (SerialException, OSError, TypeError, AttributeError) as exc:
                LOGGER.warning("[Dowser] Serial read failed after '%s': %s", command, exc)
                self.close()
                return None

            if not raw:
                continue

            line = raw.decode("utf-8", errors="ignore").strip()
            if not line:
                continue

            if is_target_response(line):
                return line

            if is_likely_success is not None and is_likely_success(line):
                fallback_response = line

            LOGGER.debug("[Dowser] Ignoring serial line: %s", line)

        return fallback_response

    @staticmethod
    def _is_angle_response(line: str) -> bool:
        return bool(ANGLE_RESPONSE_PATTERN.search(line.strip()))

    @staticmethod
    def _is_angle_likely_success(line: str) -> bool:
        normalized = line.strip().lower()
        return "angle=" in normalized or normalized.startswith("ok")

    @staticmethod
    def _is_home_response(line: str) -> bool:
        normalized = line.strip().lower()
        return (
            normalized == "homed"
            or "already homed" in normalized
            or "already home" in normalized
            or "homing failed" in normalized
        )

    @staticmethod
    def _is_home_likely_success(line: str) -> bool:
        normalized = line.strip().lower()
        if "homing failed" in normalized:
            return False
        return "home" in normalized or normalized.startswith("ok")
