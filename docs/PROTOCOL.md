# Flydigi Vader 5 Pro configuration protocol

Status legend: ✅ confirmed on hardware · 🔎 derived from the Windows app, not yet confirmed on hardware.
Reads, writes, saving and restore are confirmed on hardware; see the checklist at the bottom.

Derived for interoperability from Flydigi Space Station **4.2.3.1** (Windows, released 2026-10-30).
How it was recovered is in [RESEARCH.md](RESEARCH.md). No Flydigi code is included in this project.

## Device

| | |
|---|---|
| USB | `37d7:2401` (2.4 GHz dongle) |
| Internal device code | `f5`, device type `130` (`144`/`145` are licensed editions) |
| Config channel | HID interface **1**, 32-byte reports (EP6 OUT / EP2 IN) |
| Protocol family | Flydigi "new XInput" protocol (also Apex 5 `k5`, Apex 6 `k6`) |

On Linux the config channel is the hidraw node whose `HID_PHYS` ends in `/input1`.

## Packet format

Host → controller (32 bytes, zero-padded):

```
[RID] 5a a5 CMD LEN ARG0 ARG1 … SUM 00…
```

* `RID` is the HID report ID **0x06**. Space Station always sends it. Whether it must be
  written on Linux depends on whether the interface's report descriptor uses report IDs
  (vader-linux reads the descriptor and decides; see `hidraw.py`).
* `LEN` counts `CMD`, `LEN` and the arguments, i.e. `LEN = 2 + len(args)`.
* `SUM` = low byte of `CMD + LEN + ARG0 + …` (everything from `CMD`, `LEN` bytes long),
  placed directly after the last argument.
  Exception: `0x12` (rumble test) is sent without a checksum by Space Station.

Controller → host (32 bytes, no report ID):

```
5a a5 CMD …
```

A reply is matched to its command by `byte[2] == CMD`.
Reports with `byte[2] == 0xEF` are the extended input stream (sticks, buttons, IMU), not replies.

## Commands

Safe (used by this project):

| CMD | Name | Args | Reply |
|---|---|---|---|
| `01` | Device info / heartbeat | — | device type, connection, MAC, battery, firmware versions (below) |
| `02` | Read nickname | — | |
| `03` | Read hardware settings | — | toggles + sleep/report rate/stick precision/sensitivity (below) |
| `04` | Read UID | — | |
| `07` | Probe config protocol version | — | |
| `10` | Read raw-data report status | — | |
| `11` | Data streams | 5 bytes: controller-data, raw-data, keyboard, mouse, third-party-control; each `1` on, `0` off, `ff` leave unchanged | |
| `12` | Rumble test | `L R tL tR` motor levels 0–255 (no checksum) | |
| `13` | Set hardware toggle | `ID VALUE` (IDs below) | |
| `14` | Set report rate | `1`=1000 Hz, `2`=500, `4`=250, `8`=125 | |
| `15` | Set stick precision | value | |
| `16` | Set stick sensitivity | value | |
| `17` | Set sleep time | value | |
| `18` | Set nickname | | |
| `1c` | Acquire / release control | `1|0` + ASCII tag (≤ 20 bytes) | `byte[5] == 1` → granted |
| `a1` | Read profile versions | — | `byte[5]` active profile, `byte[6..13]` 4 × u16 LE data versions, `byte[14]` active Switch-mode profile |
| `a2` | Activate profile | `cfgId` (0–3) | |
| `a3` | Read profile | `cfgId`, `20` (packet size) | multi-part, see below |
| `a4` | Begin profile write | `cfgId`, `startIndex`, `packetCount`, `20` | |
| `a5` | Profile write packet | `index`, 20 data bytes | |
| `a6` | Save active profile to flash | `version` u16 LE (new random value ≠ current) | |
| `a7` | Read LED config | `cfgId`, `20` | |
| `a8` / `a9` | Write LED config (begin / packet) | like `a4` / `a5` | |
| `ab` | Save Switch-mode profile | `version` u16 LE, `cfgId` | |
| `ac` / `ad` / `ae` | Read / write macros | | |
| `af` | Reset profile to default | `cfgId` | |

**Never sent by this project** (hard-blocked in `protocol.py`): `1d` restart, `1f` enter firmware
upgrade mode, `fe` write device type (changes the edition/SKU), `f0`–`ff` factory test, calibration
and recovery commands.

### Multi-part replies (`a3`, `a7`)

Each reply carries `byte[3]` = total parts, `byte[4]` = this part's index, `byte[5]` = cfgId,
`byte[6..25]` = 20 data bytes. The last part has `byte[3] == byte[4] + 1`.
Concatenate the data bytes in index order to get the profile blob.

### Writing a profile

1. Read the profile (`a3`) and keep the original blob.
2. Change bytes in a copy.
3. Split both into 20-byte packets and find runs of packets that differ.
4. For each run: `a4 cfgId startIndex runLength 20`, then one `a5 i <20 bytes>` per packet
   (`i` counts from 0 within the run). Wait for each reply before sending the next.
   Changes take effect immediately but live only in RAM.
5. `a6 <new random u16>` makes them permanent. Space Station also stores that number in the blob
   (bytes 225–226) and compares it with the `a1` versions to know when its cache is stale.

## Profile blob (format 3.x)

`byte[1]` = major format (3), `byte[0]` = minor (0–2). Format 3.2 = `0x0302` = 770.
Unused bytes are `0xFF`.

