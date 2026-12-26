"""bol.test_gui_integration — GUI integration tests for PySide6 rewrite."""
# SPDX-License-Identifier: MIT

import json
import os
import socket
import sys
import tempfile
from pathlib import Path
from unittest import mock

import pytest
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QComboBox, QMainWindow, QPushButton, QTabWidget

# Ensure we can import bol modules
sys.path.insert(0, str(Path(__file__).parent.parent))

from bol.gui import (
    MainWindow,
    ProfileMenu,
    SwitchRow,
    Theme,
    VersionPicker,
    Worker,
    _owned_x11_socket_displays,
    _resolve_gui_display,
)
from bol.i18n import tr
from tests.guiharness import headless_window, qt_app


def _serving_socket(path):
    """A real AF_UNIX socket that accepts connections, so the display probe
    is exercised rather than mocked."""
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(path))
    listener.listen(1)
    return listener


def _button_labels(widget):
    return [b.text() for b in widget.findChildren(QPushButton)]


def _button_named(widget, label):
    return next(b for b in widget.findChildren(QPushButton)
                if b.text() == label)


# ======================================================================
# Fixtures
# ======================================================================

@pytest.fixture(scope="session")
def qapp():
    """The one QApplication for the test session."""
    yield qt_app()
    # Don't quit; let pytest handle cleanup


@pytest.fixture
def temp_settings_dir():
    """Temporary directory for settings files."""
    with tempfile.TemporaryDirectory() as tmpdir:
        yield Path(tmpdir)


@pytest.fixture
def main_window(qapp, monkeypatch, temp_settings_dir):
    """A MainWindow that reaches nothing outside the process.

    This used to leave _refresh_store_row unpatched, so every construction
    called the real xodus.signed_in() -- five to eight seconds each, times
    fifty tests. The shared harness in tests/guiharness.py also stubs the
    singleShot timers __init__ arms for refresh_versions and the update
    check, which any test running the event loop would otherwise fire off
    at the network, and restores the global log sink afterwards.
    """
    settings_file = temp_settings_dir / "settings.json"

    def load():
        if settings_file.exists():
            return json.loads(settings_file.read_text())
        return {}

    def save(settings):
        settings_file.write_text(json.dumps(settings))

    with headless_window() as window:
        # Settings written by a test have to survive into the next load()
        # for the persistence tests, which the harness's static dict cannot
        # do -- so those two are re-pointed at the temp file here.
        monkeypatch.setattr("bol.gui.load_settings", load)
        monkeypatch.setattr("bol.gui.save_settings", save)
        yield window


# ======================================================================
# Theme Tests
# ======================================================================

class TestTheme:
    """Test Theme class and QSS generation."""

    def test_theme_initialization(self):
        """Theme initializes with default dark mode."""
        theme = Theme()
        assert theme.dark is True
        assert theme.beta is False

    def test_theme_light_mode(self):
        """Light theme returns correct colors."""
        theme = Theme(dark=False)
        assert theme.bg == "#e6e6e6"
        assert theme.fg == "#161616"

    def test_theme_dark_mode(self):
        """Dark theme returns correct colors."""
        theme = Theme(dark=True)
        assert theme.bg == "#181818"
        assert theme.fg == "#f2f2f2"

    def test_theme_beta_accent(self):
        """Beta mode uses gold accent."""
        theme = Theme(beta=True)
        assert theme.accent == theme.gold
        assert theme.accent_hov == theme.gold_hov

    def test_theme_stable_accent(self):
        """Stable mode uses green accent."""
        theme = Theme(beta=False)
        assert theme.accent == theme.green
        assert theme.accent_hov == theme.green_hov

    def test_qss_generation(self):
        """QSS stylesheet is generated without errors."""
        theme = Theme()
        qss = theme.qss()
        assert "QMainWindow" in qss
        assert "QPushButton" in qss
        assert "QLineEdit" in qss
        assert theme.fg in qss
        assert theme.bg in qss


# ======================================================================
# MainWindow Initialization Tests
# ======================================================================

class TestMainWindowInitialization:
    """Test MainWindow startup and initialization."""

    def test_main_window_creates(self, qapp):
        """MainWindow initializes without errors."""
        with mock.patch.object(MainWindow, "__init__", lambda x: None):
            window = QMainWindow()
            assert window is not None

    def test_main_window_properties(self, main_window):
        """MainWindow has expected properties after initialization."""
        assert main_window.windowTitle() != ""
        assert main_window.width() >= 880
        assert main_window.height() >= 640
        assert main_window.theme is not None
        assert isinstance(main_window.theme, Theme)

    def test_main_window_ui_state(self, main_window):
        """UI state is initialized correctly."""
        assert main_window.ui_state["busy"] is False
        assert main_window.ui_state["launch_active"] is False
        assert main_window.ui_state["details"] is False
        assert main_window.ui_state["stepped_aside"] is False

    def test_main_window_central_widget(self, main_window):
        """Central widget and stack are created."""
        assert main_window.centralWidget() is not None
        assert main_window.stack is not None

    def test_main_window_pages(self, main_window):
        """Main page, settings, and changelog pages exist."""
        assert main_window.hero_page is not None
        assert main_window.settings_page is not None
        assert main_window.changelog_page is not None

    def test_injector_dll_load_mode_combo(self, main_window):
        """The DLL config uses a dropdown selecting file vs URL download."""
        _ = main_window.settings_page   # the Tools tab builds it lazily
        combo = main_window.dll_mode_combo
        assert isinstance(combo, QComboBox)
        assert combo.count() == 2
        assert combo.itemText(0) == tr("File")
        assert combo.itemText(1) == tr("Download")


# ======================================================================
# Theme Application Tests
# ======================================================================

class TestThemeApplication:
    """Test applying themes to the UI."""

    def test_apply_light_theme(self, main_window):
        """Applying light theme updates stylesheet."""
        main_window.settings["light_theme"] = True
        main_window.apply_theme()
        assert main_window.theme.dark is False

    def test_apply_dark_theme(self, main_window):
        """Applying dark theme updates stylesheet."""
        main_window.settings["light_theme"] = False
        main_window.apply_theme()
        assert main_window.theme.dark is True

    def test_apply_beta_theme(self, main_window):
        """Checking the Preview edition switches the theme to beta accent."""
        main_window.edition_buttons["preview"].setChecked(True)
        main_window.apply_theme()
        assert main_window.theme.beta is True

    def test_theme_switches_update(self, main_window):
        """SwitchRow widgets are updated when theme changes."""
        # Add a switch to track
        test_switch = main_window._switch("Test Toggle")
        assert test_switch in main_window._switches
        main_window.apply_theme()
        # No exception should be raised


