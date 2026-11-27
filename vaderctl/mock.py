"""A simulated Vader 5 Pro that speaks the protocol, for tests and `--mock` dry runs."""
from __future__ import annotations

from collections import deque

from . import protocol as P
from .profile import OFF_BUTTONS, OFF_NAME, PACKET_DATA

N_PACKETS = 84


def default_blob(name: str = "Default") -> bytes:
    b = bytearray(b"\xff" * (N_PACKETS * PACKET_DATA))
    b[0], b[1], b[2] = 2, 3, N_PACKETS                    # format 3.2
    for i in range(32):                                    # all buttons unmapped
        b[OFF_BUTTONS + 3 * i: OFF_BUTTONS + 3 * i + 3] = b"\xff\x00\x00"
    b[109:123] = bytes([0, 5, 30, 30, 70, 70, 100] * 2)   # sticks
    b[123:137] = bytes([0, 0, 64, 64, 192, 192, 255] * 2)  # triggers
    b[137:145] = bytes([0, 0xFF, 0, 0, 50, 50, 0, 0xFF])   # gyro off
    b[145:154] = bytes([0, 0, 0, 255, 100, 0, 0, 255, 100])  # vibration
    b[225], b[226] = 0x34, 0x12
    b[OFF_NAME:OFF_NAME + 20] = name.encode("utf-16-le").ljust(20, b"\0")
    return bytes(b)


class MockVader5:
    """Implements the Transport protocol. RAM vs flash are modelled separately."""

    def __init__(self, device_type: int = 130):
        self.device_type = device_type
        self.flash = [bytearray(default_blob(f"Profile {i + 1}")) for i in range(4)]
        self.ram = [bytearray(p) for p in self.flash]
        self.versions = [0x1234] * 4
        self.active = 0
        self.toggles = 0b0000_0010
        self.report_rate = 2
        self.sleep = 10
        self.third_party = False
        self.out: deque[bytes] = deque()
        self.sent: list[bytes] = []
        self._write: tuple[int, int, int] | None = None   # cfg, start, count
        self.drop_next = 0                                  # simulate lost replies

    # Transport API
    def write(self, payload: bytes) -> None:
        self.sent.append(bytes(payload))
        assert payload[:2] == P.MAGIC, "bad magic"
        cmd, length = payload[2], payload[3]
        assert cmd not in P.FORBIDDEN, f"forbidden command 0x{cmd:02X} reached the device"
        args = payload[4:2 + length]
        if cmd not in P.NO_CHECKSUM:
            assert payload[2 + length] == P.checksum(payload[2:2 + length]), "bad checksum"
        self._handle(cmd, bytes(args))

    def read(self, timeout: float) -> bytes | None:
        return self.out.popleft() if self.out else None

    def drain(self) -> None:
        self.out.clear()

    # helpers
    def _reply(self, cmd: int, body: bytes) -> None:
        if self.drop_next:
            self.drop_next -= 1
            return
        self.out.append((P.MAGIC + bytes([cmd]) + body).ljust(32, b"\0"))

    def _handle(self, cmd: int, a: bytes) -> None:
        if cmd == P.INFO:
            body = bytes([1, 0, self.device_type, 1, 0x02, 0xB0, 0xB5, 0xE9, 0x05, 2, 1, 0,
                          0x12, 0x34, 0x01, 0x07])
            self._reply(cmd, body)
        elif cmd == P.READ_HW_SETTINGS:
            body = bytes([0, 0, 0xFF, self.toggles, 0x02, 0x00, self.sleep, self.report_rate,
                          5, 5])
            self._reply(cmd, body)
        elif cmd == P.READ_PROFILE_VERSIONS:
            v = b"".join(bytes([x & 0xFF, x >> 8]) for x in self.versions)
            self._reply(cmd, bytes([0, 0, self.active]) + v + bytes([0]))
        elif cmd == P.ACTIVATE_PROFILE:
            self.active = a[0]
            self._reply(cmd, bytes([0, 0, a[0]]))
        elif cmd == P.READ_PROFILE:
            cfg, size = a[0], a[1]
            blob = self.ram[cfg]
            n = len(blob) // size
            for i in range(n):
                self._reply(cmd, bytes([n, i, cfg]) + bytes(blob[i * size:(i + 1) * size]))
        elif cmd == P.WRITE_PROFILE_BEGIN:
            self._write = (a[0], a[1], a[2])
            self._reply(cmd, bytes([0, 0]))
        elif cmd == P.WRITE_PROFILE_PACKET:
            assert self._write, "packet without begin"
            cfg, start, count = self._write
            i = a[0]
            assert i < count, "packet index outside announced run"
            off = (start + i) * PACKET_DATA
            self.ram[cfg][off:off + PACKET_DATA] = a[1:1 + PACKET_DATA]
            self._reply(cmd, bytes([0, i]))
        elif cmd == P.SAVE_PROFILE:
            v = a[0] | a[1] << 8
            self.ram[self.active][225], self.ram[self.active][226] = a[0], a[1]
            self.flash[self.active] = bytearray(self.ram[self.active])
            self.versions[self.active] = v
            self._reply(cmd, bytes([0, 0]))
        elif cmd == P.SET_TOGGLE:
            bit = {1: 0, 2: 1, 3: 2, 4: 3, 5: 4, 6: 5, 7: 6}.get(a[0])
            if bit is not None:
                self.toggles = (self.toggles | 1 << bit) if a[1] else (self.toggles & ~(1 << bit))
            self._reply(cmd, bytes([0, 0]))
        elif cmd == P.SET_REPORT_RATE:
            self.report_rate = a[0]
            self._reply(cmd, bytes([0, 0]))
        elif cmd == P.SET_SLEEP_TIME:
            self.sleep = a[0]
            self._reply(cmd, bytes([0, 0]))
        elif cmd == P.DATA_STREAMS:
            if a[4] != 0xFF:
                self.third_party = bool(a[4])
            self._reply(cmd, bytes([0, 0]))
        elif cmd == P.RUMBLE_TEST:
            pass
        else:
            self._reply(cmd, bytes([0, 0]))

    def power_cycle(self) -> None:
        self.ram = [bytearray(p) for p in self.flash]
