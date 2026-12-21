"""What the window says while Minecraft comes down from Microsoft.

The download is a single 2.3 GiB package, and both halves of the machinery
that used to report it counted in C++ ints: a Qt `int` in the worker's signal,
and the QProgressBar's own range. PySide6 wraps anything past 2 GiB into that
with nothing louder than a RuntimeWarning, so the total arrived negative,
`max(1, total)` turned it into 1, and the status line multiplied the byte
count by a hundred — "Downloading Minecraft…  24346886100%" on a bar that had
been full since the first chunk (issue #216).

These tests use the real figures from that report, so they fail on any signal
or widget that is narrower than the download it carries.
"""
# SPDX-License-Identifier: MIT

import unittest
from unittest import mock

from bol import gui
from tests.guiharness import headless_window, qt_app

# The 1.26.44.3 package, and roughly where the screenshot in #216 was taken.
PACKAGE_BYTES = 2469606195
PART_WAY = 243468861


class ProgressSignalWidthTests(unittest.TestCase):
    """The counts have to survive being emitted at all."""

    def _round_trip(self, worker):
        seen = []
        worker.progress.connect(lambda got, total: seen.append((got, total)))
        worker.progress.emit(PART_WAY, PACKAGE_BYTES)
        return seen

    def test_the_launch_worker_carries_a_multi_gigabyte_total(self):
        qt_app()
        seen = self._round_trip(gui.LaunchWorker({"edition": None,
                                                  "tag": "1.26.44.3"}))
        self.assertEqual(seen, [(PART_WAY, PACKAGE_BYTES)])

    def test_the_generic_worker_carries_a_multi_gigabyte_total(self):
        qt_app()
        seen = self._round_trip(gui.Worker(lambda: None))
        self.assertEqual(seen, [(PART_WAY, PACKAGE_BYTES)])


class ProgressReadoutTests(unittest.TestCase):
    """And to be reported as a proportion once they arrive."""

    def test_a_multi_gigabyte_download_reads_as_a_sane_percentage(self):
        qt_app()
        with headless_window() as window:
            window.set_progress(PART_WAY, PACKAGE_BYTES)
            status = window.status_label.text()

        self.assertIn("9%", status)
        self.assertNotIn("24346886100", status)

    def test_the_download_reads_the_same_through_the_worker_that_reports_it(self):
        # The whole path, wired as do_play() and _run_update() wire it: the
        # figure in the #216 screenshot came out of the signal, not out of
        # set_progress alone, and a signal that wraps its total makes every
        # reading downstream of it wrong however careful the reading is.
        qt_app()
        with headless_window() as window:
            worker = gui.LaunchWorker({"edition": None, "tag": "1.26.44.3"})
            worker.progress.connect(window.set_progress)
            worker.progress.emit(PART_WAY, PACKAGE_BYTES)
            status = window.status_label.text()

        self.assertEqual(status.split()[-1], "9%")

    def test_the_bar_tracks_the_download_instead_of_pinning_full(self):
        qt_app()
        with headless_window() as window:
            window.set_progress(PART_WAY, PACKAGE_BYTES)
            fraction = (window.progress.value() /
                        max(1, window.progress.maximum()))
            window.set_progress(PACKAGE_BYTES, PACKAGE_BYTES)
            finished = window.progress.value()
            maximum = window.progress.maximum()

        self.assertAlmostEqual(fraction, PART_WAY / PACKAGE_BYTES, places=2)
        self.assertEqual(finished, maximum)

    def test_the_percentage_never_passes_a_hundred(self):
        qt_app()
        with headless_window() as window:
            # xodus.py clamps this, but the reading must not depend on it:
            # a resumed download reports the bytes already on disk too.
            window.set_progress(PACKAGE_BYTES * 2, PACKAGE_BYTES)
            self.assertIn("100%", window.status_label.text())
            self.assertEqual(window.progress.value(),
                             window.progress.maximum())

    def test_a_total_nobody_knows_yet_sweeps_instead_of_claiming_zero(self):
        qt_app()
        with headless_window() as window:
            window.set_progress(PART_WAY, 0)
            # An indeterminate QProgressBar is the 0..0 range, and reporting
            # "0%" for a download already under way would be worse than
            # reporting nothing.
            self.assertEqual(
                (window.progress.minimum(), window.progress.maximum()), (0, 0))
            self.assertNotIn("%", window.status_label.text())


