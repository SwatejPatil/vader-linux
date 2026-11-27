import unittest

from vaderctl import backup
from vaderctl import protocol as P
from vaderctl.device import Vader5
from vaderctl.hidraw import descriptor_uses_report_ids
from vaderctl.mock import MockVader5, default_blob
from vaderctl.profile import OFF_BUTTONS, Profile, ProfileError, diff_runs


def dev_with_mock(**kw):
    m = MockVader5(**kw)
    return Vader5(P.Link(m, timeout=0.01)), m


class Framing(unittest.TestCase):
    # These byte strings are sent by flydigi-vader5, which is tested on real hardware.
    def test_known_good_packets(self):
        self.assertEqual(P.build(0x01)[:5], bytes.fromhex("5aa5010203"))
        self.assertEqual(P.build(0xA1)[:5], bytes.fromhex("5aa5a102a3"))
        self.assertEqual(P.build(0x02)[:5], bytes.fromhex("5aa5020204"))
        self.assertEqual(P.build(0x04)[:5], bytes.fromhex("5aa5040206"))
        self.assertEqual(P.build(0x11, bytes.fromhex("ff01ffffff"))[:10],
                         bytes.fromhex("5aa51107ff01ffffff15"))

    def test_packet_size(self):
        self.assertEqual(len(P.build(0xA3, bytes([0, 20]))), 32)

    def test_forbidden(self):
        for cmd in (0x1D, 0x1F, 0xFE, 0xF0, 0xFD, 0xFF):
            with self.assertRaises(P.ProtocolError):
                P.build(cmd)

    def test_rumble_has_no_checksum(self):
        self.assertEqual(P.build(0x12, bytes([10, 20, 0, 0]))[:9],
                         bytes.fromhex("5aa512060a14000000"))


class Descriptor(unittest.TestCase):
    def test_report_id_detection(self):
        with_id = bytes.fromhex("0600ff0901a1018506")
        without = bytes.fromhex("0600ff0901a101150026ff00")
        self.assertTrue(descriptor_uses_report_ids(with_id))
        self.assertFalse(descriptor_uses_report_ids(without))


class ProfileTests(unittest.TestCase):
    def test_decode_defaults(self):
        p = Profile(default_blob("Test"))
        self.assertEqual((p.major, p.minor), (3, 2))
        self.assertEqual(p.name, "Test")
        self.assertFalse(any(s.remapped for s in p.buttons()))
        self.assertEqual(p.stick("left")["deadzone"], 5)

    def test_remap_changes_only_its_slot(self):
        p = Profile(default_blob())
        p.remap("m1", "a")
        changed = [i for i, (x, y) in enumerate(zip(p.original, p.data)) if x != y]
        m1 = OFF_BUTTONS + 3 * 18
        self.assertEqual(changed, [m1])
        self.assertEqual(p.button("m1").target, "a")
        p.remap("m1", "m1")
        self.assertFalse(p.modified)

    def test_turbo(self):
        p = Profile(default_blob())
        p.set_turbo("a", "hold", 12)
        s = p.button("a")
        self.assertEqual((s.target, s.turbo, s.turbo_rate), ("a", "hold", 12))
        p.set_turbo("a", "off")
        self.assertEqual(p.button("a").turbo, "off")

    def test_validation(self):
        p = Profile(default_blob())
        with self.assertRaises(ProfileError):
            p.set_stick("left", deadzone=101)
        with self.assertRaises(ProfileError):
            p.remap("m1", "nope")

    def test_refuses_unknown_format(self):
        blob = bytearray(default_blob())
        blob[1] = 4
        with self.assertRaises(ProfileError):
            Profile(bytes(blob))

    def test_diff_runs(self):
        a = bytes(100)
        b = bytearray(a)
        b[5] = 1          # packet 0
        b[45] = 1         # packet 2
        b[65] = 1         # packet 3
        runs = diff_runs(a, bytes(b))
        self.assertEqual([(s, len(p)) for s, p in runs], [(0, 1), (2, 2)])


class DeviceFlows(unittest.TestCase):
    def test_info(self):
        dev, _ = dev_with_mock()
        i = dev.info()
        self.assertEqual(i.device_type, 130)
        self.assertEqual(i.firmware, "1.2.3.4")

    def test_refuses_other_devices(self):
        dev, m = dev_with_mock(device_type=149)       # Apex 6
        p = dev.read_profile(0)
        p.remap("m1", "a")
        with self.assertRaises(P.ProtocolError):
            dev.write_profile(p)
        self.assertNotIn(0xA4, [s[2] for s in m.sent])

    def test_write_is_live_until_saved(self):
        dev, m = dev_with_mock()
        p = dev.read_profile(0)
        p.remap("m1", "a")
        self.assertEqual(dev.write_profile(p), 1)
        self.assertEqual(dev.read_profile(0).button("m1").target, "a")
        m.power_cycle()
        self.assertEqual(dev.read_profile(0).button("m1").target, "m1")

    def test_save_persists(self):
        dev, m = dev_with_mock()
        p = dev.read_profile(0)
        p.set_stick("right", deadzone=9)
        dev.write_profile(p)
        v = dev.save_active_profile()
        m.power_cycle()
        self.assertEqual(dev.read_profile(0).stick("right")["deadzone"], 9)
        self.assertEqual(dev.profile_versions()[1][0], v)

    def test_only_changed_packets_are_sent(self):
        dev, m = dev_with_mock()
        p = dev.read_profile(0)
        p.remap("m1", "a")
        m.sent.clear()
        dev.write_profile(p, verify=False)
        self.assertEqual([s[2] for s in m.sent if s[2] != P.INFO], [0xA4, 0xA5])

    def test_retry_on_lost_reply(self):
        dev, m = dev_with_mock()
        m.drop_next = 1
        self.assertEqual(dev.info().device_type, 130)

    def test_hardware_settings(self):
        dev, m = dev_with_mock()
        dev.set_toggle("quick-switch", True)
        dev.set_report_rate(1000)
        s = dev.hardware_settings()
        self.assertTrue(s.toggles["quick-switch"])
        self.assertEqual(s.report_rate_hz, 1000)

    def test_backup_restore_roundtrip(self):
        dev, m = dev_with_mock()
        snap = backup.snapshot(dev)
        for cfg in (0, 2):
            dev.activate_profile(cfg)
            p = dev.read_profile(cfg)
            p.remap("m2", "b")
            dev.write_profile(p)
            dev.save_active_profile()
        dev.activate_profile(1)
        written = backup.restore(dev, snap)
        # 2 packets each: the remapped slot, and the data-version bytes a save rewrote
        self.assertEqual(written, {0: 2, 1: 0, 2: 2, 3: 0})
        for cfg in range(4):
            got = bytearray(dev.read_profile_blob(cfg))
            want = bytearray.fromhex(snap["profiles"][str(cfg)])
            got[225:227] = want[225:227] = b"\0\0"     # saving always issues a new version
            self.assertEqual(got, want)
        self.assertEqual(m.active, 1)


if __name__ == "__main__":
    unittest.main()