# ======================================================================
# Profile Menu Tests
# ======================================================================

class TestProfileMenu:
    """Test profile switcher menu."""

    def test_profile_menu_creation(self, qapp):
        """A menu that has never been rebuilt offers nothing to click."""
        with mock.patch("bol.gui.QApplication.instance", return_value=qapp):
            menu = ProfileMenu(None)
            assert _button_labels(menu) == []

    def test_profile_menu_rebuild(self, qapp):
        """Every profile gets a row, and Default is always offered."""
        with mock.patch("bol.gui.QApplication.instance", return_value=qapp):
            menu = ProfileMenu(None)
            menu.rebuild([{"name": "Profile 1", "path": "/path/to/profile1"},
                          {"name": "Profile 2", "path": "/path/to/profile2"}],
                         None)
            labels = _button_labels(menu)
            assert tr("Default") in labels
            assert "Profile 1" in labels
            assert "Profile 2" in labels
            assert tr("+ New Profile…") in labels

    def test_profile_menu_rebuild_replaces_the_previous_rows(self, qapp):
        """Reopening the menu must not stack a second copy of every row."""
        with mock.patch("bol.gui.QApplication.instance", return_value=qapp):
            menu = ProfileMenu(None)
            profiles = [{"name": "Only", "path": "/p/only"}]
            menu.rebuild(profiles, None)
            first = _button_labels(menu)
            menu.rebuild(profiles, None)
            assert _button_labels(menu) == first

    def test_switching_a_profile_reports_its_path(self, qapp):
        with mock.patch("bol.gui.QApplication.instance", return_value=qapp):
            menu = ProfileMenu(None)
            menu.rebuild([{"name": "Second", "path": "/p/second"}], None)
            picked = []
            menu.switch.connect(picked.append)
            _button_named(menu, "Second").click()
            assert picked == ["/p/second"]

    def test_the_default_profile_switches_to_no_path(self, qapp):
        with mock.patch("bol.gui.QApplication.instance", return_value=qapp):
            menu = ProfileMenu(None)
            menu.rebuild([{"name": "Second", "path": "/p/second"}],
                         "/p/second")
            picked = []
            menu.switch.connect(picked.append)
            _button_named(menu, tr("Default")).click()
            assert picked == [None]


# ======================================================================
# Version Picker Tests
# ======================================================================

class TestVersionPicker:
    """Test version selection widget."""

    def test_version_picker_creation(self, qapp):
        """A fresh picker is empty and unfiltered."""
        with mock.patch("bol.gui.QApplication.instance", return_value=qapp):
            picker = VersionPicker(None)
            assert picker.list.count() == 0
            assert picker.search.text() == ""

    def test_version_picker_set_labels(self, qapp):
        """VersionPicker displays version labels."""
        with mock.patch("bol.gui.QApplication.instance", return_value=qapp):
            picker = VersionPicker(None)
            labels = ["1.0.0", "1.1.0", "1.2.0"]
            picker.set_labels(labels, "1.1.0")
            assert picker.list.count() == 3

    def test_installed_builds_are_marked_and_keep_their_label(self, qapp):
        """#376: the mark is drawn beside the label, never part of it --
        the label is what a pick is found again by."""
        from bol.gui import _InstalledMark
        with mock.patch("bol.gui.QApplication.instance", return_value=qapp):
            picker = VersionPicker(None)
            picker.set_labels(["1.0.0", "1.1.0", "2.0.0"], "1.0.0",
                              installed={"1.1.0"})
            marks = {picker.list.item(i).text():
                     bool(picker.list.item(i).data(_InstalledMark.ROLE))
                     for i in range(picker.list.count())}
            assert marks == {"1.0.0": False, "1.1.0": True, "2.0.0": False}
            picker.resize(260, 320)
            picker.grab()  # the delegate paints without a main window

    def test_the_window_marks_what_is_on_disk_now(self, qapp):
        """A build downloaded after the catalogue was loaded is marked."""
        with headless_window() as win:
            edition = {"id": "release"}
            win.ui_state["versions"] = [
                {"tag": "1.26.60.5", "beta": False, "edition": edition,
                 "installed": False},
                {"tag": "1.26.50.1", "beta": False, "edition": edition,
                 "installed": True},
            ]
            win.ui_state["labels"] = ["26.60", "26.50"]
            with mock.patch("bol.gui.installed_versions",
                            return_value={"1.26.60.5"}):
                assert win._installed_labels() == {"26.60"}
            with mock.patch("bol.gui.installed_versions",
                            side_effect=OSError("unreadable")):
                assert win._installed_labels() == {"26.50"}

    @staticmethod
    def _rows(win):
        listing = win.version_popup.list
        return [listing.item(i) for i in range(listing.count())]

    def test_the_newest_build_is_offered_before_it_is_installed(self, qapp):
        """#474: a player on 1.26.65 never saw 1.26.70 near PLAY -- the
        list held only the builds on disk -- and a Realm already on the new
        release refused the old one with "Terracotta". The edition's newest
        build is listed first, as "Latest release", marked not installed;
        older builds that are not on disk stay on the Installations page."""
        from bol.gui import _InstalledMark, _version_label
        edition = {"id": "release"}
        versions = [{"tag": tag, "beta": False, "edition": edition}
                    for tag in ("1.26.70.3", "1.26.65.1", "1.26.60.5")]
        with headless_window() as win, mock.patch(
                "bol.gui.installed_versions", return_value={"1.26.65.1"}):
            win.ui_state["versions"] = versions
            win.ui_state["labels"] = ["26.70", "26.65", "26.60"]
            win.ver_label.setText("26.65")
            win.open_picker()
            try:
                rows = self._rows(win)
                assert [row.text() for row in rows] == ["26.70", "26.65"]
                assert rows[0].data(_InstalledMark.ROLE_TITLE) == \
                    tr("Latest release")
                assert not rows[0].data(_InstalledMark.ROLE)
                assert rows[1].data(_InstalledMark.ROLE)
                # The build being played stays the one selected.
                assert win.version_popup.list.currentItem() is rows[1]

                # A catalogue that arrives while the list is open is shown
                # the same way.
                win._on_versions_loaded(versions)
                assert [row.text() for row in self._rows(win)] == \
                    [_version_label(v) for v in versions[:2]]
            finally:
                win.version_popup.close()

    def test_the_newest_build_on_disk_is_listed_once(self, qapp):
        """Nothing changes for a player already on the newest build, nor
        for one with nothing installed yet."""
        from bol.gui import _play_bar_choices
        labels = ["26.70", "26.65", "26.60"]
        assert _play_bar_choices(labels, {"26.70", "26.60"}) == \
            ["26.70", "26.60"]
        assert _play_bar_choices(labels, set()) == ["26.70"]
        assert _play_bar_choices([], {"26.70"}) == []