class PlayNamesWhatItDownloadsTests(unittest.TestCase):
    """PLAY's bar read "Downloading Minecraft…" for whatever its setup
    fetched without a progress of its own, xodus-cli included (#481)."""

    def test_the_helper_is_named(self):
        from bol import xodus
        qt_app()
        with headless_window() as window:
            worker = gui.LaunchWorker({"edition": None, "tag": "1.26.63.1"})
            game = []
            worker.progress.connect(lambda *a: game.append(a))
            worker.named_progress.connect(window.set_named_progress)
            worker._download_progress(1_000_000, 4_000_000, xodus.CLI_LABEL)
            status = window.status_label.text()
            fraction = (window.progress.value() /
                        max(1, window.progress.maximum()))
        self.assertEqual(status,
                         "Downloading the sign-in helper (xodus-cli)…  25%")
        self.assertAlmostEqual(fraction, 0.25, places=2)
        self.assertEqual(game, [])

    def test_the_other_downloads_are_not_called_minecraft(self):
        qt_app()
        with headless_window() as window:
            worker = gui.LaunchWorker({"edition": None, "tag": "1.26.63.1"})
            worker.named_progress.connect(window.set_named_progress)
            worker._download_progress(50, 100, "SSL certificates")
            status = window.status_label.text()
        self.assertEqual(status, "Downloading…  50%")

    def test_the_game_download_keeps_its_name(self):
        qt_app()
        with headless_window() as window:
            window.set_named_progress("xodus-cli", 1, 2)
            window.set_progress(PART_WAY, PACKAGE_BYTES)
            status = window.status_label.text()
        self.assertEqual(status, "Downloading Minecraft…  9%")

    def test_play_names_the_helper_it_downloads(self):
        # The whole path: PLAY's setup fetches xodus-cli through download(),
        # which has no progress of its own to hand on.
        import tempfile
        from pathlib import Path

        from bol import util, xodus
        qt_app()
        statuses = []

        class Body:
            status = 200
            headers = {"Content-Length": str(4 * 65536)}
            chunks = [b"x" * 65536] * 4

            def read(self, _size=-1):
                return self.chunks.pop() if self.chunks else b""

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        with headless_window() as window, \
                tempfile.TemporaryDirectory() as tmp:
            worker = gui.LaunchWorker({"edition": None, "tag": "1.26.63.1"})
            worker.progress.connect(window.set_progress)
            worker.named_progress.connect(window.set_named_progress)
            worker.named_progress.connect(
                lambda *a: statuses.append(window.status_label.text()))

            def setup(*args, **kwargs):
                with mock.patch.object(util.urllib.request, "urlopen",
                                       return_value=Body()):
                    util.download("https://example.invalid/xodus-cli.tar.gz",
                                  Path(tmp) / "xodus-cli.tar.gz",
                                  xodus.CLI_LABEL)
                raise xodus.NotSignedIn("No Microsoft account is linked.")

            with mock.patch.object(gui, "setup_or_join", side_effect=setup), \
                    mock.patch.object(gui, "launch") as launch:
                worker.run()
        launch.assert_not_called()
        self.assertEqual(statuses, [
            f"Downloading the sign-in helper (xodus-cli)…  {pct}%"
            for pct in (25, 50, 75, 100)])

    def test_the_engine_is_named(self):
        from bol import winegdk
        qt_app()
        with headless_window() as window:
            worker = gui.LaunchWorker({"edition": None, "tag": "1.26.63.1"})
            worker.named_progress.connect(window.set_named_progress)
            worker._download_progress(1_000_000, 4_000_000,
                                      winegdk.ENGINE_LABEL)
            status = window.status_label.text()
        self.assertEqual(status, "Downloading the game engine…  25%")

    def _play_into_the_engine(self, proton_source, step, label):
        """What PLAY's status line says while its setup downloads the engine.

        The whole path, from PLAY through gamesetup._do_setup to the
        engine's archive: ``step`` is the setup function that prepares the
        engine, and stands in for it downloading its archive under ``label``
        with whatever progress the setup hands it.
        """
        import inspect
        import tempfile
        from pathlib import Path

        from bol import gamesetup, util
        from bol.log import BolError
        qt_app()
        statuses = []

        class Body:
            status = 200
            headers = {"Content-Length": str(4 * 65536)}
            chunks = [b"x" * 65536] * 4

            def read(self, _size=-1):
                return self.chunks.pop() if self.chunks else b""

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        real = getattr(gamesetup, step)

        def prepare_engine(*args, **kwargs):
            progress = inspect.signature(real).bind(
                *args, **kwargs).arguments.get("progress")
            with mock.patch.object(util.urllib.request, "urlopen",
                                   return_value=Body()):
                util.download_first(
                    ["https://example.invalid/engine.tar.gz"],
                    Path(tmp) / "engine.tar.gz", label, progress=progress,
                    fetch=util.download)
            raise BolError("The test ends with the engine's download.")

        def setup(edition, version, progress=None, **kwargs):
            return gamesetup._do_setup(progress=progress)

        with headless_window() as window, \
                tempfile.TemporaryDirectory() as tmp:
            worker = gui.LaunchWorker({"edition": None, "tag": "1.26.63.1"})
            worker.progress.connect(window.set_progress)
            worker.named_progress.connect(window.set_named_progress)
            for signal in (worker.progress, worker.named_progress):
                signal.connect(
                    lambda *a: statuses.append(window.status_label.text()))
            settings = {"game_dir": tmp, "proton_source": proton_source}
            with mock.patch.object(gui, "setup_or_join", side_effect=setup), \
                    mock.patch.object(gui, "launch") as launch, \
                    mock.patch.object(gamesetup.hostarch, "problem",
                                      return_value=None), \
                    mock.patch.object(gamesetup, "mkdirs"), \
                    mock.patch.object(gamesetup,
                                      "prune_legacy_game_archives"), \
                    mock.patch.object(gamesetup, "load_settings",
                                      return_value=settings), \
                    mock.patch.object(gamesetup, "ensure_login_deps"), \
                    mock.patch.object(gamesetup, "_build_root",
                                      return_value=True), \
                    mock.patch.object(gamesetup, "edition_for_dir",
                                      return_value=None), \
                    mock.patch.object(gamesetup.uwp, "is_uwp",
                                      return_value=False), \
                    mock.patch.object(gamesetup, "is_bedrock",
                                      return_value=False), \
                    mock.patch.object(gamesetup, "uses_xbox_live",
                                      return_value=False), \
                    mock.patch.object(gamesetup, step,
                                      side_effect=prepare_engine):
                worker.run()
        launch.assert_not_called()
        return statuses

    def test_play_names_the_engine_it_downloads(self):
        # Handed the game's progress, the engine read "Downloading
        # Minecraft…" from 0% again, as if the game's own download had
        # started over.
        from bol import winegdk
        statuses = self._play_into_the_engine(
            "winegdk", "ensure_winegdk", winegdk.ENGINE_LABEL)
        self.assertEqual(statuses, [
            f"Downloading the game engine…  {pct}%"
            for pct in (25, 50, 75, 100)])

    def test_a_custom_gdk_proton_is_not_called_minecraft_either(self):
        # The engine from proton_url, downloaded the same way.
        statuses = self._play_into_the_engine(
            "proton", "ensure_proton", "GDK-Proton (custom)")
        self.assertEqual(statuses, [
            f"Downloading…  {pct}%" for pct in (25, 50, 75, 100)])

    def test_the_launcher_update_is_not_called_minecraft(self):
        # Update now downloads the launcher's own new version, and its bar
        # read "Downloading Minecraft…" as well.
        from PySide6.QtWidgets import QWidget
        qt_app()
        statuses = []
        with headless_window() as window:
            def self_update(rel, progress=None):
                for got in (1, 2, 4):
                    progress(got, 4)
                    statuses.append(window.status_label.text())
                return "ok", "Updated."

            with mock.patch.object(gui, "self_update", self_update), \
                    mock.patch.object(window, "_start_worker",
                                      side_effect=lambda _slot, w: w.run()), \
                    mock.patch.object(window, "_restart_prompt"):
                window._run_update({"version": "3.0.3"}, QWidget())
        self.assertEqual(statuses, [
            f"Downloading the launcher update…  {pct}%"
            for pct in (25, 50, 100)])


