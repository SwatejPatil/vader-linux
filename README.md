# vader-linux

Configure the **Flydigi Vader 5 Pro** from Linux: button and paddle remaps, turbo, stick
deadzones, trigger ranges, gyro, vibration, report rate and the controller's hardware switches,
all without booting Windows for Flydigi Space Station.

> **Status: early.** The protocol was recovered from Space Station (see
> [docs/RESEARCH.md](docs/RESEARCH.md)). Reading, remapping, saving and restoring are confirmed on a
> real Vader 5 Pro (firmware 7.1.5.4, 2.4 GHz receiver); see the
> [hardware checklist](docs/PROTOCOL.md#hardware-checklist). Other settings are tested against a
> simulated controller only. vader-linux backs up all profiles before every change.

Not affiliated with or endorsed by Flydigi.

## What it does

| | |
|---|---|
| Read | model, firmware, battery, active profile, all four profiles, hardware settings |
| Buttons | remap any button or back paddle (M1–M6) to another, turbo (hold / toggle) |
| Sticks | inner deadzone, outer limit |
| Triggers | start and end points |
| Gyro | off / left stick / right stick / mouse, sensitivity, deadzone |
| Vibration | on/off, left and right strength |
| Settings | report rate (125–1000 Hz), sleep time, Xbox Home button, quick profile switch, stick debounce/auto-calibration/rebound, gyro debounce |
| Steam Input | the "allow third-party apps to take over" switch, which lets Steam see the paddles and gyro |
| Safety | full backup before every change, read-back after writing, restore from backup |

Not yet: lighting, macros, stick response curves, adaptive trigger settings, Bluetooth.

## Install

```bash
git clone https://github.com/SwatejPatil/vader-linux.git
cd vader-linux
pip install --user .            # or: pipx install .
sudo cp udev/70-vader-linux.rules /etc/udev/rules.d/
sudo udevadm control --reload && sudo udevadm trigger
```

Replug the 2.4 GHz receiver after installing the udev rule.

## Use

```bash
vaderctl probe                      # read-only self-check: run this first
vaderctl info                       # model, firmware, battery, active profile
vaderctl profile                    # what the active profile does
vaderctl backup                     # save all four profiles to ~/.local/share/vader-linux/backups

vaderctl remap m1 a                 # back paddle M1 acts as A (live, not saved yet)
vaderctl save                       # keep it after the controller turns off
vaderctl remap m2 b --save          # change and save in one go
vaderctl reset-button m1

vaderctl turbo x hold --rate 12
vaderctl stick left --deadzone 6 --outer 98
vaderctl trigger right --start 10 --end 230
vaderctl gyro --mode right-stick --sensitivity 60
vaderctl vibration on --left-scale 80 --right-scale 80

vaderctl report-rate 1000
vaderctl toggle xbox-home off
vaderctl third-party on             # paddles + gyro visible to Steam Input

vaderctl restore ~/.local/share/vader-linux/backups/vader5-….json --yes
```

Every editing command takes `--profile 1-4` (default: the active one).
`--dry-run` reads from the controller but only prints what it would send; `--trace` prints every
packet; `--mock` runs against a simulated controller.

### How changes are applied

Like Space Station, vader-linux reads the profile, changes only the bytes for the setting you
asked for, and sends only the 20-byte packets that differ. The change is live immediately but
held in RAM; `save` (or `--save`) writes it to the controller's memory. Settings vader-linux
doesn't understand yet are written back exactly as they were read.

Firmware updates, calibration, factory and SKU commands are blocked in the code and can't be sent.

## Development

```bash
python3 -m unittest discover -s tests
python3 -m vaderctl --mock --trace remap m1 a
```

Protocol notes: [docs/PROTOCOL.md](docs/PROTOCOL.md).

## License

MIT