class TestRememberedVersion:
    """The build the launcher comes back to (issue #214).

    The picker shows a shortened label -- "26.44" for 1.26.44.3 -- and the
    selection used to be saved in that shape. Nothing could read it back: the
    installer answered "no longer listed" and took the newest build instead,
    so a launcher restarted after playing an older build silently downloaded
    another 2.5 GB of game.
    """

    RELEASE = {"id": "release", "name": "Minecraft for Windows", "beta": False}

    def _versions(self):
        return [
            {"tag": "1.26.50.1", "beta": False, "edition": self.RELEASE,
             "installed": False},
            {"tag": "1.26.44.3", "beta": False, "edition": self.RELEASE,
             "installed": True},
            {"tag": "1.26.42.1", "beta": False, "edition": self.RELEASE,
             "installed": True},
        ]

    def _picked(self, window, saved):
        with mock.patch("bol.gui.load_settings", lambda: {"mc_version": saved}):
            window._on_versions_loaded(self._versions())
        return window.selected_version()["tag"]

    def test_the_build_last_played_is_the_one_offered(self, main_window):
        assert self._picked(main_window, "1.26.44.3") == "1.26.44.3"

    def test_a_selection_saved_by_an_older_release_still_resolves(self,
                                                                  main_window):
        # "26.44" is what the chip used to write.
        assert self._picked(main_window, "26.44") == "1.26.44.3"

    def test_an_unknown_build_falls_back_to_the_newest(self, main_window):
        assert self._picked(main_window, "1.20.0.1") == "1.26.50.1"

    def test_nothing_saved_offers_the_newest(self, main_window):
        assert self._picked(main_window, "") == "1.26.50.1"

    def test_choosing_a_build_saves_the_build_and_not_the_label(self,
                                                                main_window):
        saved = {}
        with mock.patch("bol.gui.load_settings", lambda: dict(saved)), \
                mock.patch("bol.gui.save_settings", saved.update):
            main_window._on_versions_loaded(self._versions())
            main_window.set_version("26.44")
            main_window._flush_pending_settings()
        assert saved["mc_version"] == "1.26.44.3"


class TestEachEditionKeepsItsBuild:
    """#434: going to another game and back kept the newest build.

    The picker took each edition's first, newest, entry, and ``mc_version``
    holds one build for the whole launcher, so a trip to Dungeons replaced
    the Minecraft build chosen (and installed) with the newest one, which
    PLAY then downloaded.
    """

    RELEASE = {"id": "release", "name": "Minecraft for Windows", "beta": False}
    PREVIEW = {"id": "preview", "name": "Minecraft Preview", "beta": True}

    def _versions(self):
        from bol import xodus
        return [
            {"tag": "1.26.70.2", "beta": False, "edition": self.RELEASE,
             "installed": False},
            {"tag": "1.26.65.1", "beta": False, "edition": self.RELEASE,
             "installed": False},
            {"tag": "1.26.44.3", "beta": False, "edition": self.RELEASE,
             "installed": True},
            {"tag": "1.26.80.21", "beta": True, "edition": self.PREVIEW,
             "installed": False},
            {"tag": "1.26.80.20", "beta": True, "edition": self.PREVIEW,
             "installed": False},
            {"tag": "current", "beta": False,
             "edition": xodus.edition("dungeons"), "installed": True,
             "build": "1.17.0.0"},
            {"tag": "current", "beta": False,
             "edition": xodus.edition("legends"), "installed": False,
             "build": None},
        ]

    @staticmethod
    def _tag(window):
        picked = window.selected_version()
        return picked and (picked["edition"]["id"], picked["tag"])

    def _choose_older_release(self, window):
        window.settings = {"network_updates": "off"}
        with mock.patch("bol.gui.load_settings", lambda: {}):
            window._on_versions_loaded(self._versions())
        assert self._tag(window) == ("release", "1.26.70.2")
        window.set_version("26.44")
        assert self._tag(window) == ("release", "1.26.44.3")

    def test_going_to_another_game_and_back_keeps_the_build(self,
                                                            main_window):
        self._choose_older_release(main_window)
        for other in ("dungeons", "legends"):
            main_window._on_edition_rail_clicked(other)
            assert self._tag(main_window)[0] == other
            main_window._on_edition_rail_clicked("release")
            assert self._tag(main_window) == ("release", "1.26.44.3"), other
        # The build PLAY starts is the one shown, not the newest.
        assert main_window.settings["mc_version"] == "1.26.44.3"

    def test_each_edition_comes_back_to_its_own_choice(self, main_window):
        # Release and Preview share BEDROCK EDITION's tile (#495); each
        # channel still keeps the build chosen in it.
        self._choose_older_release(main_window)
        main_window.select_edition("preview")
        # An edition with nothing chosen yet still opens on its newest.
        assert self._tag(main_window) == ("preview", "1.26.80.21")
        main_window.set_version(next(
            label for label, v in zip(main_window.ui_state["labels"],
                                      main_window.ui_state["versions"])
            if v["tag"] == "1.26.80.20"))
        main_window.select_edition("release")
        assert self._tag(main_window) == ("release", "1.26.44.3")
        main_window.select_edition("preview")
        assert self._tag(main_window) == ("preview", "1.26.80.20")

    def test_minecraft_s_tile_comes_back_to_the_channel_chosen_last(
            self, main_window):
        """#495: BEDROCK EDITION's tile is Release, Preview and UWP. Back
        from Dungeons it opens on the build chosen last, Preview's here, and
        the tile is lit whichever channel that is."""
        self._choose_older_release(main_window)
        main_window.set_version(next(
            label for label, v in zip(main_window.ui_state["labels"],
                                      main_window.ui_state["versions"])
            if v["tag"] == "1.26.80.20"))
        rail = main_window.rail_edition_buttons
        assert rail["release"].isChecked()
        main_window._on_edition_rail_clicked("dungeons")
        assert rail["dungeons"].isChecked()
        main_window._on_edition_rail_clicked("release")
        assert self._tag(main_window) == ("preview", "1.26.80.20")
        assert rail["release"].isChecked()
        assert main_window.settings["bedrock_channel"] == "preview"
        # And Release again once a release is picked.
        main_window.set_version("26.44")
        main_window._on_edition_rail_clicked("dungeons")
        main_window._on_edition_rail_clicked("release")
        assert self._tag(main_window) == ("release", "1.26.44.3")

    def test_the_choices_survive_a_restart(self, main_window, temp_settings_dir):
        settings_file = temp_settings_dir / "settings.json"
        self._choose_older_release(main_window)
        main_window._on_edition_rail_clicked("dungeons")
        main_window._flush_pending_settings()
        on_disk = json.loads(settings_file.read_text())
        assert on_disk["mc_version"] == "current"
        assert on_disk["ui_edition"] == "dungeons"
        assert on_disk["edition_versions"]["release"] == "1.26.44.3"

        # Next start: Dungeons comes back, then Minecraft is picked.
        main_window.settings = dict(on_disk)
        main_window._on_versions_loaded(self._versions())
        assert self._tag(main_window) == ("dungeons", "current")
        main_window._on_edition_rail_clicked("release")
        assert self._tag(main_window) == ("release", "1.26.44.3")

    def test_a_build_gone_from_the_list_falls_back_to_the_newest(
            self, main_window):
        self._choose_older_release(main_window)
        main_window._on_edition_rail_clicked("dungeons")
        main_window.settings["edition_versions"]["release"] = "1.20.0.1"
        main_window._on_edition_rail_clicked("release")
        assert self._tag(main_window) == ("release", "1.26.70.2")

    def test_keep_up_to_date_still_moves_to_the_newest(self, main_window):
        self._choose_older_release(main_window)
        main_window._on_edition_rail_clicked("dungeons")
        main_window.settings["auto_update_game"] = True
        main_window._on_edition_rail_clicked("release")
        assert self._tag(main_window) == ("release", "1.26.70.2")

    def test_switching_keep_up_to_date_on_shows_the_newest_at_once(
            self, main_window):
        """The newest build of the game on screen, which PLAY downloads;
        a Store title has only the one."""
        self._choose_older_release(main_window)
        main_window._set_auto_update_game(True)
        assert self._tag(main_window) == ("release", "1.26.70.2")
        main_window._set_auto_update_game(False)
        main_window._on_edition_rail_clicked("preview")
        main_window.set_version(next(
            label for label, v in zip(main_window.ui_state["labels"],
                                      main_window.ui_state["versions"])
            if v["tag"] == "1.26.80.20"))
        main_window._set_auto_update_game(True)
        assert self._tag(main_window) == ("preview", "1.26.80.21")
        main_window._on_edition_rail_clicked("dungeons")
        main_window._set_auto_update_game(True)
        assert self._tag(main_window) == ("dungeons", "current")

    def test_a_background_merge_keeps_the_build(self, main_window):
        """Another edition's list arriving later leaves the choice alone,
        and a fresh Minecraft list keeps the build chosen in it."""
        self._choose_older_release(main_window)
        main_window._on_edition_rail_clicked("dungeons")
        main_window._on_edition_rail_clicked("release")
        release = [v for v in self._versions()
                   if v["edition"]["id"] == "release"]
        main_window._on_versions_loaded(release, merge=True)
        assert self._tag(main_window) == ("release", "1.26.44.3")