class _Reached(Exception):
    """A step has reported its progress; what it does next is not tested."""


class PlayNamesTheUwpStepsTests(unittest.TestCase):
    """Preparing a UWP build hands PLAY's progress to the download of
    wine-uwp, the Windows files, the DirectX runtimes, the building of the
    prefix, and PLAY's bar read every one of them as "Downloading
    Minecraft…", from 0% again each time."""

    def setUp(self):
        from tests.test_uwp import _Paths  # noqa: PLC0415
        self.paths = _Paths(self)
        self.harvest = self.paths.share / "packaging" / "harvest"
        self.harvest.mkdir(parents=True)

    @staticmethod
    def _reports(*ticks):
        """What a step reports through: ``ticks``, then it stops there."""
        def stand_in(*args, **kwargs):
            progress = kwargs.get("progress") or next(
                arg for arg in reversed(args) if callable(arg))
            for got, total in ticks:
                progress(got, total)
            raise _Reached
        return stand_in

    def _statuses(self, step):
        qt_app()
        statuses = []
        with headless_window() as window:
            worker = gui.LaunchWorker({"edition": None, "tag": "1.21.51.1"})
            worker.progress.connect(window.set_progress)
            worker.named_progress.connect(window.set_named_progress)
            for signal in (worker.progress, worker.named_progress):
                signal.connect(
                    lambda *_: statuses.append(window.status_label.text()))
            with self.assertRaises(_Reached):
                step(worker._progress)
            # The game's own download, after: the step's name went with it.
            worker._progress(1, 4)
        return statuses

    def test_wine_uwp_is_named(self):
        from bol import uwp  # noqa: PLC0415
        with mock.patch.object(uwp, "_fetch_pinned",
                               self._reports((1, 4), (2, 4))):
            statuses = self._statuses(uwp.ensure_runtime)
        self.assertEqual(statuses, [
            "Downloading the UWP engine (wine-uwp)…  25%",
            "Downloading the UWP engine (wine-uwp)…  50%",
            "Downloading Minecraft…  25%"])

    def test_the_windows_files_are_named(self):
        from types import SimpleNamespace  # noqa: PLC0415

        from bol import uwp  # noqa: PLC0415
        (self.harvest / "manifest.txt").write_text(
            "Windows/System32/twinapi.appcore.dll\n")
        iso = SimpleNamespace(size=uwp.WINDOWS_EVAL_ISO_SIZE,
                              url="https://example.invalid/windows.iso",
                              fetched=0)
        with mock.patch.object(uwp.wim.HttpFile, "open", return_value=iso), \
                mock.patch.object(uwp.wim, "decompression_pool",
                                  return_value=None), \
                mock.patch.object(uwp.wim, "open_iso_wim",
                                  return_value=object()), \
                mock.patch.object(uwp.wim, "harvest",
                                  self._reports((0, 4), (3, 4))):
            statuses = self._statuses(uwp.ensure_windows_files)
        self.assertEqual(statuses, [
            "Downloading the Windows files for wine-uwp…  0%",
            "Downloading the Windows files for wine-uwp…  75%",
            "Downloading Minecraft…  25%"])

    def test_the_directx_runtimes_are_named(self):
        from bol import uwp  # noqa: PLC0415
        with mock.patch.object(uwp, "_fetch_pinned", self._reports((2, 4))):
            statuses = self._statuses(uwp.ensure_d3d_runtime)
        self.assertEqual(statuses, [
            "Downloading the DirectX runtimes…  50%",
            "Downloading Minecraft…  25%"])

    def test_the_debug_symbols_are_named(self):
        import os  # noqa: PLC0415

        from bol import uwp  # noqa: PLC0415
        from tests.test_uwp import _RESOLVE_SYMBOLS  # noqa: PLC0415
        (self.harvest / "resolve_symbols.py").write_text(_RESOLVE_SYMBOLS)
        system32 = uwp.windows_dir() / "Windows" / "System32"
        system32.mkdir(parents=True)
        (system32 / "twinapi.appcore.dll").write_text("AAAA1")
        with mock.patch.dict(os.environ, {
                "XDG_CACHE_HOME": str(self.paths.root / "xdg-cache")}), \
                mock.patch.object(uwp, "download", self._reports((3, 4))):
            statuses = self._statuses(uwp.prefetch_symbols)
        self.assertEqual(statuses, [
            "Downloading the debug symbols for wine-uwp…  75%",
            "Downloading Minecraft…  25%"])

    def test_building_the_prefix_is_named_without_a_figure(self):
        # new-prefix.sh says nothing of how far it is: its progress is the
        # half-second call that lets KILL stop it, and the line kept saying
        # "Downloading Minecraft…  100%" for the minutes it takes.
        from bol import uwp  # noqa: PLC0415
        with mock.patch("bol.prefix.prefix_processes", return_value=[]), \
                mock.patch.object(uwp, "download",
                                  side_effect=AssertionError("no symbols")), \
                mock.patch.object(uwp, "_run", self._reports((0, 0), (0, 0))):
            statuses = self._statuses(uwp.ensure_prefix)
        self.assertEqual(statuses, [
            "Building the Wine prefix for the UWP builds (a few minutes)…",
            "Building the Wine prefix for the UWP builds (a few minutes)…",
            "Downloading Minecraft…  25%"])

    def test_the_store_framework_is_named(self):
        from bol import uwp  # noqa: PLC0415
        with mock.patch.object(uwp, "_fetch_pinned", self._reports((4, 4))):
            statuses = self._statuses(uwp.ensure_store_engagement)
        self.assertEqual(statuses, [
            "Downloading the Microsoft Store framework…  100%",
            "Downloading Minecraft…  25%"])


