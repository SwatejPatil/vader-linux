"""Profile blob: decode the known fields, edit bytes in place, compute minimal write runs.

Editing never re-encodes the whole profile. Every setter changes only the bytes that hold that
setting, so fields this project doesn't understand yet are written back exactly as read.
"""
from __future__ import annotations

from dataclasses import dataclass

PACKET_DATA = 20

BUTTONS = {
    0: "up", 1: "right", 2: "down", 3: "left", 4: "a", 5: "b", 6: "select", 7: "x", 8: "y",
    9: "start", 10: "lb", 11: "rb", 12: "lt", 13: "rt", 14: "ls", 15: "rs", 16: "c", 17: "z",
    18: "m1", 19: "m2", 20: "m3", 21: "m4", 22: "m5", 23: "m6", 24: "menu", 25: "turbo",
    27: "home", 28: "back",
}
BUTTON_IDS = {v: k for k, v in BUTTONS.items()}
VADER5_BUTTONS = ["a", "b", "x", "y", "up", "down", "left", "right", "lb", "rb", "lt", "rt",
                  "ls", "rs", "c", "z", "select", "start", "home", "menu", "turbo",
                  "m1", "m2", "m3", "m4", "m5", "m6"]
UNMAPPED, MACRO, KEYBOARD = 0xFF, 0x20, 0xFE
TURBO_MODES = {0: "off", 1: "hold", 2: "toggle"}
STICK_CURVES = {0: "default", 1: "quick", 2: "slow", 3: "custom"}
GYRO_MODES = {0: "off", 1: "left-stick", 2: "right-stick", 3: "mouse"}
GYRO_ACTIVATION = {0: "toggle", 1: "hold"}

# Offsets (format 3.x)
OFF_VERSION, OFF_PKGCOUNT = 0, 2
OFF_BUTTONS, N_BUTTON_SLOTS = 13, 32
OFF_STICKS, OFF_TRIGGERS, OFF_GYRO, OFF_VIBRATION = 109, 123, 137, 145
OFF_DATA_VERSION, OFF_NAME, NAME_BYTES = 225, 770, 20


def _signed(v: int) -> int:
    return 127 - v if v > 127 else v


class ProfileError(ValueError):
    pass


@dataclass
class ButtonSlot:
    button: str
    target: str          # button name, "macro", "keyboard" or same as button
    turbo: str
    turbo_rate: int

    @property
    def remapped(self) -> bool:
        return self.target != self.button


