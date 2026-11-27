"""High-level Vader 5 Pro operations on top of protocol.Link."""
from __future__ import annotations

import random
from dataclasses import dataclass, field

from . import protocol as P
from .profile import PACKET_DATA, Profile

REPORT_RATES = {1: 1000, 2: 500, 4: 250, 8: 125}
TOGGLES = {  # name: (0x13 id, reply byte, bit)
    "quick-switch": (1, 6, 0), "xbox-home": (2, 6, 1), "gyro-debounce": (3, 6, 2),
    "mapping-switch": (4, 6, 3), "stick-debounce": (5, 6, 4), "stick-autocal": (6, 6, 5),
    "stick-rebound": (7, 6, 6), "audio": (10, 8, 1),
}
TOGGLE_USABLE = {"quick-switch": (5, 0), "xbox-home": (5, 1), "gyro-debounce": (5, 2),
                 "mapping-switch": (5, 3), "stick-debounce": (5, 4), "stick-autocal": (5, 5),
                 "stick-rebound": (5, 6), "audio": (7, 1)}
SUPPORTED_DEVICE_TYPES = {130: "Vader 5 Pro", 144: "Vader 5 Pro (DBZ)", 145: "Vader 5 Pro (HK3)"}
APP_TAG = "vader-linux"


def _ver(b0: int, b1: int) -> str | None:
    parts = (b0 >> 4, b0 & 0xF, b1 >> 4, b1 & 0xF)
    return None if not any(parts) else ".".join(map(str, parts))


@dataclass
class DeviceInfo:
    device_type: int
    model: str
    connection: int
    mac: str
    battery: int
    firmware: str | None
    dongle: str | None
    raw: bytes = field(repr=False, default=b"")


@dataclass
class HardwareSettings:
    toggles: dict[str, bool]
    sleep_time: int
    report_rate_hz: int | None
    stick_precision: int
    stick_sensitivity: int
    raw: bytes = field(repr=False, default=b"")


class Vader5:
    def __init__(self, link: P.Link):
        self.link = link
        self._info: DeviceInfo | None = None

    # --- reads ----------------------------------------------------------------------------
    def info(self) -> DeviceInfo:
        d = self.link.request(P.INFO)
        n = 5 if d[4] < d[3] else 4
        dtype = d[n]
        mac = ":".join(f"{x:02X}" for x in reversed(d[n + 2:n + 6]))
        battery = d[n + 6]
        battery = 6 if battery >> 4 == 1 else battery & 0xF
        fw_at = n + 10
        self._info = DeviceInfo(dtype, SUPPORTED_DEVICE_TYPES.get(dtype, f"unknown ({dtype})"),
                                d[n + 1], mac, battery, _ver(d[fw_at], d[fw_at + 1]),
                                _ver(d[fw_at + 2], d[fw_at + 3]), bytes(d))
        return self._info

    def require_supported(self) -> DeviceInfo:
        info = self._info or self.info()
        if info.device_type not in SUPPORTED_DEVICE_TYPES:
            raise P.ProtocolError(f"device type {info.device_type} is not a Vader 5 Pro; "
                                  "refusing to write")
        return info

    def hardware_settings(self) -> HardwareSettings:
        d = self.link.request(P.READ_HW_SETTINGS)
        toggles = {}
        for name, (_id, byte, bit) in TOGGLES.items():
            ub, ubit = TOGGLE_USABLE[name]
            if d[ub] >> ubit & 1:
                toggles[name] = bool(d[byte] >> bit & 1)
        return HardwareSettings(toggles, d[9], REPORT_RATES.get(d[10]), d[11], d[12], bytes(d))

    def profile_versions(self) -> tuple[int, list[int]]:
        d = self.link.request(P.READ_PROFILE_VERSIONS)
        active = d[5] - 4 if 3 < d[5] <= 7 else (d[5] if d[5] <= 3 else 0)
        versions = [d[6 + 2 * i] | d[7 + 2 * i] << 8 for i in range(4)]
        return active, versions

    def read_profile_blob(self, cfg_id: int) -> bytes:
        if not 0 <= cfg_id <= 3:
            raise ValueError("profile must be 0–3")
        parts = self.link.request_multipart(P.READ_PROFILE, bytes([cfg_id, PACKET_DATA]))
        return b"".join(p[6:6 + PACKET_DATA] for p in parts)

    def read_profile(self, cfg_id: int) -> Profile:
        return Profile(self.read_profile_blob(cfg_id), cfg_id)

    # --- writes ---------------------------------------------------------------------------
    def write_profile(self, profile: Profile, verify: bool = True) -> int:
        """Send only the changed packets. Live immediately, not yet saved to flash.

        Returns the number of packets written.
        """
        self.require_supported()
        runs = profile.changed_runs()
        written = 0
        for start, packets in runs:
            self.link.request(P.WRITE_PROFILE_BEGIN,
                              bytes([profile.cfg_id, start, len(packets), PACKET_DATA]))
            for i, pkt in enumerate(packets):
                self.link.request(P.WRITE_PROFILE_PACKET, bytes([i]) + pkt)
                written += 1
        if verify and runs:
            back = self.read_profile_blob(profile.cfg_id)
            if back != bytes(profile.data):
                bad = [i for i in range(0, len(back), PACKET_DATA)
                       if back[i:i + PACKET_DATA] != bytes(profile.data[i:i + PACKET_DATA])]
                raise P.ProtocolError(f"read-back mismatch in packets {[b // 20 for b in bad]}")
        profile.original = bytes(profile.data)
        return written

    def save_active_profile(self) -> int:
        """Store the active profile in flash. Returns the new data version."""
        self.require_supported()
        _active, versions = self.profile_versions()
        new = random.randrange(1, 0xFFFF)
        while new in versions:
            new = random.randrange(1, 0xFFFF)
        self.link.request(P.SAVE_PROFILE, bytes([new & 0xFF, new >> 8]))
        return new

    def activate_profile(self, cfg_id: int) -> None:
        if not 0 <= cfg_id <= 3:
            raise ValueError("profile must be 0–3")
        self.link.request(P.ACTIVATE_PROFILE, bytes([cfg_id]))

    def set_toggle(self, name: str, on: bool) -> None:
        self.require_supported()
        self.link.request(P.SET_TOGGLE, bytes([TOGGLES[name][0], 1 if on else 0]))

    def set_report_rate(self, hz: int) -> None:
        self.require_supported()
        inv = {v: k for k, v in REPORT_RATES.items()}
        if hz not in inv:
            raise ValueError(f"report rate must be one of {sorted(inv)}")
        self.link.request(P.SET_REPORT_RATE, bytes([inv[hz]]))

    def set_sleep_time(self, value: int) -> None:
        self.require_supported()
        if not 0 <= value <= 255:
            raise ValueError("sleep time must be 0–255")
        self.link.request(P.SET_SLEEP_TIME, bytes([value]))

    def set_third_party_control(self, on: bool) -> None:
        """Space Station's 'allow third-party apps to take over' switch (paddles/gyro in Steam)."""
        self.require_supported()
        self.link.request(P.DATA_STREAMS, bytes([0xFF, 0xFF, 0xFF, 0xFF, 1 if on else 0]))

    def rumble_test(self, left: int, right: int, trig_left: int = 0, trig_right: int = 0) -> None:
        self.link.send(P.RUMBLE_TEST, bytes([left, right, trig_left, trig_right]))