class InstallationsPageNamesTheUwpStepsTests(unittest.TestCase):
    """Installing a UWP build from the Installations page hands the same
    steps the installation's progress, and the page read every one of them
    as "Downloading <build>…", from 0% again each time. It says what PLAY's
    bar says for them."""

    LABEL = "1.21.51.1 (UWP)"

    def setUp(self):
        from tests.test_uwp import _Paths  # noqa: PLC0415
        self.paths = _Paths(self)
        (self.paths.share / "packaging" / "harvest").mkdir(parents=True)

    def _texts(self, step, language=None):
        """What the page's banner said while ``step`` ran, then while the
        build's own download did."""
        from PySide6.QtCore import QCoreApplication  # noqa: PLC0415

        from bol import i18n  # noqa: PLC0415
        qt_app()
        texts = []

        def setup(_edition, _tag, progress):
            try:
                step(progress)
            except _Reached:
                pass
            progress(1, 4)  # the build's own download, after

        with headless_window() as window, \
                mock.patch("bol.gui_installations.install_build_only", setup), \
                mock.patch("bol.xodus.download_stage",
                           return_value="downloading"), \
                mock.patch.object(window, "set_version"), \
                mock.patch.object(window, "refresh_builds"):
            if language:
                # After the window: it sets the language it was saved with.
                i18n.set_language(language)
                self.addCleanup(i18n.set_language, "en")
            page = window.installations_page
            banner = page.install_status
            shown = banner.setText
            banner.setText = lambda text: (texts.append(text), shown(text))
            page._start_install_build({"edition": None, "tag": "1.21.51.1"},
                                      self.LABEL)
            self.assertTrue(window._workers["install-build"].wait(10000))
            QCoreApplication.processEvents()
        return texts

    def test_wine_uwp_is_named(self):
        from bol import uwp  # noqa: PLC0415
        reports = PlayNamesTheUwpStepsTests._reports((1, 4), (2, 4))
        with mock.patch.object(uwp, "_fetch_pinned", reports):
            texts = self._texts(uwp.ensure_runtime)
        self.assertEqual(texts, [
            "Preparing 1.21.51.1 (UWP)…",
            "Downloading the UWP engine (wine-uwp)…  25%",
            "Downloading the UWP engine (wine-uwp)…  50%",
            "Downloading 1.21.51.1 (UWP)…  25%"])

    def test_the_directx_runtimes_are_named(self):
        from bol import uwp  # noqa: PLC0415
        reports = PlayNamesTheUwpStepsTests._reports((3, 4))
        with mock.patch.object(uwp, "_fetch_pinned", reports):
            texts = self._texts(uwp.ensure_d3d_runtime)
        self.assertEqual(texts, [
            "Preparing 1.21.51.1 (UWP)…",
            "Downloading the DirectX runtimes…  75%",
            "Downloading 1.21.51.1 (UWP)…  25%"])

    def test_building_the_prefix_is_named_without_a_figure(self):
        from bol import uwp  # noqa: PLC0415
        reports = PlayNamesTheUwpStepsTests._reports((0, 0), (0, 0))
        with mock.patch("bol.prefix.prefix_processes", return_value=[]), \
                mock.patch.object(uwp, "download",
                                  side_effect=AssertionError("no symbols")), \
                mock.patch.object(uwp, "_run", reports):
            texts = self._texts(uwp.ensure_prefix)
        self.assertEqual(texts, [
            "Preparing 1.21.51.1 (UWP)…",
            "Building the Wine prefix for the UWP builds (a few minutes)…",
            "Building the Wine prefix for the UWP builds (a few minutes)…",
            "Downloading 1.21.51.1 (UWP)…  25%"])

    def test_the_page_says_it_in_the_players_language(self):
        from bol import uwp  # noqa: PLC0415
        reports = PlayNamesTheUwpStepsTests._reports((1, 4))
        with mock.patch.object(uwp, "_fetch_pinned", reports):
            texts = self._texts(uwp.ensure_runtime, language="fr")
        self.assertEqual(texts[1],
                         "Téléchargement du moteur UWP (wine-uwp)…  25%")