| Offset | Size | Field |
|---|---|---|
| 0–1 | 2 | format version (LE) |
| 2 | 1 | package count |
| 3–12 | 10 | legacy LED bytes |
| 13–108 | 96 | button table: 32 slots × 3 bytes, slot *n* = physical button *n* |
| 109–122 | 14 | sticks: left, right × 7 bytes |
| 123–136 | 14 | triggers: left, right × 7 bytes |
| 137–144 | 8 | gyro (motion) |
| 145–153 | 9 | grip vibration |
| 154–182 | 29 | trigger vibration |
| 183–184 | 2 | wheel |
| 185–224 | 40 | adaptive trigger (2 × 20) |
| 225–226 | 2 | data version (LE) |
| 230–767 | 538 | macros (only when minor < 2; 3.2 uses `ac`/`ad`/`ae`) |
| 770–789 | 20 | profile name, UTF-16LE |
| 790–813 | 24 | 3.1+: stick curve points, circularity, outer edge |
| 820–824 | 5 | 3.1+ (format < 770): macro intervals ×10 ms |
| 830–835 | 6 | 3.1+: gyro smoothing curve |

### Button IDs

`0` Up · `1` Right · `2` Down · `3` Left · `4` A · `5` B · `6` Select/View · `7` X · `8` Y ·
`9` Start/Menu · `10` LB · `11` RB · `12` LT · `13` RT · `14` LS click · `15` RS click · `16` C ·
`17` Z · `18`–`23` M1–M6 (back paddles) · `24` Menu · `25` Turbo · `27` Home · `28` Back ·
`32` macro · `254` keyboard/mouse · `255` none/default

The Vader 5 Pro exposes 29 of them: both sticks, LS/RS click, A B X Y, D-pad, LT LB RT RB, C, Z,
Select, Start, Home, Menu, Turbo, M1–M6.

### Button slot (3 bytes)

| byte | meaning |
|---|---|
| 0 | target button ID; `ff` = unchanged (acts as itself); `20` = macro; `fe` = keyboard/mouse |
| 1 | turbo mode: `0` off, `1` while held, `2` toggle on click |
| 2 | turbo frequency; `> 0` means turbo is active |

### Stick (7 bytes)

`curve type` (0 default, 1 quick, 2 slow, 3 custom) · `inner deadzone` · `p1 x` · `p1 y` · `p2 x` · `p2 y` · `outer limit`.
Values above 127 in the deadzone/limit bytes are negative (`127 − value`).

### Trigger (7 bytes)

`type` · `start` · `p1 x` · `p1 y` · `p2 x` · `p2 y` · `end`.

### Gyro (8 bytes)

`mode` (0 off, 1 → left stick, 2 → right stick, 3 → mouse) · `activation button 1` ·
`activation` (0 click-toggle, 1 hold) · `deadzone` · `sensitivity` · `sensitivity` · `use mode` · `activation button 2`.

### Grip vibration (9 bytes)

`all on` (`0` on, `ff` off) · left: `on`, `min`, `max`, `scale` · right: `on`, `min`, `max`, `scale`.

## Hardware settings (`03` reply / `13` writes)

Reply bytes: `[5]` which toggles exist (bitmask), `[6]` which are on, `[7]`/`[8]` second bitmask pair,
`[9]` sleep time, `[10]` report rate, `[11]` stick precision, `[12]` stick sensitivity.

| `13` ID | bit in `[6]` | setting |
|---|---|---|
| 1 | 0 | quick profile switching |
| 2 | 1 | Xbox Home button |
| 3 | 2 | gyro debounce |
| 4 | 3 | mapping switch |
| 5 | 4 | stick debounce |
| 6 | 5 | stick auto-calibration |
| 7 | 6 | stick rebound suppression |
| 8 | 7 | (screen models) status bar always on |
| 9 | `[8]` bit 0 | (screen models) screen off |
| 10 | `[8]` bit 1 | audio |

## Device info (`01` reply)

If `byte[4] < byte[3]` the reply is multi-part and the fields start at `byte[5]` (part 0 only);
otherwise they start at `byte[4]`:
device type · connection type · MAC (4 bytes, reversed) · battery · chip type (low nibble) ·
motion chip (low nibble) · (skip) · firmware, dongle, Switch, trigger, screen, ADC and NearLink
versions (2 bytes each, one nibble per version digit; all-zero = not present).

## Hardware checklist

Tested 2026-11-27: Vader 5 Pro, firmware 7.1.5.4, 2.4 GHz receiver, Linux 7.3 (CachyOS).

- [x] interface 1 report descriptor: **no** report IDs over the receiver, so packets go out without
      the `06` prefix (still auto-detected per device)
- [x] `01` reply parses to device type 130
- [x] `03` reply: sleep time and toggles look right; the report-rate byte is `00` when it has never
      been set (shown as "default")
- [x] `a1` reports the active profile, and it follows the profile button on the controller
- [x] `a3` returns 42 parts × 20 bytes = 840 bytes, format 3.2
- [x] decoded button table matches the paddle mapping saved from Space Station (M1→RS, M2→LS,
      M3→B, M4→A)
- [x] a one-packet write (`a4`/`a5`, packet index relative to the run start) is accepted and reads back
- [x] `a6` stores it: the profile's data version changes from `ffff` to the new random value
- [x] restoring the original blob puts everything back (2 packets: the slot plus the data version)
- [ ] the remap is felt in a game (press-test), and survives turning the controller off and on
- [ ] wired USB (the cable on the test machine failed to enumerate with `error -110`, unrelated to
      vader-linux)
