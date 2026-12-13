"""Qt enums and flags are always built from a value.

``Qt.Alignment()`` gave an empty alignment up to Python 3.14. From 3.15 an
enum called without a value raises TypeError, so the Profiles and
Shortcuts pages stopped half-built as soon as a narrow window put their
cards in a column. ``Qt.AlignmentFlag(0)`` is the same value everywhere.
"""
# SPDX-License-Identifier: MIT

import ast
import enum
import unittest
from pathlib import Path

try:
    from PySide6 import QtCore, QtGui, QtWidgets
except ImportError:  # pragma: no cover - the GUI tests need PySide6 too
    raise unittest.SkipTest("PySide6 is not installed")

BOL = Path(__file__).resolve().parent.parent / "bol"


def _qt_class(name):
    for module in (QtCore, QtGui, QtWidgets):
        found = getattr(module, name, None)
        if isinstance(found, type):
            return found
    return None


def empty_enum_calls(source, filename="<source>"):
    """``Owner.Enum()`` calls in ``source`` whose target is a Qt enum."""
    found = []
    for node in ast.walk(ast.parse(source, filename)):
        if not isinstance(node, ast.Call) or node.args or node.keywords:
            continue
        func = node.func
        if not (isinstance(func, ast.Attribute)
                and isinstance(func.value, ast.Name)):
            continue
        owner = _qt_class(func.value.id)
        target = getattr(owner, func.attr, None) if owner else None
        if isinstance(target, type) and issubclass(target, enum.Enum):
            found.append(f"{filename}:{node.lineno} "
                         f"{func.value.id}.{func.attr}()")
    return found


class EmptyQtEnumTests(unittest.TestCase):
    def test_the_check_finds_an_empty_alignment(self):
        self.assertEqual(empty_enum_calls("x = Qt.Alignment()\n"),
                         ["<source>:1 Qt.Alignment()"])
        self.assertEqual(empty_enum_calls("x = Qt.AlignmentFlag(0)\n"), [])

    def test_no_qt_enum_is_called_without_a_value(self):
        found = []
        for path in sorted(BOL.rglob("*.py")):
            found += empty_enum_calls(path.read_text(encoding="utf-8"),
                                      str(path.relative_to(BOL.parent)))
        self.assertEqual(found, [], "build these from a value, such as "
                         "Qt.AlignmentFlag(0): Python 3.15 refuses an enum "
                         "called without one")


if __name__ == "__main__":
    unittest.main()