class DownloadsAtStartAreNamedTests(unittest.TestCase):
    """A UWP build links DXVK beside itself before each start, and downloads
    it again when the link is gone. That download was made outside the
    download hooks PLAY's worker sets up, so PLAY's bar said nothing of it;
    and under them it would have read "Downloading…", without saying
    what."""

    def setUp(self):
        from tests.test_uwp import _Paths  # noqa: PLC0415
        self.paths = _Paths(self)

    def test_the_directx_runtimes_downloaded_at_start_are_named(self):
        from bol import util, uwp  # noqa: PLC0415
        qt_app()
        statuses = []

        class Body:
            status = 200
            headers = {"Content-Length": str(2 * 65536)}
            reads = 0

            def read(self, _size=-1):
                Body.reads += 1
                return b"x" * 65536 if Body.reads <= 2 else b""

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def start(**_kwargs):
            # What launch() does for a UWP build whose DXVK link is gone.
            with mock.patch.object(util.urllib.request, "urlopen",
                                   return_value=Body()), \
                    self.assertRaises(uwp.UwpError):
                uwp.ensure_d3d_runtime()  # the made-up bytes are not DXVK

        with headless_window() as window, \
                mock.patch.object(gui, "setup_or_join"), \
                mock.patch.object(gui, "launch", side_effect=start):
            worker = gui.LaunchWorker({"edition": None, "tag": "1.21.51.1"})
            worker.named_progress.connect(window.set_named_progress)
            worker.named_progress.connect(
                lambda *_: statuses.append(window.status_label.text()))
            worker.run()
        self.assertEqual(statuses, [
            "Downloading the DirectX runtimes…  50%",
            "Downloading the DirectX runtimes…  100%"])

    def test_a_download_without_a_progress_is_named_by_its_step(self):
        from bol.util import progress_step  # noqa: PLC0415
        qt_app()
        worker = gui.LaunchWorker({"edition": None, "tag": "1.21.51.1"})
        seen = []
        worker.named_progress.connect(
            lambda what, got, total: seen.append((what, got, total)))
        with progress_step("d3d-runtime"):
            worker._download_progress(1, 4, "dxvk 2.6.2")
        worker._download_progress(1, 4, "something else")
        self.assertEqual(seen, [("d3d-runtime", 1, 4), ("", 1, 4)])


