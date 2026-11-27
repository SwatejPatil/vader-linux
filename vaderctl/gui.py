"""vader-linux GUI (PySide6).

Edits are made on a local copy of the active profile. "Apply" sends only the changed packets
(live, in RAM); "Save to controller" also stores them in flash. Hardware settings on the
Settings page are sent immediately, like in Space Station.
"""
from __future__ import annotations

import argparse
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QGuiApplication
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout,
                               QGroupBox, QHBoxLayout, QLabel, QListWidget, QMainWindow,
                               QMessageBox, QPushButton, QScrollArea, QSlider, QSpinBox,
                               QStackedWidget, QStatusBar, QVBoxLayout, QWidget, QGridLayout)

from . import __version__, backup
from . import protocol as P
from .device import REPORT_RATES, TOGGLES, Vader5
from .hidraw import HidrawTransport, find_config_interface
from .profile import GYRO_MODES, VADER5_BUTTONS, Profile, ProfileError

LABELS = {"a": "A", "b": "B", "x": "X", "y": "Y", "up": "D-pad up", "down": "D-pad down",
          "left": "D-pad left", "right": "D-pad right", "lb": "LB", "rb": "RB", "lt": "LT",
          "rt": "RT", "ls": "Left stick click", "rs": "Right stick click", "c": "C", "z": "Z",
          "select": "View", "start": "Menu (Start)", "home": "Home", "menu": "Menu",
          "turbo": "Turbo", "m1": "M1 (back paddle)", "m2": "M2 (back paddle)",
          "m3": "M3 (back paddle)", "m4": "M4 (back paddle)", "m5": "M5", "m6": "M6"}
TOGGLE_LABELS = {"xbox-home": "Xbox Home button", "quick-switch": "Quick profile switching",
                 "mapping-switch": "Mapping switch", "stick-debounce": "Stick debounce",
                 "stick-autocal": "Stick auto-calibration", "stick-rebound": "Stick rebound suppression",
                 "gyro-debounce": "Gyro debounce", "audio": "Audio"}


FAIL = object()   # returned by Window.busy() when the operation raised


def slider(lo: int, hi: int) -> tuple[QSlider, QSpinBox, QWidget]:
    s = QSlider(Qt.Horizontal)
    s.setRange(lo, hi)
    b = QSpinBox()
    b.setRange(lo, hi)
    s.valueChanged.connect(b.setValue)
    b.valueChanged.connect(s.setValue)
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    h.addWidget(s, 1)
    h.addWidget(b)
    return s, b, w