class TestOneTileForMinecraftForWindows:
    """#495: Release, Preview and UWP behind one BEDROCK EDITION tile, as
    the official launcher and Blockintosh show Minecraft, and every build in
    the list beside PLAY naming its channel."""

    @staticmethod
    def _versions():
        from bol import xodus

        def entry(edition_id, tag, beta=False, build=None):
            return {"tag": tag, "beta": beta,
                    "edition": xodus.edition(edition_id),
                    "installed": False, "build": build}

        return ([entry("release", tag)
                 for tag in ("1.26.70.3", "1.26.65.1", "1.26.60.5")]
                + [entry("preview", tag, beta=True)
                   for tag in ("1.26.80.21", "1.26.80.20")]
                + [entry("dungeons", "current", build="1.17.0.0")]
                + [entry("education", "1.21.90.0")]
                + [entry("uwp", tag)
                   for tag in ("1.21.51.1", "1.20.81.1", "1.16.100.4")])

    def test_preview_and_uwp_have_no_tile_of_their_own(self, main_window):
        rail = main_window.rail_edition_buttons
        assert "release" in rail
        assert "preview" not in rail
        assert "uwp" not in rail
        for other in ("dungeons", "dungeons2", "legends", "education"):
            assert other in rail
        # The channels are still editions of their own underneath.
        assert "preview" in main_window.edition_buttons
        assert "uwp" in main_window.edition_buttons

    def _open(self, win, installed):
        from bol.gui import _InstalledMark
        with mock.patch.object(type(win), "_installed_labels",
                               lambda _self: set(installed)), \
                mock.patch("bol.gui.load_settings",
                           lambda: {"mc_version": "1.26.65.1",
                                    "ui_edition": "release"}):
            win._on_versions_loaded(self._versions())
            win.open_picker()
        listing = win.version_popup.list
        return [(listing.item(i).text(),
                 listing.item(i).data(_InstalledMark.ROLE_TITLE))
                for i in range(listing.count())]

    def test_the_list_beside_play_holds_every_channel(self, main_window):
        try:
            rows = self._open(main_window,
                              {"26.65", "26.80.20  ·  BETA",
                               "1.16.100  ·  UWP"})
        finally:
            main_window.version_popup.close()
        assert rows == [
            ("26.70", tr("Latest release")),
            ("26.65", f"{tr('Stable')} 26.65"),
            ("26.80.21  ·  BETA", tr("Latest preview")),
            ("26.80.20  ·  BETA", f"{tr('Preview')} 26.80.20"),
            ("1.16.100  ·  UWP", f"{tr('UWP')} 1.16.100"),
        ]

    def test_uwp_s_newest_is_not_offered_until_it_is_chosen(
            self, main_window):
        """The UWP channel ended with 1.21.114: New installation lists every
        build of it. A UWP build chosen and not installed yet stays listed,
        the one PLAY installs."""
        try:
            rows = self._open(main_window, set())
            assert [text for text, _title in rows] == \
                ["26.70", "26.65", "26.80.21  ·  BETA"]
            main_window.version_popup.close()
            main_window.set_version("1.21.51  ·  UWP")
            assert main_window.selected_version()["edition"]["id"] == "uwp"
            assert main_window.rail_edition_buttons["release"].isChecked()
            main_window.open_picker()
            listing = main_window.version_popup.list
            texts = [listing.item(i).text() for i in range(listing.count())]
            assert "1.21.51  ·  UWP" in texts
            assert listing.currentItem().text() == "1.21.51  ·  UWP"
        finally:
            main_window.version_popup.close()

    def test_another_game_lists_its_own_builds_alone(self, main_window):
        from bol.gui import _VersionRowDelegate
        main_window._on_versions_loaded(self._versions())
        main_window._on_edition_rail_clicked("education")
        main_window.open_picker()
        try:
            listing = main_window.version_popup.list
            edu_texts = [listing.item(i).text() for i in range(listing.count())]
        finally:
            main_window.version_popup.close()
        assert edu_texts == ["1.21.90  ·  EDU"]

        main_window._on_edition_rail_clicked("dungeons")
        main_window.open_picker()
        try:
            listing = main_window.version_popup.list
            texts = [listing.item(i).text() for i in range(listing.count())]
            store_sub = listing.item(0).data(_VersionRowDelegate.ROLE_SUBTITLE)
        finally:
            main_window.version_popup.close()
        assert texts == [tr("Microsoft Store"), "Steam"]
        assert store_sub == "Dungeons  ·  1.17.0.0"

    def test_the_offer_takes_every_channel_s_newest(self):
        from bol.gui import _play_bar_choices
        labels = ["26.70", "26.65", "26.80.21  ·  BETA", "1.21.51  ·  UWP"]
        assert _play_bar_choices(labels, {"26.65"},
                                 {"26.70", "26.80.21  ·  BETA"}) == \
            ["26.70", "26.65", "26.80.21  ·  BETA"]


