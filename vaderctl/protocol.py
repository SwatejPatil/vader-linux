"""Flydigi "new XInput" command framing, checksums and request/reply handling.

See docs/PROTOCOL.md for the format. Packets here start at the 0x5a magic byte; the transport
adds the HID report ID when the interface needs it.
"""
from __future__ import annotations

import time
from typing import Callable, Protocol

MAGIC = b"\x5a\xa5"
PACKET_SIZE = 32
INPUT_STREAM = 0xEF          # replies with this command byte are the extended input report

# Command IDs
INFO = 0x01
READ_NICKNAME = 0x02
READ_HW_SETTINGS = 0x03
READ_UID = 0x04
PROBE_PROTOCOL = 0x07
READ_RAW_STATUS = 0x10
DATA_STREAMS = 0x11
RUMBLE_TEST = 0x12
SET_TOGGLE = 0x13
SET_REPORT_RATE = 0x14
SET_STICK_PRECISION = 0x15
SET_STICK_SENSITIVITY = 0x16
SET_SLEEP_TIME = 0x17
ACQUIRE = 0x1C
READ_PROFILE_VERSIONS = 0xA1
ACTIVATE_PROFILE = 0xA2
READ_PROFILE = 0xA3
WRITE_PROFILE_BEGIN = 0xA4
WRITE_PROFILE_PACKET = 0xA5
SAVE_PROFILE = 0xA6
READ_LED = 0xA7

# Commands this project will never send: restart, firmware-upgrade mode, SKU rewrite,
# and the whole factory/test/calibration/recovery range.
FORBIDDEN = {0x1D, 0x1F, 0xFE} | set(range(0xF0, 0x100))
NO_CHECKSUM = {RUMBLE_TEST}


class ProtocolError(RuntimeError):
    pass


class Transport(Protocol):
    def write(self, payload: bytes) -> None: ...
    def read(self, timeout: float) -> bytes | None: ...
    def drain(self) -> None: ...


def checksum(data: bytes) -> int:
    return sum(data) & 0xFF


def build(cmd: int, args: bytes = b"") -> bytes:
    """Build a host→controller packet (without report ID)."""
    if cmd in FORBIDDEN:
        raise ProtocolError(f"command 0x{cmd:02X} is blocked: it is a firmware/factory command")
    length = 2 + len(args)
    if 2 + length + 1 > PACKET_SIZE:
        raise ProtocolError("arguments too long")
    body = bytes([cmd, length]) + bytes(args)
    pkt = MAGIC + body
    if cmd not in NO_CHECKSUM:
        pkt += bytes([checksum(body)])
    return pkt.ljust(PACKET_SIZE, b"\0")


def is_reply(data: bytes, cmd: int) -> bool:
    return len(data) >= 3 and data[0:2] == MAGIC and data[2] == cmd


class Link:
    """Sends commands and waits for matching replies, with retries like the official app."""

    def __init__(self, transport: Transport, timeout: float = 0.5, retries: int = 3,
                 log: Callable[[str], None] | None = None):
        self.t = transport
        self.timeout = timeout
        self.retries = retries
        self.log = log

    def _trace(self, direction: str, data: bytes) -> None:
        if self.log:
            self.log(f"{direction} {data[:28].hex(' ')}")

    def send(self, cmd: int, args: bytes = b"") -> None:
        pkt = build(cmd, args)
        self._trace(">>", pkt)
        self.t.write(pkt)

    def _await(self, cmd: int, accept: Callable[[bytes], bool] | None = None) -> bytes | None:
        deadline = time.monotonic() + self.timeout
        while (left := deadline - time.monotonic()) > 0:
            data = self.t.read(left)
            if data is None:
                return None
            if data[:1] != b"\x5a" and data[1:3] == MAGIC:   # tolerate a leading report ID
                data = data[1:]
            if is_reply(data, INPUT_STREAM):
                continue
            self._trace("<<", data)
            if is_reply(data, cmd) and (accept is None or accept(data)):
                return data
        return None

    def request(self, cmd: int, args: bytes = b"",
                accept: Callable[[bytes], bool] | None = None) -> bytes:
        for _ in range(self.retries):
            self.send(cmd, args)
            reply = self._await(cmd, accept)
            if reply is not None:
                return reply
        raise ProtocolError(f"no reply to command 0x{cmd:02X}")

    def request_multipart(self, cmd: int, args: bytes) -> list[bytes]:
        """Commands whose reply comes in parts: [3]=total, [4]=index. Returns parts in order."""
        for _ in range(self.retries):
            self.send(cmd, args)
            parts: dict[int, bytes] = {}
            total = None
            while True:
                data = self._await(cmd)
                if data is None:
                    break
                total, index = data[3], data[4]
                parts[index] = data
                if total and len(parts) == total:
                    return [parts[i] for i in range(total)]
            # incomplete: retry the whole read
        raise ProtocolError(f"incomplete multi-part reply to 0x{cmd:02X}")