class Profile:
    def __init__(self, blob: bytes, cfg_id: int = 0):
        if len(blob) < OFF_NAME + NAME_BYTES:
            raise ProfileError(f"profile blob too short ({len(blob)} bytes)")
        self.cfg_id = cfg_id
        self.original = bytes(blob)
        self.data = bytearray(blob)
        if self.major != 3:
            raise ProfileError(f"unsupported profile format {self.major}.{self.minor} "
                               "(only 3.x is understood); refusing to edit")

    # --- header ---------------------------------------------------------------------------
    @property
    def major(self) -> int:
        return self.data[1]

    @property
    def minor(self) -> int:
        return self.data[0]

    @property
    def data_version(self) -> int:
        return self.data[OFF_DATA_VERSION] | self.data[OFF_DATA_VERSION + 1] << 8

    @data_version.setter
    def data_version(self, v: int) -> None:
        self.data[OFF_DATA_VERSION] = v & 0xFF
        self.data[OFF_DATA_VERSION + 1] = (v >> 8) & 0xFF

    @property
    def name(self) -> str:
        raw = bytes(self.data[OFF_NAME:OFF_NAME + NAME_BYTES])
        return raw.decode("utf-16-le", "replace").split("\0")[0].replace("￿", "")

    # --- buttons --------------------------------------------------------------------------
    def button(self, name: str) -> ButtonSlot:
        if name not in BUTTON_IDS:
            raise ProfileError(f"unknown button {name!r}")
        i = BUTTON_IDS[name]
        b0, b1, b2 = self.data[OFF_BUTTONS + 3 * i: OFF_BUTTONS + 3 * i + 3]
        if b0 == MACRO:
            target = "macro"
        elif b0 == KEYBOARD:
            target = "keyboard"
        elif b0 > MACRO:                       # 0xFF and other high values: acts as itself
            target = name
        else:
            target = BUTTONS.get(b0, f"#{b0}")
        return ButtonSlot(name, target, TURBO_MODES.get(b1, "off") if b2 else "off", b2)

    def buttons(self) -> list[ButtonSlot]:
        return [self.button(n) for n in VADER5_BUTTONS]

    def remap(self, button: str, target: str) -> None:
        """Make `button` act as `target` (a button name). `target == button` resets it."""
        if button not in BUTTON_IDS or target not in BUTTON_IDS:
            raise ProfileError(f"unknown button in {button!r} → {target!r}")
        i = BUTTON_IDS[button]
        o = OFF_BUTTONS + 3 * i
        self.data[o] = UNMAPPED if target == button else BUTTON_IDS[target]
        self.data[o + 1] = 0
        self.data[o + 2] = 0

    def set_turbo(self, button: str, mode: str, rate: int = 10) -> None:
        if mode not in TURBO_MODES.values():
            raise ProfileError(f"turbo mode must be one of {list(TURBO_MODES.values())}")
        i = BUTTON_IDS[button]
        o = OFF_BUTTONS + 3 * i
        if mode == "off":
            self.data[o + 1] = 0
            self.data[o + 2] = 0
            return
        if not 1 <= rate <= 255:
            raise ProfileError("turbo rate must be 1–255")
        if self.data[o] in (MACRO, KEYBOARD):
            raise ProfileError("can't add turbo to a macro or keyboard mapping")
        if self.data[o] == UNMAPPED:
            self.data[o] = i
        self.data[o + 1] = {v: k for k, v in TURBO_MODES.items()}[mode]
        self.data[o + 2] = rate

    # --- sticks / triggers ----------------------------------------------------------------
    def stick(self, side: str) -> dict:
        o = OFF_STICKS + (0 if side == "left" else 7)
        d = self.data[o:o + 7]
        return {"curve": STICK_CURVES.get(d[0], d[0]), "deadzone": _signed(d[1]),
                "point1": (d[2], d[3]), "point2": (d[4], d[5]), "outer": _signed(d[6])}

    def set_stick(self, side: str, deadzone: int | None = None, outer: int | None = None) -> None:
        o = OFF_STICKS + (0 if side == "left" else 7)
        if deadzone is not None:
            if not 0 <= deadzone <= 100:
                raise ProfileError("deadzone must be 0–100")
            self.data[o + 1] = deadzone
        if outer is not None:
            if not 0 <= outer <= 100:
                raise ProfileError("outer limit must be 0–100")
            self.data[o + 6] = outer

    def trigger(self, side: str) -> dict:
        o = OFF_TRIGGERS + (0 if side == "left" else 7)
        d = self.data[o:o + 7]
        return {"type": d[0], "start": d[1], "point1": (d[2], d[3]), "point2": (d[4], d[5]),
                "end": d[6]}

    def set_trigger(self, side: str, start: int | None = None, end: int | None = None) -> None:
        o = OFF_TRIGGERS + (0 if side == "left" else 7)
        for val, off in ((start, 1), (end, 6)):
            if val is not None:
                if not 0 <= val <= 255:
                    raise ProfileError("trigger values must be 0–255")
                self.data[o + off] = val

    # --- gyro -----------------------------------------------------------------------------
    def gyro(self) -> dict:
        d = self.data[OFF_GYRO:OFF_GYRO + 8]
        return {"mode": GYRO_MODES.get(d[0], d[0]),
                "activation": GYRO_ACTIVATION.get(d[2], d[2]),
                "buttons": [BUTTONS.get(d[1], None), BUTTONS.get(d[7], None)],
                "deadzone": d[3], "sensitivity": max(d[4], d[5]), "use_mode": d[6]}

    def set_gyro(self, mode: str | None = None, sensitivity: int | None = None,
                 deadzone: int | None = None) -> None:
        o = OFF_GYRO
        if mode is not None:
            inv = {v: k for k, v in GYRO_MODES.items()}
            if mode not in inv:
                raise ProfileError(f"gyro mode must be one of {list(inv)}")
            self.data[o] = inv[mode]
        if sensitivity is not None:
            if not 0 <= sensitivity <= 255:
                raise ProfileError("sensitivity must be 0–255")
            self.data[o + 4] = self.data[o + 5] = sensitivity
        if deadzone is not None:
            self.data[o + 3] = deadzone

    # --- vibration ------------------------------------------------------------------------
    def vibration(self) -> dict:
        d = self.data[OFF_VIBRATION:OFF_VIBRATION + 9]
        side = lambda k: {"on": d[k] == 0, "min": min(d[k + 1], d[k + 2]),
                          "max": max(d[k + 1], d[k + 2]), "scale": d[k + 3]}
        return {"on": d[0] == 0, "left": side(1), "right": side(5)}

    def set_vibration(self, on: bool | None = None, left_scale: int | None = None,
                      right_scale: int | None = None) -> None:
        o = OFF_VIBRATION
        if on is not None:
            self.data[o] = 0 if on else 0xFF
        for scale, k in ((left_scale, 1), (right_scale, 5)):
            if scale is not None:
                if not 0 <= scale <= 255:
                    raise ProfileError("vibration scale must be 0–255")
                self.data[o + k + 3] = scale

    # --- diffing --------------------------------------------------------------------------
    @property
    def modified(self) -> bool:
        return bytes(self.data) != self.original

    def changed_runs(self) -> list[tuple[int, list[bytes]]]:
        """Runs of consecutive 20-byte packets that differ from the original.

        Returns [(start_packet_index, [packet, ...]), ...], the same split Space Station uses.
        """
        return diff_runs(self.original, bytes(self.data))

    def summary(self) -> dict:
        return {
            "profile": self.cfg_id + 1, "name": self.name, "format": f"{self.major}.{self.minor}",
            "data_version": self.data_version,
            "buttons": {s.button: s.target for s in self.buttons() if s.remapped},
            "turbo": {s.button: f"{s.turbo}@{s.turbo_rate}" for s in self.buttons()
                      if s.turbo != "off"},
            "sticks": {"left": self.stick("left"), "right": self.stick("right")},
            "triggers": {"left": self.trigger("left"), "right": self.trigger("right")},
            "gyro": self.gyro(), "vibration": self.vibration(),
        }


def split_packets(blob: bytes) -> list[bytes]:
    return [blob[i:i + PACKET_DATA].ljust(PACKET_DATA, b"\xff")
            for i in range(0, len(blob), PACKET_DATA)]


def diff_runs(old: bytes, new: bytes) -> list[tuple[int, list[bytes]]]:
    if len(old) != len(new):
        raise ProfileError("blob length changed")
    a, b = split_packets(old), split_packets(new)
    runs, start = [], None
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            if start is None:
                start = i
        elif start is not None:
            runs.append((start, b[start:i]))
            start = None
    if start is not None:
        runs.append((start, b[start:]))
    return runs