class TestOtherTitlesInThePicker:
    """Minecraft Dungeons, Dungeons II and Legends beside Stable and Preview."""

    RELEASE = {"id": "release", "name": "Minecraft for Windows", "beta": False}

    def _versions(self):
        from bol import xodus
        return [
            {"tag": "1.26.63.1", "beta": False, "edition": self.RELEASE,
             "installed": True},
            {"tag": "current", "beta": False,
             "edition": xodus.edition("dungeons"), "installed": True,
             "build": "1.17.0.0"},
            {"tag": "current", "beta": False,
             "edition": xodus.edition("legends"), "installed": False,
             "build": None},
            {"tag": "current", "beta": False,
             "edition": xodus.edition("dungeons2"), "installed": True,
             "build": "1.0.12.0"},
        ]

    def test_each_edition_has_a_toggle(self, main_window):
        buttons = main_window.edition_buttons
        assert list(buttons)[:2] == ["release", "preview"]
        assert buttons["dungeons"].accessibleName() == "Dungeons"
        assert buttons["legends"].accessibleName() == "Legends"
        assert buttons["dungeons2"].accessibleName() == "Dungeons II"
        assert main_window.stable_btn is buttons["release"]
        assert main_window.preview_btn is buttons["preview"]

    def test_labels_name_the_title_and_its_build(self):
        from bol.gui import _version_label
        versions = self._versions()
        assert _version_label(versions[1]) == "Dungeons  ·  1.17.0.0"
        assert _version_label(versions[2]) == "Legends  ·  latest"
        assert _version_label(versions[3]) == "Dungeons II  ·  1.0.12.0"
        assert _version_label(versions[0]) == "26.63"

    def test_edition_of_an_entry_in_every_shape(self):
        from bol.gui import _version_edition_id
        assert _version_edition_id({"edition": {"id": "dungeons"}}) == \
            "dungeons"
        assert _version_edition_id({"edition": "release"}) == "release"
        assert _version_edition_id({"beta": True}) == "preview"
        assert _version_edition_id(None) == "release"

    def test_choosing_dungeons_shows_and_saves_dungeons(self, main_window):
        saved = {}
        with mock.patch("bol.gui.load_settings", lambda: dict(saved)), \
                mock.patch("bol.gui.save_settings", saved.update):
            main_window._on_versions_loaded(self._versions())
            main_window.edition_buttons["dungeons"].click()
            picked = main_window.selected_version()
            main_window._flush_pending_settings()
        assert picked["edition"]["id"] == "dungeons"
        assert main_window.edition_buttons["dungeons"].isChecked()
        assert saved["mc_version"] == "current"
        assert saved["ui_edition"] == "dungeons"
        assert saved["show_betas"] is False

    def test_choosing_dungeons_ii_is_not_choosing_dungeons(self, main_window):
        saved = {}
        with mock.patch("bol.gui.load_settings", lambda: dict(saved)), \
                mock.patch("bol.gui.save_settings", saved.update):
            main_window._on_versions_loaded(self._versions())
            main_window.edition_buttons["dungeons2"].click()
            picked = main_window.selected_version()
            main_window._flush_pending_settings()
        assert picked["edition"]["id"] == "dungeons2"
        assert picked["build"] == "1.0.12.0"
        assert main_window.edition_buttons["dungeons2"].isChecked()
        assert not main_window.edition_buttons["dungeons"].isChecked()
        assert saved["ui_edition"] == "dungeons2"
        assert saved["mc_version"] == "current"

    def test_dungeons_ii_has_its_own_tile_and_header(self, main_window):
        from bol.gui import MainWindow
        rail = main_window.rail_edition_buttons
        assert "dungeons2" in rail
        for edition_id in ("dungeons", "dungeons2", "legends"):
            assert MainWindow._edition_sub_label(edition_id) == "Microsoft Store"
        assert MainWindow._EDITION_HEADER_TITLES["dungeons2"] == \
            "MINECRAFT DUNGEONS II"
        # Its pixel icon is its own, not Dungeons' one.
        two = main_window.edition_logo("dungeons2", 16).toImage()
        one = main_window.edition_logo("dungeons", 16).toImage()
        assert not two.isNull()
        assert two != one

    def test_edition_titles_omit_colon_on_standalone_titles(self, main_window):
        from bol.gui import MainWindow
        rail = main_window.rail_edition_buttons
        for eid in ("release", "java"):
            assert rail[eid]._brand_caption == "MINECRAFT:"
            assert MainWindow._EDITION_HEADER_TITLES[eid].startswith(
                "MINECRAFT: "
            )
        for eid in ("dungeons", "dungeons2", "legends", "education"):
            assert rail[eid]._brand_caption == "MINECRAFT"
            assert MainWindow._EDITION_HEADER_TITLES[eid].startswith(
                "MINECRAFT "
            )
            assert ":" not in MainWindow._EDITION_HEADER_TITLES[eid]

    def test_the_saved_title_is_offered_again(self, main_window):
        with mock.patch("bol.gui.load_settings",
                        lambda: {"mc_version": "current",
                                 "ui_edition": "legends"}):
            main_window._on_versions_loaded(self._versions())
            picked = main_window.selected_version()
        assert picked["edition"]["id"] == "legends"
        assert main_window.edition_buttons["legends"].isChecked()


    # -- #429: Minecraft's list of builds out of reach -----------------
    def _store_titles_only(self):
        return self._versions()[1:]

    def test_an_unreadable_minecraft_list_does_not_select_dungeons(
            self, main_window):
        """The other titles list without the network; they arrive in the
        background merge, and used to take the selection, so PLAY
        downloaded Dungeons for a Minecraft owner (#429)."""
        with mock.patch("bol.gui.load_settings", lambda: {}):
            main_window._on_versions_loaded(self._store_titles_only(),
                                            merge=True)
        assert main_window.selected_version() is None
        assert main_window.edition_buttons["release"].isChecked()
        assert not main_window.edition_buttons["dungeons"].isChecked()

    def test_a_full_refresh_without_minecraft_selects_nothing_either(
            self, main_window):
        for saved in ({}, {"mc_version": "current"}):
            with mock.patch("bol.gui.load_settings", lambda: dict(saved)):
                main_window._on_versions_loaded(self._store_titles_only())
            assert main_window.selected_version() is None, saved
            assert main_window.edition_buttons["release"].isChecked()

    def test_another_games_build_does_not_stay_beside_play(self,
                                                           main_window):
        """A visit to Dungeons left its build beside PLAY on the pages of
        the games whose list could not be read, and PLAY on Minecraft's
        page started Dungeons (#429 by the rail)."""
        with mock.patch("bol.gui.load_settings", lambda: {}):
            main_window._on_versions_loaded(self._store_titles_only())
            for page in ("release", "preview", "education", "uwp"):
                main_window._on_edition_rail_clicked("dungeons")
                assert main_window.selected_version()["edition"]["id"] \
                    == "dungeons"
                main_window._on_edition_rail_clicked(page)
                assert main_window.selected_version() is None, page
                assert main_window.edition_buttons[page].isChecked(), page

    def test_keeping_up_to_date_does_not_select_dungeons(self, main_window):
        """Switching "Keep Minecraft up to date" on put the first build
        listed beside PLAY at once, of whichever game: Dungeons', with
        Minecraft's own list out of reach (#429 by Settings)."""
        saved = {}
        with mock.patch("bol.gui.load_settings", lambda: dict(saved)), \
                mock.patch("bol.gui.save_settings", saved.update):
            main_window._on_versions_loaded(self._store_titles_only())
            main_window._set_auto_update_game(True)
            main_window._flush_pending_settings()
        assert saved["auto_update_game"] is True
        assert main_window.selected_version() is None
        assert main_window.edition_buttons["release"].isChecked()
        assert saved.get("ui_edition") != "dungeons"

    def test_play_says_the_list_could_not_be_read(self, main_window):
        from bol import gui
        with mock.patch.dict(gui._VERSION_LIST_ERRORS, {
                "release": "Could not read the list of Minecraft builds "
                           "(Remote end closed connection without response)."
        }), mock.patch.object(main_window, "warn_box") as box, \
                mock.patch("bol.gui.LaunchWorker") as worker:
            main_window.do_play()
        worker.assert_not_called()
        title, text = box.call_args.args[:2]
        assert title == "No Minecraft builds to install"
        assert "Remote end closed connection" in text

    def test_play_says_how_to_read_the_list_again_in_the_players_words(
            self, main_window):
        """PLAY's box said to "open the version picker and click ↻", which
        that picker does not have; clicking the version beside PLAY is what
        reads the list again. In English and translated."""
        from bol import gui, i18n
        shown = {}
        try:
            for code in ("en", "fr"):
                i18n.set_language(code)
                with mock.patch.dict(gui._VERSION_LIST_ERRORS, {
                        "release": "No connection to the internet."}), \
                        mock.patch.object(main_window, "warn_box") as box, \
                        mock.patch("bol.gui.LaunchWorker"):
                    main_window.do_play()
                shown[code] = box.call_args.args[:2]
        finally:
            i18n.set_language("en")
        title, text = shown["en"]
        assert "↻" not in text
        assert "click the version beside PLAY" in text
        assert "No connection to the internet." in text
        title, text = shown["fr"]
        assert title == "Aucune version de Minecraft à installer"
        assert "cliquez sur la version à côté de JOUER" in text
        assert "No connection to the internet." in text

    def test_ready_to_play_only_with_a_build_to_play(self, main_window):
        """Offline, a game whose list could not be read has no build beside
        PLAY, and the line under PLAY said "Ready to play." all the same."""
        from bol.i18n import tr
        ready = tr("Ready to play.")
        assert main_window.status_label.text() == ready     # as it starts
        with mock.patch("bol.gui.load_settings", lambda: {}):
            main_window._on_versions_loaded(self._store_titles_only())
            assert main_window.status_label.text() == ""
            main_window._on_edition_rail_clicked("dungeons")
            assert main_window.status_label.text() == ready
            main_window._on_edition_rail_clicked("release")
            assert main_window.status_label.text() == ""
            # Not idle: a message of something else stays.
            main_window.set_status("Removed Minecraft 1.26.44.3 — 2 GB freed.")
            main_window._on_edition_rail_clicked("dungeons")
            assert main_window.status_label.text().startswith("Removed")

    def test_the_picker_reads_an_unreadable_list_again(self, main_window):
        """PLAY's box says to open the version picker and read the list
        again; the click did nothing, and a game whose list could not be
        read (offline at start) had no build until a restart."""
        from bol import gui
        with mock.patch("bol.gui.load_settings", lambda: {}):
            main_window._on_versions_loaded(self._store_titles_only())
        with mock.patch.object(main_window, "refresh_versions") as reread:
            main_window.open_picker()       # still loading: nothing to do
            reread.assert_not_called()
            with mock.patch.dict(gui._VERSION_LIST_ERRORS,
                                 {"release": "Network is unreachable"}):
                main_window.open_picker()
            reread.assert_called_once()
            assert reread.call_args.kwargs["ignore_cache"] is True
            reading = main_window.status_label.text()
            assert reading
            reread.call_args.kwargs["on_done"]()
        assert main_window.status_label.text() != reading
        assert not main_window.version_popup.isVisible()

    def test_a_failed_list_read_is_remembered_and_forgotten(self):
        from bol import gui
        edition = {"id": "release", "beta": False}
        with mock.patch.dict(gui._VERSION_LIST_ERRORS, clear=True), \
                mock.patch.object(gui.log, "_LOG_SINK", lambda _line: None):
            with mock.patch("bol.gui.list_versions",
                            side_effect=OSError("reset by peer")):
                assert gui.MainWindow._fetch_edition_versions(edition) == []
            assert gui._VERSION_LIST_ERRORS["release"] == "reset by peer"
            with mock.patch("bol.gui.list_versions", return_value=[
                    {"version": "1.26.63.1"}]):
                assert gui.MainWindow._fetch_edition_versions(edition)
            assert "release" not in gui._VERSION_LIST_ERRORS


