"""pytest configuration shared by the whole suite.

Deliberately thin. An earlier version installed a session-wide autouse
fixture that patched bol.gui.NativeAuth, which imported bol.gui before any
test ran -- so every test in the repository, including the ones about
prefixes, launching and packaging, could only run where PySide6 was
installed. The GUI tests build their own window through tests/guiharness.py
instead, and nothing else has to know the GUI exists.
"""
# SPDX-License-Identifier: MIT

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

# Ensure bol (and tests.*) can be imported however pytest was invoked.
sys.path.insert(0, str(Path(__file__).parent.parent))

# Qt needs a platform plugin at import time and CI has no display. Offscreen
# is set here rather than only in the workflow so a local run behaves the
# same. DISPLAY is deliberately left alone: the display-resolution tests are
# about what the launcher does with the real environment, and a fake value
# planted here would mask that.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# The suite must never check for updates on its own, whatever the developer
# chose on this machine: bol.netpolicy reads this before the saved setting.
# The tests about the choice itself clear it.
os.environ.setdefault("BOL_NETWORK_UPDATES", "off")

# Nor look for a proxy on this machine: before a sign-in the launcher reads
# the desktop's proxy with gsettings and asks a guessed one for Microsoft's
# sign-in page. The tests that put a mock in place of Popen caught that call
# instead of the window's, where gsettings is installed. The tests about the
# proxy clear it.
os.environ["BOL_AUTO_DETECT_PROXY"] = "0"

# The GUI tests read the English texts back. On a machine whose locale has a
# catalog (French, German...) the launcher would pick it on its first start,
# so the suite pins English; the language tests pass their own environment.
os.environ["BOL_LANG"] = "en"

# Every path the launcher uses (settings, prefix, logs, the Xbox and Store
# sign-in homes, xodus-cli itself) is derived from its data folder when
# bol.config is first imported, so the whole suite gets a throwaway one
# before any test module can import it. A test that forgets to patch one of
# those paths then works on nothing: run on a developer's machine, the
# sign-out tests ran the real xodus-cli logout in the real Xbox Live home
# and signed the developer out, and other tests read the real settings. A
# BOL_HOME the developer exported is a real install as well, so it is
# replaced rather than respected.
_TEST_HOME = tempfile.mkdtemp(prefix="bol-tests-")
os.environ["BOL_HOME"] = _TEST_HOME
atexit.register(shutil.rmtree, _TEST_HOME, ignore_errors=True)

# bol/__init__.py turns Python 3.15's lazy imports off, but pytest has already
# imported concurrent.futures and others by then, and their lazy names would
# stay unresolvable once a GUI test imports PySide6 (#356). Resolve them now,
# while builtins.__import__ is still Python's own.
_lazy = getattr(__import__("types"), "LazyImportType", None)
if _lazy is not None:
    sys.set_lazy_imports_filter(lambda *_: False)
    for _module in list(sys.modules.values()):
        _names = getattr(_module, "__dict__", None)
        if isinstance(_names, dict):
            for _name in [k for k, v in list(_names.items())
                          if isinstance(v, _lazy)]:
                try:
                    getattr(_module, _name)
                except Exception:
                    pass


@pytest.fixture(autouse=True)
def _xbox_status_page_unread(monkeypatch):
    """No test asks Microsoft whether Xbox Live is down: the ones about a
    failed sign-in would read differently on the day it is. Here the page
    says nothing, and a test that wants an outage patches it in."""
    from bol import xboxstatus
    monkeypatch.setattr(xboxstatus, "_ask", lambda _timeout: None)
    xboxstatus.forget()


def pytest_configure(config):
    config.addinivalue_line("markers", "gui: mark test as a GUI test")
    config.addinivalue_line(
        "markers",
        "requires_display: mark test as requiring an X11/Wayland display")
