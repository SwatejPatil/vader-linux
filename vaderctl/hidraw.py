"""Find and talk to the Vader 5 Pro configuration interface through Linux hidraw."""
from __future__ import annotations

import errno
import os
import select
from dataclasses import dataclass
from pathlib import Path

VENDOR_ID = 0x37D7
PRODUCT_IDS = {0x2401: "Vader 5 Pro (2.4 GHz dongle)"}
CONFIG_INTERFACE = 1
REPORT_SIZE = 32
SYSFS_HIDRAW = Path("/sys/class/hidraw")


@dataclass(frozen=True)
class HidrawInfo:
    node: str          # /dev/hidrawN
    vendor: int
    product: int
    interface: int
    name: str
    descriptor: bytes

    @property
    def uses_report_ids(self) -> bool:
        return descriptor_uses_report_ids(self.descriptor)


def descriptor_uses_report_ids(desc: bytes) -> bool:
    """True if a HID report descriptor declares any Report ID item (tag 0x85)."""
    i = 0
    while i < len(desc):
        prefix = desc[i]
        if prefix == 0xFE:                      # long item
            if i + 1 >= len(desc):
                break
            i += 3 + desc[i + 1]
            continue
        size = (0, 1, 2, 4)[prefix & 0x03]
        if prefix & 0xFC == 0x84:               # Global item: Report ID
            return True
        i += 1 + size
    return False


def _read_uevent(path: Path) -> dict[str, str]:
    out = {}
    try:
        for line in path.read_text().splitlines():
            key, _, value = line.partition("=")
            out[key] = value
    except OSError:
        pass
    return out


def enumerate_devices(sysfs: Path = SYSFS_HIDRAW) -> list[HidrawInfo]:
    """All hidraw nodes that belong to a supported Flydigi receiver."""
    found = []
    if not sysfs.exists():
        return found
    for entry in sorted(sysfs.iterdir()):
        ev = _read_uevent(entry / "device" / "uevent")
        hid_id = ev.get("HID_ID", "")
        try:
            _bus, vid, pid = (int(x, 16) for x in hid_id.split(":"))
        except ValueError:
            continue
        if vid != VENDOR_ID or pid not in PRODUCT_IDS:
            continue
        phys = ev.get("HID_PHYS", "")
        iface = -1
        if "/input" in phys:
            try:
                iface = int(phys.rsplit("/input", 1)[1])
            except ValueError:
                pass
        try:
            desc = (entry / "device" / "report_descriptor").read_bytes()
        except OSError:
            desc = b""
        found.append(HidrawInfo(f"/dev/{entry.name}", vid, pid, iface,
                                ev.get("HID_NAME", PRODUCT_IDS[pid]), desc))
    return found


def find_config_interface(sysfs: Path = SYSFS_HIDRAW) -> HidrawInfo | None:
    for dev in enumerate_devices(sysfs):
        if dev.interface == CONFIG_INTERFACE:
            return dev
    return None


class HidrawTransport:
    """Raw 32-byte report I/O on one hidraw node."""

    def __init__(self, info: HidrawInfo, report_id: int | None = None):
        self.info = info
        # Space Station prefixes report ID 6. On hidraw that byte must only be written when the
        # descriptor uses report IDs; otherwise the kernel would send it as data.
        if report_id is None:
            report_id = 0x06 if info.uses_report_ids else None
        self.report_id = report_id
        try:
            self.fd = os.open(info.node, os.O_RDWR | os.O_NONBLOCK)
        except PermissionError as e:
            raise PermissionError(
                f"No permission to open {info.node}. Install the udev rule "
                "(see README) and replug the receiver.") from e

    def write(self, payload: bytes) -> None:
        """payload starts at the 0x5a magic byte."""
        body = bytes(payload[:REPORT_SIZE]).ljust(REPORT_SIZE, b"\0")
        data = (bytes([self.report_id]) + body) if self.report_id is not None else body
        os.write(self.fd, data)

    def read(self, timeout: float) -> bytes | None:
        r, _, _ = select.select([self.fd], [], [], timeout)
        if not r:
            return None
        try:
            return os.read(self.fd, 64)
        except OSError as e:
            if e.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                return None
            raise

    def drain(self) -> None:
        while self.read(0) is not None:
            pass

    def close(self) -> None:
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