# ======================================================================
# Settings Persistence Tests
# ======================================================================

class TestSettingsPersistence:
    """Test settings are saved and loaded correctly."""

    def test_save_and_load_theme_setting(self, main_window, temp_settings_dir):
        """Theme setting persists across saves."""
        main_window.settings["light_theme"] = True
        from bol.gui import load_settings, save_settings
        save_settings(main_window.settings)

        loaded = load_settings()
        assert loaded.get("light_theme") is True

    def test_settings_file_created(self, temp_settings_dir):
        """Settings file is created on save."""
        from bol.gui import save_settings
        settings = {"test_key": "test_value"}
        save_settings(settings)


# ======================================================================
# Worker Thread Tests
# ======================================================================

class TestWorkerThread:
    """Test background worker threading."""

    def test_worker_creation(self):
        """Worker initializes with a callable."""
        def dummy_work():
            return "result"

        worker = Worker(dummy_work)
        assert worker is not None
        assert worker._fn is dummy_work

    def test_worker_emits_done_signal(self, qapp):
        """Worker emits done signal with result."""
        def dummy_work():
            return "test_result"

        worker = Worker(dummy_work)
        spy = QSignalSpy(worker.done)
        worker.run()

        # Check that signal was emitted
        assert spy.count() > 0

    def test_worker_emits_failed_signal(self, qapp):
        """Worker emits failed signal on exception."""
        def failing_work():
            raise ValueError("Test error")

        worker = Worker(failing_work)
        spy = QSignalSpy(worker.failed)
        worker.run()

        assert spy.count() > 0