class Window(QMainWindow):
    def __init__(self, dev: Vader5, mock: bool):
        super().__init__()
        self.dev = dev
        self.mock = mock
        self.profile: Profile | None = None
        self.backed_up = mock
        self._loading = False
        self.setWindowTitle(f"vader-linux {__version__}" + ("  [simulated controller]" if mock else ""))
        self.resize(900, 640)

        root = QWidget()
        layout = QVBoxLayout(root)
        top = QHBoxLayout()
        self.header = QLabel("…")
        self.header.setTextFormat(Qt.RichText)
        top.addWidget(self.header, 1)
        top.addWidget(QLabel("Profile"))
        self.profile_box = QComboBox()
        self.profile_box.addItems([f"{i}" for i in range(1, 5)])
        self.profile_box.activated.connect(self.on_profile_selected)
        top.addWidget(self.profile_box)
        layout.addLayout(top)

        body = QHBoxLayout()
        self.nav = QListWidget()
        self.nav.setFixedWidth(170)
        self.pages = QStackedWidget()
        for name, page in (("Buttons", self.build_buttons()),
                           ("Sticks & triggers", self.build_sticks()),
                           ("Gyro", self.build_gyro()),
                           ("Vibration", self.build_vibration()),
                           ("Settings", self.build_settings()),
                           ("Backup", self.build_backup())):
            self.nav.addItem(name)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(page)
            self.pages.addWidget(scroll)
        self.nav.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.nav.setCurrentRow(0)
        body.addWidget(self.nav)
        body.addWidget(self.pages, 1)
        layout.addLayout(body, 1)

        bar = QHBoxLayout()
        self.dirty_label = QLabel("")
        bar.addWidget(self.dirty_label, 1)
        self.revert_btn = QPushButton("Revert")
        self.revert_btn.clicked.connect(self.reload_profile)
        self.apply_btn = QPushButton("Apply")
        self.apply_btn.setToolTip("Send the changes now. They last until the controller turns off.")
        self.apply_btn.clicked.connect(lambda: self.apply(save=False))
        self.save_btn = QPushButton("Save to controller")
        self.save_btn.setToolTip("Send the changes and keep them in the controller's memory.")
        self.save_btn.clicked.connect(lambda: self.apply(save=True))
        for b in (self.revert_btn, self.apply_btn, self.save_btn):
            bar.addWidget(b)
        layout.addLayout(bar)
        self.setCentralWidget(root)
        self.setStatusBar(QStatusBar())

        refresh = QAction("Reload from controller", self)
        refresh.setShortcut("F5")
        refresh.triggered.connect(self.reload_all)
        self.addAction(refresh)
        self.reload_all()

    # --- pages ----------------------------------------------------------------------------
    def build_buttons(self) -> QWidget:
        w = QWidget()
        grid = QGridLayout(w)
        grid.addWidget(QLabel("<b>Button</b>"), 0, 0)
        grid.addWidget(QLabel("<b>Acts as</b>"), 0, 1)
        grid.addWidget(QLabel("<b>Turbo</b>"), 0, 2)
        grid.addWidget(QLabel("<b>Rate</b>"), 0, 3)
        self.btn_rows = {}
        for r, name in enumerate(VADER5_BUTTONS, start=1):
            target = QComboBox()
            for t in VADER5_BUTTONS:
                target.addItem(LABELS[t], t)
            turbo = QComboBox()
            turbo.addItems(["off", "hold", "toggle"])
            rate = QSpinBox()
            rate.setRange(1, 255)
            rate.setValue(10)
            grid.addWidget(QLabel(LABELS[name]), r, 0)
            grid.addWidget(target, r, 1)
            grid.addWidget(turbo, r, 2)
            grid.addWidget(rate, r, 3)
            target.currentIndexChanged.connect(lambda _=0, n=name: self.edit_button(n))
            turbo.currentIndexChanged.connect(lambda _=0, n=name: self.edit_button(n))
            rate.valueChanged.connect(lambda _=0, n=name: self.edit_button(n))
            turbo.currentTextChanged.connect(lambda t, r=rate: r.setEnabled(t != "off"))
            rate.setEnabled(False)
            self.btn_rows[name] = (target, turbo, rate)
        grid.setColumnStretch(1, 1)
        return w

    def build_sticks(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        self.stick_ctl, self.trig_ctl = {}, {}
        for side in ("left", "right"):
            g = QGroupBox(f"{side.title()} stick")
            f = QFormLayout(g)
            dz, _, dzw = slider(0, 100)
            out, _, outw = slider(0, 100)
            f.addRow("Inner deadzone", dzw)
            f.addRow("Outer limit", outw)
            dz.valueChanged.connect(lambda _=0, s=side: self.edit_stick(s))
            out.valueChanged.connect(lambda _=0, s=side: self.edit_stick(s))
            self.stick_ctl[side] = (dz, out)
            v.addWidget(g)
        for side in ("left", "right"):
            g = QGroupBox(f"{side.title()} trigger")
            f = QFormLayout(g)
            st, _, stw = slider(0, 255)
            en, _, enw = slider(0, 255)
            f.addRow("Start", stw)
            f.addRow("End", enw)
            st.valueChanged.connect(lambda _=0, s=side: self.edit_trigger(s))
            en.valueChanged.connect(lambda _=0, s=side: self.edit_trigger(s))
            self.trig_ctl[side] = (st, en)
            v.addWidget(g)
        v.addStretch(1)
        return w

    def build_gyro(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        self.gyro_mode = QComboBox()
        self.gyro_mode.addItems(list(GYRO_MODES.values()))
        self.gyro_sens, _, sw = slider(0, 255)
        self.gyro_dz, _, dw = slider(0, 255)
        self.gyro_info = QLabel()
        f.addRow("Gyro acts as", self.gyro_mode)
        f.addRow("Sensitivity", sw)
        f.addRow("Deadzone", dw)
        f.addRow("Activation", self.gyro_info)
        for c in (self.gyro_mode.currentIndexChanged, self.gyro_sens.valueChanged,
                  self.gyro_dz.valueChanged):
            c.connect(lambda *_: self.edit_gyro())
        return w

    def build_vibration(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        self.vib_on = QCheckBox("Vibration on")
        self.vib_left, _, lw = slider(0, 255)
        self.vib_right, _, rw = slider(0, 255)
        f.addRow(self.vib_on)
        f.addRow("Left grip strength", lw)
        f.addRow("Right grip strength", rw)
        for c in (self.vib_on.toggled, self.vib_left.valueChanged, self.vib_right.valueChanged):
            c.connect(lambda *_: self.edit_vibration())
        test = QHBoxLayout()
        for label, args in (("Test left", (200, 0, 0, 0)), ("Test right", (0, 200, 0, 0)),
                            ("Test triggers", (0, 0, 200, 200))):
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, a=args: self.rumble(a))
            test.addWidget(b)
        f.addRow("Motor test", test)
        return w

    def build_settings(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        self.rate_box = QComboBox()
        for hz in sorted(REPORT_RATES.values(), reverse=True):
            self.rate_box.addItem(f"{hz} Hz", hz)
        self.rate_box.activated.connect(lambda _: self.hw(lambda: self.dev.set_report_rate(
            self.rate_box.currentData()), f"report rate {self.rate_box.currentData()} Hz"))
        f.addRow("Report rate", self.rate_box)
        self.sleep_box = QSpinBox()
        self.sleep_box.setRange(0, 255)
        sleep_apply = QPushButton("Set")
        sleep_apply.clicked.connect(lambda: self.hw(lambda: self.dev.set_sleep_time(
            self.sleep_box.value()), f"sleep time {self.sleep_box.value()}"))
        row = QHBoxLayout()
        row.addWidget(self.sleep_box)
        row.addWidget(sleep_apply)
        f.addRow("Auto-sleep", row)
        self.toggle_boxes = {}
        for name in TOGGLES:
            cb = QCheckBox(TOGGLE_LABELS.get(name, name))
            cb.clicked.connect(lambda on, n=name: self.hw(lambda: self.dev.set_toggle(n, on),
                                                           f"{TOGGLE_LABELS.get(n, n)}: {'on' if on else 'off'}"))
            self.toggle_boxes[name] = cb
            f.addRow(cb)
        tp = QCheckBox("Let other apps take over (Steam Input sees paddles and gyro)")
        tp.clicked.connect(lambda on: self.hw(lambda: self.dev.set_third_party_control(on),
                                              f"third-party control {'on' if on else 'off'}"))
        f.addRow(tp)
        self.third_party_box = tp
        return w

    def build_backup(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel("A backup of all four profiles is made automatically before the "
                           "first change in each session.<br>Backups are stored in "
                           f"<code>{backup.DEFAULT_DIR}</code>."))
        b1 = QPushButton("Back up now")
        b1.clicked.connect(self.backup_now)
        b2 = QPushButton("Restore from file…")
        b2.clicked.connect(self.restore_file)
        v.addWidget(b1)
        v.addWidget(b2)
        v.addStretch(1)
        return w

    # --- loading --------------------------------------------------------------------------
    def busy(self, fn, what: str):
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            return fn()
        except (P.ProtocolError, ProfileError, OSError, ValueError) as e:
            QMessageBox.warning(self, "vader-linux", f"{what} failed:\n{e}")
            return FAIL
        finally:
            QGuiApplication.restoreOverrideCursor()

    def reload_all(self):
        info = self.busy(self.dev.info, "Reading the controller")
        if info is FAIL:
            self.header.setText("<b>No controller</b>: turn it on and press F5")
            return
        self.header.setText(f"<b>{info.model}</b> · firmware {info.firmware} · "
                            f"receiver {info.dongle or 'n/a'} · battery {info.battery}")
        hw = self.busy(self.dev.hardware_settings, "Reading settings")
        if hw is not FAIL:
            self._loading = True
            idx = self.rate_box.findData(hw.report_rate_hz)
            if idx >= 0:
                self.rate_box.setCurrentIndex(idx)
            self.sleep_box.setValue(hw.sleep_time)
            for name, cb in self.toggle_boxes.items():
                cb.setVisible(name in hw.toggles)
                cb.setChecked(hw.toggles.get(name, False))
            self._loading = False
        self.reload_profile()

    def reload_profile(self):
        r = self.busy(self.dev.profile_versions, "Reading profiles")
        if r is FAIL:
            return
        active, _ = r
        self.profile_box.setCurrentIndex(active)
        prof = self.busy(lambda: self.dev.read_profile(active), "Reading the profile")
        if prof is FAIL:
            return
        self.profile = prof
        self.populate()

    def populate(self):
        p = self.profile
        self._loading = True
        for name, (target, turbo, rate) in self.btn_rows.items():
            s = p.button(name)
            i = target.findData(s.target if s.target in VADER5_BUTTONS else name)
            target.setCurrentIndex(i)
            turbo.setCurrentText(s.turbo)
            if s.turbo_rate:
                rate.setValue(s.turbo_rate)
        for side, (dz, out) in self.stick_ctl.items():
            st = p.stick(side)
            dz.setValue(max(0, st["deadzone"]))
            out.setValue(max(0, st["outer"]))
        for side, (start, end) in self.trig_ctl.items():
            t = p.trigger(side)
            start.setValue(t["start"])
            end.setValue(t["end"])
        g = p.gyro()
        self.gyro_mode.setCurrentText(str(g["mode"]))
        self.gyro_sens.setValue(g["sensitivity"])
        self.gyro_dz.setValue(g["deadzone"])
        self.gyro_info.setText(f"{g['activation']} with {', '.join(b for b in g['buttons'] if b) or '—'}")
        vb = p.vibration()
        self.vib_on.setChecked(vb["on"])
        self.vib_left.setValue(vb["left"]["scale"])
        self.vib_right.setValue(vb["right"]["scale"])
        self._loading = False
        self.update_dirty()

    # --- edits ----------------------------------------------------------------------------
    def _edit(self, fn):
        if self._loading or self.profile is None:
            return
        try:
            fn(self.profile)
        except ProfileError as e:
            self.statusBar().showMessage(str(e), 5000)
        self.update_dirty()

    def edit_button(self, name):
        target, turbo, rate = self.btn_rows[name]

        def f(p):
            p.remap(name, target.currentData())
            if turbo.currentText() != "off":
                p.set_turbo(name, turbo.currentText(), rate.value())
        self._edit(f)

    def edit_stick(self, side):
        dz, out = self.stick_ctl[side]
        self._edit(lambda p: p.set_stick(side, dz.value(), out.value()))

    def edit_trigger(self, side):
        st, en = self.trig_ctl[side]
        self._edit(lambda p: p.set_trigger(side, st.value(), en.value()))

    def edit_gyro(self):
        self._edit(lambda p: p.set_gyro(self.gyro_mode.currentText(), self.gyro_sens.value(),
                                        self.gyro_dz.value()))

    def edit_vibration(self):
        self._edit(lambda p: p.set_vibration(self.vib_on.isChecked(), self.vib_left.value(),
                                             self.vib_right.value()))

    def update_dirty(self):
        dirty = bool(self.profile and self.profile.modified)
        n = len(self.profile.changed_runs()) if dirty else 0
        self.dirty_label.setText(f"Unsent changes ({n} block{'s' if n != 1 else ''})" if dirty else "")
        self.apply_btn.setEnabled(dirty)
        self.revert_btn.setEnabled(dirty)

    # --- actions --------------------------------------------------------------------------
    def ensure_backup(self) -> bool:
        if self.backed_up:
            return True
        path = self.busy(lambda: backup.save(backup.snapshot(self.dev)), "Backing up")
        if path is FAIL:
            return False
        self.backed_up = True
        self.statusBar().showMessage(f"Backup saved: {path}", 8000)
        return True

    def apply(self, save: bool):
        if self.profile is None or not self.ensure_backup():
            return
        if self.profile.modified:
            if self.busy(lambda: self.dev.write_profile(self.profile),
                         "Writing the profile") is FAIL:
                return
        if save:
            if self.busy(self.dev.save_active_profile, "Saving") is FAIL:
                return
            self.statusBar().showMessage("Saved to the controller", 5000)
        else:
            self.statusBar().showMessage("Applied (until the controller turns off)", 5000)
        self.update_dirty()

    def on_profile_selected(self, index: int):
        if self.profile and self.profile.modified:
            if QMessageBox.question(self, "vader-linux", "Discard the unsent changes?") \
                    != QMessageBox.Yes:
                self.profile_box.setCurrentIndex(self.profile.cfg_id)
                return
        self.busy(lambda: self.dev.activate_profile(index), "Switching profile")
        self.reload_profile()

    def hw(self, fn, what):
        if self._loading:
            return
        if self.busy(fn, what) is not FAIL:
            self.statusBar().showMessage(what, 4000)

    def rumble(self, args):
        from PySide6.QtCore import QTimer
        self.busy(lambda: self.dev.rumble_test(*args), "Rumble test")
        QTimer.singleShot(400, lambda: self.busy(lambda: self.dev.rumble_test(0, 0, 0, 0), "Rumble stop"))

    def backup_now(self):
        path = self.busy(lambda: backup.save(backup.snapshot(self.dev)), "Backing up")
        if path is not FAIL:
            self.backed_up = True
            QMessageBox.information(self, "vader-linux", f"Saved {path}")

    def restore_file(self):
        fn, _ = QFileDialog.getOpenFileName(self, "Restore backup", str(backup.DEFAULT_DIR),
                                            "Backups (*.json)")
        if not fn:
            return
        if QMessageBox.question(self, "vader-linux",
                                "Overwrite all four profiles on the controller with this backup?") \
                != QMessageBox.Yes:
            return
        snap = self.busy(lambda: backup.load(fn), "Reading the backup")
        if snap is not FAIL and self.ensure_backup():
            if self.busy(lambda: backup.restore(self.dev, snap), "Restoring") is not FAIL:
                QMessageBox.information(self, "vader-linux", "Restored.")
                self.reload_all()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="vader-linux")
    ap.add_argument("--mock", action="store_true", help="use a simulated controller")
    args, qt_args = ap.parse_known_args(argv)
    app = QApplication([sys.argv[0], *qt_args])
    app.setApplicationName("vader-linux")
    if args.mock:
        from .mock import MockVader5
        transport = MockVader5()
    else:
        info = find_config_interface()
        if info is None:
            QMessageBox.critical(None, "vader-linux",
                                 "No Vader 5 Pro receiver found.\n\nPlug in the 2.4 GHz dongle, "
                                 "turn the controller on and start vader-linux again.")
            return 1
        try:
            transport = HidrawTransport(info)
        except PermissionError as e:
            QMessageBox.critical(None, "vader-linux", str(e))
            return 1
        transport.drain()
    w = Window(Vader5(P.Link(transport)), args.mock)
    w.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
