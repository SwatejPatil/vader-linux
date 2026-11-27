"""vaderctl: configure a Flydigi Vader 5 Pro from Linux."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__, backup
from . import protocol as P
from .device import REPORT_RATES, TOGGLES, Vader5
from .hidraw import HidrawTransport, enumerate_devices, find_config_interface
from .profile import BUTTON_IDS, VADER5_BUTTONS, Profile, ProfileError

WRITE_CMDS = {P.WRITE_PROFILE_BEGIN, P.WRITE_PROFILE_PACKET, P.SAVE_PROFILE, P.ACTIVATE_PROFILE,
              P.SET_TOGGLE, P.SET_REPORT_RATE, P.SET_SLEEP_TIME, P.DATA_STREAMS, P.RUMBLE_TEST}


class DryRunLink(P.Link):
    """Reads go to the device; writes are printed instead of sent."""

    def send(self, cmd, args=b""):
        if cmd in WRITE_CMDS:
            print(f"[dry-run] would send {P.build(cmd, args)[:28].hex(' ')}")
            return
        super().send(cmd, args)

    def request(self, cmd, args=b"", accept=None):
        if cmd in WRITE_CMDS:
            self.send(cmd, args)
            return P.MAGIC + bytes([cmd]) + bytes(29)
        return super().request(cmd, args, accept)


def die(msg: str, code: int = 1):
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(code)


def open_device(args) -> Vader5:
    log = (lambda s: print(s, file=sys.stderr)) if args.trace else None
    if args.mock:
        from .mock import MockVader5
        transport = MockVader5()
    else:
        info = find_config_interface()
        if info is None:
            die("no Vader 5 Pro receiver found (is the 2.4 GHz dongle plugged in and the "
                "controller on?). `vaderctl list` shows what was detected.")
        transport = HidrawTransport(info)
        transport.drain()
    link_cls = DryRunLink if args.dry_run else P.Link
    return Vader5(link_cls(transport, log=log))


def _auto_backup(dev: Vader5, args) -> None:
    if args.mock or args.dry_run or args.no_backup:
        return
    path = backup.save(backup.snapshot(dev))
    print(f"backup of all profiles: {path}")


def _edit_active(dev: Vader5, args, edit) -> None:
    dev.require_supported()
    active, _ = dev.profile_versions()
    target = active if args.profile is None else args.profile
    _auto_backup(dev, args)
    if target != active:
        print(f"activating profile {target + 1} (was {active + 1})")
        dev.activate_profile(target)
    prof = dev.read_profile(target)
    try:
        edit(prof)
    except ProfileError as e:
        die(str(e))
    if not prof.modified:
        print("nothing to change")
        return
    n = dev.write_profile(prof, verify=not args.dry_run)
    print(f"profile {target + 1}: wrote {n} packet(s), active now")
    if args.save:
        v = dev.save_active_profile()
        print(f"saved to controller memory (version {v:#06x})")
    else:
        print("not saved yet: it lasts until the controller turns off. "
              "Run `vaderctl save` (or add --save) to keep it.")


# --- commands ------------------------------------------------------------------------------

def cmd_list(args):
    devs = enumerate_devices()
    if not devs:
        print("no Flydigi receivers found")
    for d in devs:
        role = "config" if d.interface == 1 else "other"
        print(f"{d.node}  {d.vendor:04x}:{d.product:04x}  interface {d.interface} ({role})  "
              f"report IDs: {'yes' if d.uses_report_ids else 'no'}  {d.name}")


def cmd_probe(args):
    """Read-only hardware check: nothing is written to the controller."""
    ok = True

    def check(label, fn):
        nonlocal ok
        try:
            print(f"  ✓ {label}: {fn()}")
        except Exception as e:  # noqa: BLE001 - report everything
            ok = False
            print(f"  ✗ {label}: {e}")

    if not args.mock:
        info = find_config_interface()
        print(f"receiver: {info.node if info else 'not found'}")
        if info is None:
            sys.exit(1)
        print(f"  report descriptor uses report IDs: {info.uses_report_ids} "
              f"→ packets are sent {'with' if info.uses_report_ids else 'without'} the 0x06 prefix")
    dev = open_device(args)
    check("device info", lambda: (lambda i: f"{i.model}, firmware {i.firmware}, "
                                            f"receiver firmware {i.dongle or 'not reported'}")(dev.info()))
    check("hardware settings", lambda: (lambda h: f"{h.report_rate_hz or 'default'} Hz, sleep {h.sleep_time}, "
                                                  f"toggles {h.toggles}")(dev.hardware_settings()))
    check("profile versions", lambda: (lambda r: f"active {r[0] + 1}, versions "
                                                 f"{[hex(v) for v in r[1]]}")(dev.profile_versions()))
    for cfg in range(4):
        def read(cfg=cfg):
            blob = dev.read_profile_blob(cfg)
            p = Profile(blob, cfg)
            remaps = {s.button: s.target for s in p.buttons() if s.remapped}
            return (f"{len(blob)} bytes, format {p.major}.{p.minor}, name “{p.name}”, "
                    f"remaps {remaps or 'none'}")
        check(f"profile {cfg + 1}", read)
    print("all reads OK — safe to try a write" if ok else
          "some reads failed — don't write yet; send the output above (try again with --trace)")
    sys.exit(0 if ok else 1)


def cmd_info(args):
    dev = open_device(args)
    i = dev.info()
    print(f"model:     {i.model} (type {i.device_type})\nfirmware:  {i.firmware}\n"
          f"receiver:  {i.dongle or 'not reported'}\nbattery:   {i.battery}\nMAC:       {i.mac}")
    active, versions = dev.profile_versions()
    print(f"profile:   {active + 1} active  (versions {[hex(v) for v in versions]})")


def cmd_settings(args):
    dev = open_device(args)
    s = dev.hardware_settings()
    print(f"report rate: {s.report_rate_hz or 'default'} Hz\nsleep time:  {s.sleep_time}\n"
          f"stick precision: {s.stick_precision}   stick sensitivity: {s.stick_sensitivity}")
    for k, v in s.toggles.items():
        print(f"  {k:15} {'on' if v else 'off'}")


def cmd_profile(args):
    dev = open_device(args)
    cfg = args.n - 1 if args.n else dev.profile_versions()[0]
    prof = dev.read_profile(cfg)
    if args.json:
        print(json.dumps(prof.summary(), indent=2))
        return
    s = prof.summary()
    print(f"profile {cfg + 1} “{s['name']}”  format {s['format']}")
    print("remapped buttons: " + (", ".join(f"{k}→{v}" for k, v in s["buttons"].items())
                                  or "none"))
    if s["turbo"]:
        print("turbo: " + ", ".join(f"{k} {v}" for k, v in s["turbo"].items()))
    for side in ("left", "right"):
        st = s["sticks"][side]
        print(f"{side} stick: curve {st['curve']}, deadzone {st['deadzone']}, "
              f"outer {st['outer']}")
    for side in ("left", "right"):
        t = s["triggers"][side]
        print(f"{side} trigger: start {t['start']}, end {t['end']}")
    g = s["gyro"]
    print(f"gyro: {g['mode']} ({g['activation']}), sensitivity {g['sensitivity']}")
    v = s["vibration"]
    print(f"vibration: {'on' if v['on'] else 'off'}, left scale {v['left']['scale']}, "
          f"right scale {v['right']['scale']}")


def cmd_dump(args):
    dev = open_device(args)
    blob = dev.read_profile_blob(args.n - 1)
    for i in range(0, len(blob), 20):
        print(f"{i // 20:3d} @{i:4d}  {blob[i:i + 20].hex(' ')}")


def cmd_backup(args):
    dev = open_device(args)
    snap = backup.snapshot(dev)
    if args.mock:
        print(json.dumps(snap)[:300] + " …")
        return
    print(backup.save(snap, Path(args.dir) if args.dir else backup.DEFAULT_DIR))


def cmd_restore(args):
    snap = backup.load(Path(args.file))
    if not args.yes:
        die("restoring overwrites the controller's profiles; re-run with --yes")
    dev = open_device(args)
    profiles = [args.profile] if args.profile is not None else None
    _auto_backup(dev, args)
    for cfg, n in backup.restore(dev, snap, profiles).items():
        print(f"profile {cfg + 1}: {n} packet(s) written")


def cmd_remap(args):
    open_dev = open_device(args)
    _edit_active(open_dev, args, lambda p: p.remap(args.button, args.target))


def cmd_reset_button(args):
    _edit_active(open_device(args), args, lambda p: p.remap(args.button, args.button))


def cmd_turbo(args):
    _edit_active(open_device(args), args, lambda p: p.set_turbo(args.button, args.mode, args.rate))


def cmd_stick(args):
    _edit_active(open_device(args), args,
                 lambda p: p.set_stick(args.side, args.deadzone, args.outer))


def cmd_trigger(args):
    _edit_active(open_device(args), args, lambda p: p.set_trigger(args.side, args.start, args.end))


def cmd_gyro(args):
    _edit_active(open_device(args), args,
                 lambda p: p.set_gyro(args.mode, args.sensitivity, args.deadzone))


def cmd_vibration(args):
    on = None if args.state is None else args.state == "on"
    _edit_active(open_device(args), args,
                 lambda p: p.set_vibration(on, args.left_scale, args.right_scale))


def cmd_save(args):
    dev = open_device(args)
    print(f"saved active profile (version {dev.save_active_profile():#06x})")


def cmd_activate(args):
    open_device(args).activate_profile(args.n - 1)
    print(f"profile {args.n} active")


def cmd_toggle(args):
    open_device(args).set_toggle(args.name, args.state == "on")
    print(f"{args.name}: {args.state}")


def cmd_report_rate(args):
    open_device(args).set_report_rate(args.hz)
    print(f"report rate: {args.hz} Hz")


def cmd_sleep(args):
    open_device(args).set_sleep_time(args.value)
    print(f"sleep time: {args.value}")


def cmd_third_party(args):
    open_device(args).set_third_party_control(args.state == "on")
    print(f"third-party control: {args.state}")


def cmd_rumble(args):
    import time
    dev = open_device(args)
    dev.rumble_test(args.left, args.right, args.trigger_left, args.trigger_right)
    time.sleep(args.ms / 1000)
    dev.rumble_test(0, 0, 0, 0)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="vaderctl", description=__doc__)
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--mock", action="store_true", help="use a simulated controller")
    p.add_argument("--trace", action="store_true", help="print every packet")
    p.add_argument("--dry-run", action="store_true", help="read from the controller, print writes")
    p.add_argument("--no-backup", action="store_true", help="skip the automatic backup")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, help_):
        sp = sub.add_parser(name, help=help_)
        sp.set_defaults(fn=fn)
        return sp

    def editing(sp):
        sp.add_argument("--profile", type=lambda s: int(s) - 1, help="profile 1–4 (default: active)")
        sp.add_argument("--save", action="store_true", help="also save to controller memory")
        return sp

    add("list", cmd_list, "show detected receivers")
    add("probe", cmd_probe, "read-only check that everything works (run this first)")
    add("info", cmd_info, "controller model, firmware, battery, active profile")
    add("settings", cmd_settings, "report rate, sleep time and hardware toggles")
    sp = add("profile", cmd_profile, "show a profile")
    sp.add_argument("n", nargs="?", type=int, choices=range(1, 5))
    sp.add_argument("--json", action="store_true")
    sp = add("dump", cmd_dump, "raw profile bytes (for debugging)")
    sp.add_argument("n", type=int, choices=range(1, 5))
    sp = add("backup", cmd_backup, "save all four profiles to a file")
    sp.add_argument("--dir")
    sp = add("restore", cmd_restore, "write a backup back to the controller")
    sp.add_argument("file")
    sp.add_argument("--profile", type=lambda s: int(s) - 1)
    sp.add_argument("--yes", action="store_true")

    names = sorted(BUTTON_IDS, key=lambda n: VADER5_BUTTONS.index(n) if n in VADER5_BUTTONS else 99)
    sp = editing(add("remap", cmd_remap, "make a button act as another (e.g. remap m1 a)"))
    sp.add_argument("button", choices=names)
    sp.add_argument("target", choices=names)
    sp = editing(add("reset-button", cmd_reset_button, "undo a remap"))
    sp.add_argument("button", choices=names)
    sp = editing(add("turbo", cmd_turbo, "turbo on a button"))
    sp.add_argument("button", choices=names)
    sp.add_argument("mode", choices=["off", "hold", "toggle"])
    sp.add_argument("--rate", type=int, default=10)
    sp = editing(add("stick", cmd_stick, "stick deadzone / outer limit (0–100)"))
    sp.add_argument("side", choices=["left", "right"])
    sp.add_argument("--deadzone", type=int)
    sp.add_argument("--outer", type=int)
    sp = editing(add("trigger", cmd_trigger, "trigger start / end points (0–255)"))
    sp.add_argument("side", choices=["left", "right"])
    sp.add_argument("--start", type=int)
    sp.add_argument("--end", type=int)
    sp = editing(add("gyro", cmd_gyro, "gyro mode and sensitivity"))
    sp.add_argument("--mode", choices=["off", "left-stick", "right-stick", "mouse"])
    sp.add_argument("--sensitivity", type=int)
    sp.add_argument("--deadzone", type=int)
    sp = editing(add("vibration", cmd_vibration, "grip vibration on/off and strength"))
    sp.add_argument("state", nargs="?", choices=["on", "off"])
    sp.add_argument("--left-scale", type=int)
    sp.add_argument("--right-scale", type=int)

    add("save", cmd_save, "save the active profile to controller memory")
    sp = add("activate", cmd_activate, "switch to profile 1–4")
    sp.add_argument("n", type=int, choices=range(1, 5))
    sp = add("toggle", cmd_toggle, "hardware toggles")
    sp.add_argument("name", choices=sorted(TOGGLES))
    sp.add_argument("state", choices=["on", "off"])
    sp = add("report-rate", cmd_report_rate, "polling rate")
    sp.add_argument("hz", type=int, choices=sorted(REPORT_RATES.values()))
    sp = add("sleep", cmd_sleep, "auto-sleep time (raw value)")
    sp.add_argument("value", type=int)
    sp = add("third-party", cmd_third_party,
             "let other apps (Steam Input) see paddles and gyro")
    sp.add_argument("state", choices=["on", "off"])
    sp = add("rumble", cmd_rumble, "test the motors briefly")
    sp.add_argument("--left", type=int, default=128)
    sp.add_argument("--right", type=int, default=128)
    sp.add_argument("--trigger-left", type=int, default=0)
    sp.add_argument("--trigger-right", type=int, default=0)
    sp.add_argument("--ms", type=int, default=400)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        args.fn(args)
    except (P.ProtocolError, PermissionError, ValueError) as e:
        die(str(e))


if __name__ == "__main__":
    main()