# ======================================================================
# Log Display Tests
# ======================================================================

class TestLogDisplay:
    """Test activity log display."""

    def test_log_view_created(self, main_window):
        """Log view widget is created."""
        assert main_window.log_view is not None

    def test_log_drawer_initially_hidden(self, main_window):
        """Log drawer is hidden initially."""
        assert main_window.log_drawer.isHidden()

    def test_toggle_details_shows_log(self, main_window):
        """Toggling details shows the log drawer."""
        main_window.toggle_details()
        assert not main_window.log_drawer.isHidden()
        main_window.toggle_details()
        assert main_window.log_drawer.isHidden()

    def test_log_line_display(self, main_window):
        """A log line reaches the view verbatim."""
        main_window._on_log_line("Test log message")
        assert "Test log message" in main_window.log_view.toPlainText()


# ======================================================================
# Page Navigation Tests
# ======================================================================

class TestPageNavigation:
    """Test switching between main pages."""

    def test_hero_page_shown_initially(self, main_window):
        """Hero page is shown by default."""
        assert main_window.stack.currentWidget() is main_window.hero_page

    def test_toggle_settings_page(self, main_window):
        """Settings page toggles correctly."""
        main_window.toggle_settings()
        assert main_window.stack.currentWidget() is main_window.settings_page
        main_window.toggle_settings()
        assert main_window.stack.currentWidget() is main_window.hero_page

    def test_toggle_changelog_page(self, main_window):
        """Changelog page toggles correctly."""
        main_window.toggle_changelog()
        assert main_window.stack.currentWidget() is main_window.changelog_page
        main_window.toggle_changelog()
        assert main_window.stack.currentWidget() is main_window.hero_page


# ======================================================================
# UI State Tests
# ======================================================================

class TestUIState:
    """Test UI state management."""

    def test_set_busy_play_button(self, main_window):
        """Busy state changes play button to kill."""
        main_window._set_busy(True)
        assert tr("KILL") in main_window.play_btn.text()
        main_window._set_busy(False)
        assert tr("PLAY") in main_window.play_btn.text()

    def test_step_aside_for_game(self, main_window):
        """Step aside hides the window."""
        main_window._step_aside_for_game()
        assert main_window.ui_state["stepped_aside"]

    def test_come_back_from_game(self, main_window):
        """Coming back shows the window."""
        main_window._step_aside_for_game()
        main_window._come_back_from_game()
        assert not main_window.ui_state["stepped_aside"]


# ======================================================================
# Display Resolution Tests
# ======================================================================

