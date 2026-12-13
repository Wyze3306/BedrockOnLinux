"""The dialogs that name a profile stay open on a name it cannot take.

A refused name ("bad/name", or one already used) closed the dialog behind
an error box, and the name had to be typed again. Names in any language
are accepted (bol.profiles).
"""
# SPDX-License-Identifier: MIT

import unittest
from unittest import mock

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog, QPushButton

from bol import gui, mc_style
from bol.i18n import tr
from tests.guiharness import headless_window, qt_app


def _ok_button(dialog):
    return next(button for button in dialog.findChildren(QPushButton)
                if button.text() == tr("OK"))


class NameDialogTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        qt_app()

    def test_a_refused_text_keeps_the_dialog_open_with_what_was_typed(self):
        dialog = mc_style.OreInputDialog(
            None, "Create account profile", "Profile name:",
            validate=lambda text: "No slashes." if "/" in text else None)
        self.addCleanup(dialog.deleteLater)
        seen = {}

        def type_and_submit():
            dialog._edit.setText("bad/name")
            _ok_button(dialog).click()
            seen["open"] = dialog.isVisible()
            seen["text"] = dialog._edit.text()
            seen["said"] = dialog._error_lbl.isVisible() and \
                dialog._error_lbl.text()
            dialog._edit.setText("good name")
            _ok_button(dialog).click()

        QTimer.singleShot(0, type_and_submit)
        self.assertEqual(dialog.exec(), QDialog.Accepted)
        self.assertEqual(seen, {"open": True, "text": "bad/name",
                                "said": "No slashes."})
        self.assertEqual(dialog._edit.text(), "good name")

    def test_creating_a_profile_keeps_the_dialog_open_on_a_refused_name(self):
        created = []
        seen = {}

        def type_names():
            dialog = QApplication.activeModalWidget()
            seen["dialog"] = type(dialog).__name__
            dialog._edit.setText("bad/name")
            _ok_button(dialog).click()
            seen["open"] = dialog.isVisible()
            seen["text"] = dialog._edit.text()
            seen["said"] = dialog._error_lbl.text()
            dialog._edit.setText("Игрок")
            _ok_button(dialog).click()

        with headless_window() as window, \
                mock.patch.object(gui, "create_profile",
                                  side_effect=lambda name: created.append(
                                      name) or "/profiles/x"), \
                mock.patch.object(gui, "profile_shortcuts_supported",
                                  return_value=False), \
                mock.patch.object(window, "_switch_profile_target"), \
                mock.patch.object(window, "error_box") as error_box:
            QTimer.singleShot(0, type_names)
            window._prompt_create_profile()
        self.assertEqual(seen["dialog"], "OreInputDialog")
        self.assertTrue(seen["open"])
        self.assertEqual(seen["text"], "bad/name")
        self.assertIn("letters", seen["said"])
        self.assertEqual(created, ["Игрок"])
        error_box.assert_not_called()

    def test_rename_and_the_shortcut_dialog_check_the_name_too(self):
        asked = []

        def answer(*args, **kwargs):
            asked.append(kwargs.get("validate"))
            return "", False

        with headless_window() as window, \
                mock.patch.object(gui.OreInputDialog, "getText",
                                  side_effect=answer):
            window._rename_profile_row("Bot 1", False)
            window._do_create_profile_shortcut()
        self.assertEqual(len(asked), 2)
        for validate in asked:
            self.assertIn("letters", validate("bad/name"))
            self.assertIsNone(validate("Élodie 1"))
            self.assertIsNone(validate(""))     # closes, as Cancel does


if __name__ == "__main__":
    unittest.main()
