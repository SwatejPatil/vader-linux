import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtWidgets import QApplication, QMessageBox
except ImportError:  # GUI is optional
    QApplication = None


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class GuiFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        QMessageBox.warning = staticmethod(lambda *a, **k: (_ for _ in ()).throw(AssertionError(a[2])))

    def test_edit_apply_save(self):
        from vaderctl import gui
        from vaderctl import protocol as P
        from vaderctl.device import Vader5
        from vaderctl.mock import MockVader5
        m = MockVader5()
        w = gui.Window(Vader5(P.Link(m, timeout=0.01)), mock=True)
        target, _turbo, _rate = w.btn_rows["m1"]
        target.setCurrentIndex(target.findData("a"))
        self.assertTrue(w.apply_btn.isEnabled())
        w.apply(save=False)
        self.assertEqual(m.ram[0][13 + 3 * 18], 4)
        self.assertEqual(m.flash[0][13 + 3 * 18], 0xFF)
        w.apply(save=True)
        self.assertEqual(m.flash[0][13 + 3 * 18], 4)
        self.assertFalse(w.apply_btn.isEnabled())
        w.close()


if __name__ == "__main__":
    unittest.main()