class TestDisplayResolution:
    """Test X11/Wayland display handling."""

    def test_an_x11_session_is_left_alone(self):
        """With no WAYLAND_DISPLAY there is nothing better to recover to."""
        environ = {"DISPLAY": ":3"}
        assert _resolve_gui_display(environ=environ) == ":3"
        assert environ["DISPLAY"] == ":3"

    def test_a_live_display_is_kept_even_under_wayland(self, tmp_path):
        """Only an orphaned socket is worth moving off. A live display that
        is failing for a reason of its own (XAUTHORITY) has to keep failing,
        or the real cause is hidden."""
        listener = _serving_socket(tmp_path / "X7")
        try:
            environ = {"DISPLAY": ":7", "WAYLAND_DISPLAY": "wayland-0"}
            assert _resolve_gui_display(
                environ=environ, socket_dir=tmp_path, uid=os.getuid()) == ":7"
        finally:
            listener.close()

    def test_a_stale_display_moves_to_the_live_one(self, tmp_path):
        """The XWayland case this exists for: $DISPLAY names a socket that no
        longer accepts connections, and another one does."""
        (tmp_path / "X4").write_bytes(b"")      # orphaned file, not a socket
        listener = _serving_socket(tmp_path / "X9")
        try:
            environ = {"DISPLAY": ":4", "WAYLAND_DISPLAY": "wayland-0"}
            assert _resolve_gui_display(
                environ=environ, socket_dir=tmp_path, uid=os.getuid()) == ":9"
            assert environ["DISPLAY"] == ":9", (
                "the resolved display must be written back: Qt reads it from "
                "the environment, not from this return value")
        finally:
            listener.close()

    def test_nothing_live_leaves_the_display_untouched(self, tmp_path):
        """Better to fail on the display the session named than on one this
        picked."""
        environ = {"DISPLAY": ":4", "WAYLAND_DISPLAY": "wayland-0"}
        assert _resolve_gui_display(
            environ=environ, socket_dir=tmp_path, uid=os.getuid()) == ":4"
        assert environ["DISPLAY"] == ":4"

    def test_only_this_users_sockets_are_candidates(self, tmp_path):
        listener = _serving_socket(tmp_path / "X9")
        try:
            assert _owned_x11_socket_displays(
                tmp_path, uid=os.getuid()) == (":9",)
            assert _owned_x11_socket_displays(
                tmp_path, uid=os.getuid() + 1) == ()
        finally:
            listener.close()

    def test_a_missing_socket_directory_is_not_an_error(self, tmp_path):
        assert _owned_x11_socket_displays(tmp_path / "nope") == ()


# ======================================================================
# Settings Tab Tests
# ======================================================================

class TestSettingsTab:
    """Test settings interface."""

    def test_general_tab_created(self, main_window):
        """Settings carries all four tabs, in order."""
        tabs = main_window.settings_page.findChild(QTabWidget)
        assert [tabs.tabText(i) for i in range(tabs.count())] == [
            tr("General"), tr("Advanced"), tr("Tools"), tr("Network")]


# ======================================================================
# Account Row Tests
# ======================================================================

class TestAccountRow:
    """Test account status display."""

    def test_account_row_not_signed_in(self, main_window):
        """The pill starts on the signed-out wording, and the menu behind it
        offers Sign in for both accounts."""
        assert main_window.acct_text.text() == tr("Sign in")
        menu = main_window.accounts_menu
        assert menu.online.status.text() == tr("Offline")
        assert menu.online.button.text() == tr("Sign in")
        assert menu.download.button.text() == tr("Sign in")

    def test_refresh_account_row_in(self, main_window):
        """Signed in online: the menu says so and offers the way back out."""
        main_window._refresh_account_row("in")
        assert tr("Signed in") in main_window.accounts_menu.online.status.text()
        assert main_window.accounts_menu.online.button.text() == tr("Sign out")

    def test_refresh_account_row_out(self, main_window):
        """And back again."""
        main_window._refresh_account_row("in")
        main_window._refresh_account_row("out")
        assert main_window.accounts_menu.online.status.text() == tr("Offline")
        assert main_window.acct_text.text() == tr("Sign in")


# ======================================================================
# Switch Row Tests
# ======================================================================

class TestSwitchRow:
    """Test toggle switch row widgets."""

    def test_switch_row_creation(self):
        """SwitchRow shows its label and starts off."""
        row = SwitchRow("Test Toggle")
        assert row.layout().itemAt(0).widget().text() == "Test Toggle"
        assert row.isChecked() is False

    def test_switch_row_reports_each_change_once(self):
        """The initial setChecked runs before the signal is connected, so a
        row constructed already-on must not report a change nobody made."""
        row = SwitchRow("Test", checked=True)
        seen = []
        row.toggled.connect(seen.append)
        assert seen == []
        row.switch.setChecked(False)
        row.switch.setChecked(True)
        assert seen == [False, True]

    def test_switch_row_checked_state(self):
        """SwitchRow tracks checked state."""
        row = SwitchRow("Test", checked=True)
        assert row.isChecked() is True

    def test_switch_row_toggle(self):
        """SwitchRow can be toggled."""
        row = SwitchRow("Test", checked=False)
        row.switch.setChecked(True)
        assert row.isChecked() is True


# ======================================================================
# Status Row Tests
# ======================================================================

class TestStatusRow:
    """Test status display."""

    def test_status_label_created(self, main_window):
        """The idle window says so."""
        assert main_window.status_label.text() == tr("Ready to play.")

    def test_progress_bar_hidden_initially(self, main_window):
        """Progress bar is hidden initially."""
        assert main_window.progress.isHidden()

    def test_show_progress_bar(self, main_window):
        """Progress bar can be shown."""
        main_window.set_progress(50, 100)
        assert not main_window.progress.isHidden()


# ======================================================================
# Integration Test: Full Workflow
# ======================================================================

class TestFullWorkflow:
    """Integration tests for complete workflows."""

    def test_init_to_play_button_ready(self, main_window):
        """The window comes up idle, on PLAY rather than KILL."""
        assert main_window.play_btn.isEnabled()
        assert tr("PLAY") in main_window.play_btn.text()
        assert main_window.ui_state["busy"] is False

    def test_settings_open_and_close(self, main_window):
        """Settings can be opened and closed."""
        main_window.toggle_settings()
        assert main_window.stack.currentWidget() is main_window.settings_page
        main_window.toggle_settings()
        assert main_window.stack.currentWidget() is main_window.hero_page

    def test_multiple_toggles(self, main_window):
        """Multiple rapid toggles work correctly."""
        for _ in range(5):
            main_window.toggle_settings()
        # Odd number of toggles should land on the settings page
        assert main_window.stack.currentWidget() is main_window.settings_page

    def test_toggle_switch_resyncs_thumb_when_signals_blocked(self, main_window):
        """Reverting a visible ToggleSwitch under blockSignals(True) must not leave its thumb stuck ON."""
        from bol.gui import Theme, ToggleSwitch
        sw = ToggleSwitch(Theme())
        sw.show()
        sw.setChecked(True)
        sw._pos = 1.0
        sw.blockSignals(True)
        sw.setChecked(False)
        sw.blockSignals(False)
        assert not sw.isChecked()
        assert sw._anim_end == 0.0
        sw.close()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
