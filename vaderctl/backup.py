"""Snapshot and restore all four onboard profiles as raw bytes (lossless)."""
from __future__ import annotations

import json
import time
from pathlib import Path

from .device import Vader5
from .profile import Profile

FORMAT = "vader-linux-backup/1"
DEFAULT_DIR = Path.home() / ".local" / "share" / "vader-linux" / "backups"


def snapshot(dev: Vader5) -> dict:
    info = dev.info()
    active, versions = dev.profile_versions()
    hw = dev.hardware_settings()
    return {
        "format": FORMAT,
        "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "device": {"type": info.device_type, "model": info.model, "mac": info.mac,
                   "firmware": info.firmware, "dongle": info.dongle},
        "active_profile": active,
        "profile_versions": versions,
        "hardware_settings_raw": hw.raw.hex(),
        "profiles": {str(i): dev.read_profile_blob(i).hex() for i in range(4)},
    }


def save(snap: dict, directory: Path = DEFAULT_DIR) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"vader5-{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(snap, indent=2))
    return path


def load(path: Path) -> dict:
    snap = json.loads(Path(path).read_text())
    if snap.get("format") != FORMAT:
        raise ValueError(f"{path} is not a vader-linux backup")
    return snap


def restore(dev: Vader5, snap: dict, profiles: list[int] | None = None) -> dict[int, int]:
    """Write saved profile bytes back. Returns {profile: packets_written}.

    Each profile is written while it is the active one and saved to flash, then the
    originally active profile is re-activated.
    """
    dev.require_supported()
    active_before, _ = dev.profile_versions()
    written = {}
    for cfg in profiles if profiles is not None else range(4):
        saved = bytes.fromhex(snap["profiles"][str(cfg)])
        current = Profile(dev.read_profile_blob(cfg), cfg)
        if len(saved) != len(current.data):
            raise ValueError(f"profile {cfg}: backup size {len(saved)} ≠ device {len(current.data)}")
        current.data[:] = saved
        if not current.modified:
            written[cfg] = 0
            continue
        dev.activate_profile(cfg)
        written[cfg] = dev.write_profile(current)
        dev.save_active_profile()
    dev.activate_profile(active_before)
    return written
