"""The mouse wheel moves a page by the desktop's step, and stops there.

The first version of the Ore UI scroll gave every notch a push of velocity
that kept coasting: 96 px a notch and half a second of glide after the
wheel stopped, so a few turns ran a page to its bottom. A notch is now the
desktop's wheel step (QApplication.wheelScrollLines() lines of 20 px), and
the view eases to it and stops.

On X11 an ordinary mouse reports a pixel delta with every notch as well
(120 px, the same as its angle), as a Razer DeathAdder does: that has to be
read as a wheel, not as a touchpad's 1:1 movement and flick.
"""
# SPDX-License-Identifier: MIT

import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QInputDevice, QPointingDevice, QWheelEvent
from PySide6.QtWidgets import QApplication, QWidget

from bol.mc_style import OreScrollArea
from tests.guiharness import qt_app


class WheelGlideTests(unittest.TestCase):
    def setUp(self):
        self.app = qt_app()
        self.area = OreScrollArea()
        content = QWidget()
        content.setMinimumHeight(20000)
        self.area.setWidget(content)
        self.area.resize(800, 600)
        self.area.show()
        self.app.processEvents()
        self.bar = self.area.verticalScrollBar()
        self.bar.setValue(0)
        self.step = QApplication.wheelScrollLines() * 20

    def tearDown(self):
        self.area.close()
        self.area.deleteLater()
        self.app.processEvents()

    def _notch(self, angle=-120, pixels=0, device=None):
        args = [QPointF(10, 10), QPointF(10, 10), QPoint(0, pixels),
                QPoint(0, angle), Qt.NoButton, Qt.NoModifier,
                Qt.NoScrollPhase, False]
        if device is not None:
            args += [Qt.MouseEventNotSynthesized, device]
        self.app.sendEvent(self.area.viewport(), QWheelEvent(*args))

    def _settle(self, seconds=0.6):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.004)

    def test_one_notch_moves_one_wheel_step_and_stops(self):
        self._notch()
        self._settle()
        self.assertEqual(self.bar.value(), self.step)

    def test_a_fast_spin_adds_up_without_momentum(self):
        for _ in range(5):
            self._notch()
        self._settle()
        self.assertEqual(self.bar.value(), 5 * self.step)

    def test_a_mouse_that_also_reports_pixels_is_still_a_wheel(self):
        mouse = QPointingDevice(
            "mouse", 101, QInputDevice.DeviceType.Mouse,
            QPointingDevice.PointerType.Generic,
            QInputDevice.Capability.Position | QInputDevice.Capability.Scroll
            | QInputDevice.Capability.PixelScroll, 1, 3)
        self._notch(angle=-120, pixels=-120, device=mouse)
        # Eased, not a 120 px jump on the spot.
        self.assertLess(self.bar.value(), 120)
        self._settle()
        self.assertEqual(self.bar.value(), self.step)

    def test_a_touchpad_still_follows_the_finger(self):
        pad = QPointingDevice(
            "touchpad", 102, QInputDevice.DeviceType.TouchPad,
            QPointingDevice.PointerType.Finger,
            QInputDevice.Capability.Position
            | QInputDevice.Capability.PixelScroll, 1, 0)
        self._notch(angle=-30, pixels=-25, device=pad)
        self.assertEqual(self.bar.value(), 25)

    def test_turning_back_stops_where_the_view_is(self):
        for _ in range(5):
            self._notch()
        self._notch(angle=120)
        self._settle()
        self.assertLess(self.bar.value(), 5 * self.step)


if __name__ == "__main__":
    unittest.main()