class KillStopsTheDownloadTests(unittest.TestCase):
    """KILL during PLAY's download stops the download (#202)."""

    def test_a_stop_ends_the_download_at_its_next_progress_report(self):
        from bol.log import Cancelled
        qt_app()
        worker = gui.LaunchWorker({"edition": None, "tag": "1.26.63.1"})
        seen = []
        worker.progress.connect(lambda got, total: seen.append(got))
        worker._progress(1, PACKAGE_BYTES)
        with mock.patch("bol.xodus.cancel_download") as stop:
            self.assertTrue(worker.cancel())
        stop.assert_called_once_with()
        with self.assertRaises(Cancelled):
            worker._progress(2, PACKAGE_BYTES)
        self.assertEqual(seen, [1])

    def test_a_stop_after_setup_never_starts_the_game(self):
        qt_app()
        worker = gui.LaunchWorker({"edition": None, "tag": "1.26.63.1"})
        stopped, failed = [], []
        worker.cancelled.connect(stopped.append)
        worker.failed.connect(failed.append)

        def setup(*args, **kwargs):
            # The stop arrives while setup is busy with something that never
            # reports progress, a prefix being made, say.
            worker.cancel()

        with mock.patch.object(gui, "setup_or_join", side_effect=setup), \
                mock.patch("bol.xodus.cancel_download"), \
                mock.patch.object(gui, "launch") as launch:
            worker.run()
        launch.assert_not_called()
        self.assertEqual(len(stopped), 1)
        self.assertEqual(failed, [])

    def test_kill_stops_a_download_that_reports_no_progress(self):
        # xodus-cli is fetched without a progress of its own; KILL said
        # "Stopping the download…" and the download went on, then PLAY
        # asked for the Store sign-in a minute later (#481).
        import tempfile
        from pathlib import Path

        from bol import util, xodus
        qt_app()
        worker = gui.LaunchWorker({"edition": None, "tag": "1.26.63.1"})
        stopped, asked = [], []
        worker.cancelled.connect(stopped.append)
        worker.needs_store_signin.connect(asked.append)
        reads = []

        class Body:
            status = 200
            headers = {"Content-Length": str(4 * 65536)}

            def read(self, _size=-1):
                reads.append(1)
                if len(reads) == 2:
                    worker.cancel()
                return b"x" * 65536 if len(reads) <= 4 else b""

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "xodus-cli.tar.gz"

            def setup(*args, **kwargs):
                with mock.patch.object(util.urllib.request, "urlopen",
                                       return_value=Body()):
                    util.download("https://example.invalid/xodus-cli.tar.gz",
                                  dest, "Xodus downloader")
                raise xodus.NotSignedIn("No Microsoft account is linked.")

            with mock.patch.object(gui, "setup_or_join", side_effect=setup), \
                    mock.patch("bol.xodus.cancel_download"), \
                    mock.patch.object(gui, "launch") as launch:
                worker.run()
            self.assertFalse(dest.exists())
            # What it had is kept, for the next one to resume from.
            self.assertEqual(
                dest.with_suffix(".gz.part").stat().st_size, 2 * 65536)
        launch.assert_not_called()
        self.assertEqual(len(stopped), 1)
        self.assertEqual(asked, [])
        self.assertEqual(len(reads), 2)

    def test_kill_wins_over_what_the_setup_trips_on_next(self):
        from bol import xodus
        qt_app()
        worker = gui.LaunchWorker({"edition": None, "tag": "1.26.63.1"})
        stopped, asked, failed = [], [], []
        worker.cancelled.connect(stopped.append)
        worker.needs_store_signin.connect(asked.append)
        worker.failed.connect(failed.append)

        def setup(*args, **kwargs):
            worker.cancel()
            raise xodus.NotSignedIn("No Microsoft account is linked.")

        with mock.patch.object(gui, "setup_or_join", side_effect=setup), \
                mock.patch("bol.xodus.cancel_download"):
            worker.run()
        self.assertEqual(len(stopped), 1)
        self.assertEqual((asked, failed), ([], []))

    def test_once_the_game_runs_kill_is_for_wine_again(self):
        qt_app()
        worker = gui.LaunchWorker({"edition": None, "tag": "1.26.63.1"})
        worker._setting_up = False
        self.assertFalse(worker.cancel())


if __name__ == "__main__":
    unittest.main()
