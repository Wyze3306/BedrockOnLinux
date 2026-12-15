"""The "Report a problem" window: what it shows, what it sends, and that it
sends nothing by itself. Collection and both ways out are replaced by fakes;
nothing here opens a connection or a browser."""
# SPDX-License-Identifier: MIT

import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QCoreApplication, QEvent  # noqa: E402
from PySide6.QtGui import QDesktopServices  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

from bol import gui, gui_report, report  # noqa: E402
from tests.guiharness import (  # noqa: E402
    headless_window,
    qt_app,
    shown_texts,
)
from tests.test_scrub import KNOWN, TRAPPED  # noqa: E402

pytestmark = pytest.mark.gui

ISSUE = "https://github.com/Wyze3306/BedrockOnLinux/issues/401"


def pump(until, timeout=5.0):
    """Run the event loop until `until()` is true; whether it became so."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        if until():
            return True
        time.sleep(0.005)
    return False


class DialogCase(unittest.TestCase):
    relay = "off"

    def setUp(self):
        qt_app()
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        logs = Path(self.directory.name)
        (logs / "minecraft.log").write_text(TRAPPED, encoding="utf-8")
        (logs / "proton.log").write_text(TRAPPED, encoding="utf-8")
        self.sent = []
        self.browsed = []
        self.collected_with = []
        environ = mock.patch.dict("os.environ",
                                  {report.RELAY_ENV: self.relay})
        environ.start()
        self.addCleanup(environ.stop)

        def collect(activity_log=None):
            self.collected_with.append(activity_log)
            return report.collect(activity_log=activity_log, settings={},
                                  logs_dir=logs, identity=list(KNOWN))

        def send(sending, url):
            self.sent.append((sending.payload(), url))
            return ISSUE

        def browse(sending):
            self.browsed.append(sending.full_text())
            return (logs / "bedrock-on-linux-report-x.txt",
                    "https://github.com/Wyze3306/BedrockOnLinux/issues/new",
                    True)

        self.fakes = {"collect": collect, "send": send,
                      "open_in_browser": browse}

    def dialog(self, **overrides):
        options = dict(self.fakes, activity_log="xx Game closed (exit 139)")
        options.update(overrides)
        dialog = gui_report.ReportDialog(**options)
        self.addCleanup(self._dispose, dialog)
        return dialog

    @staticmethod
    def _dispose(dialog):
        dialog.done(0)
        dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def ready(self, **overrides):
        dialog = self.dialog(**overrides)
        self.assertTrue(pump(lambda: dialog.report is not None))
        return dialog


class PreviewTests(DialogCase):
    def test_every_piece_is_listed_with_its_exact_text(self):
        dialog = self.ready()
        self.assertEqual(self.collected_with, ["xx Game closed (exit 139)"])
        for key in ("message", "launcher", "system", "graphics", "settings",
                    "activity", "log:minecraft.log", "log:proton.log"):
            self.assertIn(key, dialog.rows)
        row = dialog.rows["log:minecraft.log"]
        self.assertTrue(row.view.isHidden())
        row.toggle.setChecked(True)
        self.assertFalse(row.view.isHidden())
        self.assertEqual(row.view.toPlainText(),
                         dialog.report.piece("log:minecraft.log").text)
        self.assertNotIn("marguerite", row.view.toPlainText().lower())
        self.assertIn("Already removed", dialog.removed.text())

    def test_the_players_own_words_are_shown_as_they_will_be_sent(self):
        dialog = self.ready()
        dialog.rows["message"].toggle.setChecked(True)
        dialog.title_edit.setText("Crash for marguerite.duval@courriel.example")
        dialog.comment_edit.setPlainText("It happens in La Ferme de Mamie.")
        shown = dialog.rows["message"].view.toPlainText()
        self.assertIn("Title: Crash for <email>", shown)
        self.assertIn("It happens in <world>.", shown)
        self.assertFalse(dialog.rows["message"].check.isEnabled())

    def test_the_destination_is_named_before_anything_is_sent(self):
        dialog = self.ready()
        self.assertIn("Nothing is sent by the launcher", dialog.where.text())
        self.assertIn("github.com/Wyze3306/BedrockOnLinux", dialog.where.text())
        self.assertEqual(dialog.send_btn.text(), "Send with my browser")
        self.assertTrue(dialog.browser_btn.isHidden())

    def test_send_waits_for_a_title_and_for_the_collection(self):
        release = threading.Event()

        def slow(activity_log=None):
            release.wait(5)
            return self.fakes["collect"](activity_log)

        dialog = self.dialog(collect=slow)
        dialog.title_edit.setText("A real title")
        self.assertFalse(dialog.send_btn.isEnabled())
        release.set()
        self.assertTrue(pump(lambda: dialog.send_btn.isEnabled()))
        dialog.title_edit.setText("ab")
        self.assertFalse(dialog.send_btn.isEnabled())

    def test_opening_the_window_sends_nothing(self):
        dialog = self.ready()
        dialog.title_edit.setText("A real title")
        dialog.rows["system"].toggle.setChecked(True)
        pump(lambda: False, timeout=0.2)
        self.assertEqual((self.sent, self.browsed), ([], []))

    def test_a_failed_collection_still_lets_the_player_write(self):
        def broken(activity_log=None):
            raise RuntimeError("no sysfs")

        dialog = self.ready(collect=broken)
        self.assertIn("could not be collected", dialog.status.text())
        dialog.title_edit.setText("Still a report")
        self.assertTrue(dialog.send_btn.isEnabled())

    def test_copy_puts_the_whole_report_on_the_clipboard(self):
        dialog = self.ready()
        dialog.title_edit.setText("A real title")
        dialog.copy_btn.click()
        copied = QApplication.clipboard().text()
        self.assertIn("Title: A real title", copied)
        self.assertIn("Game log (minecraft.log)", copied)
        self.assertEqual((self.sent, self.browsed), ([], []))


class BrowserRouteTests(DialogCase):
    def test_send_saves_copies_and_explains(self):
        dialog = self.ready()
        dialog.title_edit.setText("FPS drops when breaking blocks")
        dialog.rows["log:proton.log"].check.setChecked(False)
        dialog.send_btn.click()
        self.assertEqual(len(self.browsed), 1)
        self.assertEqual(self.sent, [])
        self.assertIn("Game log (minecraft.log)", self.browsed[0])
        self.assertNotIn("Engine log (proton.log)", self.browsed[0])
        self.assertEqual(dialog.pages.currentIndex(), 1)
        self.assertEqual(dialog.done_title.text(), "Finish in your browser")
        self.assertIn("bedrock-on-linux-report-x.txt", dialog.done_text.text())
        self.assertIn("Nothing has been sent by the launcher",
                      dialog.done_text.text())
        self.assertEqual(QApplication.clipboard().text(), self.browsed[0])
        self.assertFalse(dialog.done_folder.isHidden())

    def test_show_the_file_names_the_folder_when_nothing_opens_one(self):
        dialog = self.ready()
        dialog.title_edit.setText("FPS drops when breaking blocks")
        dialog.send_btn.click()
        self.assertTrue(dialog.done_said.isHidden())
        # No xdg-open on PATH and Qt with nothing to hand the folder to:
        # the click used to raise FileNotFoundError and say nothing.
        with tempfile.TemporaryDirectory() as empty, \
                mock.patch.dict("os.environ", {"PATH": empty}), \
                mock.patch.object(QDesktopServices, "openUrl",
                                  return_value=False):
            dialog.done_folder.click()
        self.assertFalse(dialog.done_said.isHidden())
        self.assertIn(str(dialog.saved_path.parent), dialog.done_said.text())
        self.assertIn("Nothing on this computer opens folders",
                      dialog.done_said.text())


class RelayRouteTests(DialogCase):
    relay = "https://reports.example/v1/report"

    def test_the_relay_host_is_named_and_the_browser_stays_on_offer(self):
        dialog = self.ready()
        self.assertIn("Sent to reports.example", dialog.where.text())
        self.assertEqual(dialog.send_btn.text(), "Send")
        self.assertFalse(dialog.browser_btn.isHidden())

    def test_the_send_button_stays_in_the_players_language(self):
        """Made with tr("Send"), the button read "Send", "Sending…" or
        "Send with my browser" in English at its first update."""
        from bol import i18n  # noqa: PLC0415
        i18n.set_language("fr")
        self.addCleanup(i18n.set_language, "en")
        dialog = self.ready()
        dialog.title_edit.setText("Le jeu se fige au menu")
        self.assertEqual(dialog.send_btn.text(), "Envoyer")
        dialog._sending = True
        dialog._sync_buttons()
        self.assertEqual(dialog.send_btn.text(), "Envoi…")
        dialog._sending = False
        dialog.relay = None
        dialog._sync_buttons()
        self.assertEqual(dialog.send_btn.text(),
                         "Envoyer avec mon navigateur")

    def test_the_buttons_fit_the_window_in_every_language(self):
        """Over the launcher, in its style, the row of buttons needed more
        than the window's 740 px in German, Greek, Dutch and Ukrainian:
        "Meinen Browser verwenden" and "In einer Datei speichern…" were cut
        at both ends, and the others squeezed."""
        from bol import i18n  # noqa: PLC0415
        self.addCleanup(i18n.set_language, "en")
        cut = {}
        with headless_window() as window:
            for code, _name in i18n.LANGUAGES:
                i18n.set_language(code)
                # As the launcher opens it: over its window, in its style.
                dialog = gui_report.ReportDialog(
                    window, theme=window.theme, **self.fakes)
                dialog.title_edit.setText("x")
                dialog.show()
                QCoreApplication.processEvents()
                squeezed = sorted(
                    button.text() for button in
                    dialog.pages.widget(0).findChildren(QPushButton)
                    if button.isVisible()
                    and button.width() < button.sizeHint().width())
                self._dispose(dialog)
                if squeezed:
                    cut[code] = squeezed
        self.assertEqual(cut, {})

    def test_send_files_the_report_and_shows_the_link(self):
        dialog = self.ready()
        dialog.title_edit.setText("FPS drops when breaking blocks")
        dialog.comment_edit.setPlainText("Every time, since yesterday.")
        dialog.rows["settings"].check.setChecked(False)
        dialog.send_btn.click()
        self.assertTrue(pump(lambda: dialog.pages.currentIndex() == 1))
        (payload, url), = self.sent
        self.assertEqual(url, self.relay)
        self.assertEqual(payload["title"], "FPS drops when breaking blocks")
        self.assertEqual(payload["comment"], "Every time, since yesterday.")
        self.assertNotIn("Launcher settings", payload["summary"])
        self.assertIn("== System ==", payload["summary"])
        self.assertEqual(dialog.done_title.text(), "Report filed")
        self.assertIn(ISSUE, dialog.done_text.text())
        dialog.done_copy.click()
        self.assertEqual(QApplication.clipboard().text(), ISSUE)
        self.assertTrue(dialog.done_folder.isHidden())

    AUTO = ("The launcher showed this error:\nCannot start Minecraft: "
            "shared Minecraft files are in use by another BedrockOnLinux "
            "profile or are being updated.")

    def test_the_launchers_own_words_are_marked_as_such(self):
        dialog = self.ready(title="Minecraft could not start",
                            comment=self.AUTO)
        dialog.send_btn.click()
        self.assertTrue(pump(lambda: dialog.pages.currentIndex() == 1))
        (payload, _url), = self.sent
        self.assertIs(payload["auto"], True)

    def test_a_word_of_the_players_makes_it_their_report(self):
        for title, comment in (
                ("Minecraft could not start", self.AUTO + "\nSince today."),
                ("It will not start", self.AUTO),
                ("FPS drops when breaking blocks", "")):
            self.sent.clear()
            dialog = self.ready(title="Minecraft could not start",
                                comment=self.AUTO)
            dialog.title_edit.setText(title)
            dialog.comment_edit.setPlainText(comment)
            dialog.send_btn.click()
            self.assertTrue(pump(lambda d=dialog: d.pages.currentIndex() == 1))
            (payload, _url), = self.sent
            self.assertIs(payload["auto"], False, title)
        # Opened from the menu: nothing the launcher wrote, ever automatic.
        self.sent.clear()
        dialog = self.ready()
        dialog.title_edit.setText("Minecraft could not start")
        dialog.comment_edit.setPlainText(self.AUTO)
        dialog.send_btn.click()
        self.assertTrue(pump(lambda: dialog.pages.currentIndex() == 1))
        self.assertIs(self.sent[0][0]["auto"], False)

    def test_a_problem_already_reported_points_at_its_issue(self):
        def duplicate(sending, url):
            self.sent.append((sending.payload(), url))
            filed = report.Filed(ISSUE)
            filed.duplicate = True
            return filed

        dialog = self.ready(send=duplicate, title="Minecraft could not start",
                            comment=self.AUTO)
        dialog.send_btn.click()
        self.assertTrue(pump(lambda: dialog.pages.currentIndex() == 1))
        self.assertEqual(dialog.done_title.text(), "Already reported")
        self.assertIn("already been reported", dialog.done_text.text())
        self.assertIn(ISSUE, dialog.done_text.text())
        self.assertNotIn("Thank you", dialog.done_text.text())
        self.assertEqual(dialog.done_open.text(), "Open the issue")
        self.assertEqual(dialog.result_url, ISSUE)
        self.assertTrue(dialog.done_folder.isHidden())

    def test_a_plain_link_from_an_older_send_is_a_filed_report(self):
        dialog = self.ready(title="Minecraft could not start",
                            comment=self.AUTO)
        dialog.send_btn.click()
        self.assertTrue(pump(lambda: dialog.pages.currentIndex() == 1))
        self.assertEqual(dialog.done_title.text(), "Report filed")

    def test_a_refusal_is_shown_and_the_browser_offered(self):
        def refused(_report, _url):
            raise report.ReportError("Too many reports were sent.")

        dialog = self.ready(send=refused)
        dialog.title_edit.setText("FPS drops when breaking blocks")
        dialog.send_btn.click()
        self.assertTrue(pump(lambda: "Too many" in dialog.status.text()))
        self.assertEqual(dialog.pages.currentIndex(), 0)
        self.assertIn("Use my browser", dialog.status.text())
        self.assertTrue(dialog.send_btn.isEnabled())
        dialog.browser_btn.click()
        self.assertEqual(len(self.browsed), 1)

    def test_closing_waits_for_the_thread_it_started(self):
        """A QThread that outlives its window aborts the process."""
        started, release = threading.Event(), threading.Event()

        def slow(_report, _url):
            started.set()
            release.wait(5)
            return ISSUE

        dialog = self.ready(send=slow)
        dialog.title_edit.setText("FPS drops when breaking blocks")
        dialog.send_btn.click()
        self.assertTrue(started.wait(5))
        workers = list(dialog._workers)
        threading.Timer(0.2, release.set).start()
        dialog.done(0)
        self.assertTrue(all(worker.isFinished() for worker in workers))
        self.assertEqual(dialog._workers, [])
        self.assertEqual(dialog.pages.currentIndex(), 0)


class LauncherWindowTests(unittest.TestCase):
    def setUp(self):
        qt_app()
        real = report.collect
        fake = mock.patch.object(
            report, "collect", lambda activity_log=None: real(
                activity_log=activity_log, settings={},
                logs_dir="/nonexistent", identity=list(KNOWN)))
        fake.start()
        self.addCleanup(fake.stop)

    def test_the_window_opens_once_with_the_activity_log(self):
        with headless_window() as window:
            window.log_view.setPlainText("xx Game closed (exit 139)")
            dialog = window.open_report()
            self.assertIs(window.open_report(), dialog)
            self.assertTrue(pump(lambda: dialog.report is not None))
            self.assertEqual(dialog.report.piece("activity").text,
                             "xx Game closed (exit 139)")

    def test_closing_the_launcher_closes_it_first(self):
        with headless_window() as window:
            dialog = window.open_report()
            workers = list(dialog._workers)
        self.assertTrue(all(worker.isFinished() for worker in workers))
        self.assertEqual(dialog._workers, [])

    def test_tools_and_the_menu_both_lead_to_it(self):
        with headless_window() as window, \
                mock.patch.object(window, "open_report") as opened:
            _ = window.settings_page   # the Tools tab builds lazily
            wanted = {gui.tr("Report"), gui.tr("Report a problem…")}
            labels = [button for button in window.findChildren(QPushButton)
                      if button.text() in wanted]
            self.assertEqual(sorted(b.text() for b in labels),
                             sorted(wanted))
            for button in labels:
                button.click()
            self.assertEqual(opened.call_count, 2)

    def test_a_failed_launch_offers_the_report(self):
        with headless_window() as window, \
                mock.patch.object(gui, "gpu_crash_acknowledgement_status",
                                  return_value=None), \
                mock.patch.object(window, "error_box") as box:
            window._play_failed("Game closed (exit 139)")
        box.assert_called_once_with("Minecraft could not start",
                                    "Game closed (exit 139)", report=True)

    def test_a_failure_the_player_fixes_offers_no_report(self):
        with headless_window() as window, \
                mock.patch.object(gui, "gpu_crash_acknowledgement_status",
                                  return_value=None), \
                mock.patch.object(window, "error_box") as box:
            window._play_failed_fixable("Free up some space")
        box.assert_called_once_with("Minecraft could not start",
                                    "Free up some space", report=False)

    def test_the_error_box_button_opens_it_with_the_error(self):
        def click_report(box):
            report_button = next(b for b in box.findChildren(QPushButton)
                                 if b.text() == "Report a problem…")
            box.clickedButton = lambda: report_button
            return 0

        with headless_window() as window, \
                mock.patch.object(gui.OreMessageBox, "exec", click_report), \
                mock.patch.object(window, "open_report") as opened:
            window.error_box("Minecraft could not start", "exit 139",
                             report=True)
            opened.assert_called_once()
            self.assertEqual(opened.call_args.kwargs["title"],
                             "Minecraft could not start")
            self.assertIn("exit 139", opened.call_args.kwargs["comment"])
            # An ordinary error has no such button.
            opened.reset_mock()
            with mock.patch.object(gui.OreMessageBox, "exec",
                                   lambda box: len(
                                       box.findChildren(QPushButton))) as _:
                window.error_box("Other", "message")
            opened.assert_not_called()



class InTheirLanguageTests(DialogCase):
    """The window spoke English whatever the player's language: its parts,
    sizes, notes and both done pages. Sent reports stay English (they are
    read by the maintainers); only what the window shows changes."""
    relay = "https://reports.example/v1/report"
    NB = "\u00a0"

    def setUp(self):
        super().setUp()
        from bol import i18n  # noqa: PLC0415
        i18n.set_language("fr")
        self.addCleanup(i18n.set_language, "en")

    def test_the_form_speaks_french(self):
        many = "\n".join(f"xx Step {i} done" for i in range(400))
        dialog = self.ready(activity_log=many)
        texts = shown_texts(dialog.pages.widget(0))
        for english in ("What will be sent", "System", "Graphics",
                        "Game log (minecraft.log)", "Show",
                        "Your title and comment",
                        "Always part of the report.",
                        "Title: what goes wrong, in one line"):
            self.assertNotIn(english, texts)
        for french in ("Ce qui sera envoyé", "Système", "Graphismes",
                       "Journal du jeu (minecraft.log)",
                       "Journal du moteur (proton.log)", "Afficher",
                       "Votre titre et votre commentaire",
                       "Fait toujours partie du rapport."):
            self.assertIn(french, texts)
        self.assertEqual(dialog.title_edit.placeholderText(),
                         f"Titre{self.NB}: ce qui ne va pas, en une ligne")
        self.assertTrue(dialog.comment_edit.placeholderText().startswith(
            "Que faisiez-vous"))
        self.assertTrue(dialog.removed.text().startswith(
            f"Déjà retiré de ce qui suit{self.NB}: "))
        self.assertIn(f"«{self.NB}Afficher{self.NB}»", dialog.removed.text())
        self.assertNotIn("Already removed", dialog.removed.text())
        self.assertTrue(dialog.where.text().startswith(
            "Envoyé à reports.example"))
        size = len(dialog.report.piece("activity").text)
        self.assertGreater(size, 999)
        self.assertEqual(dialog.rows["activity"].size.text(),
                         f"{size:,}".replace(",", "\u202f") + " caractères")
        dialog.rows["message"].toggle.setChecked(True)
        self.assertEqual(dialog.rows["message"].toggle.text(), "Masquer")
        # toPlainText() hands a no-break space back as a plain one.
        self.assertEqual(
            dialog.rows["message"].view.toPlainText().replace(self.NB, " "),
            "Titre : (pas encore de titre)\n\n(pas encore de commentaire)")

    def test_what_was_removed_is_counted_in_french(self):
        self.assertEqual(
            gui_report.removed_text({"IP addresses": 1, "paths": 3,
                                     "lines removed": 2, "tokens": 0}),
            "1 adresse IP, 2 lignes retirées, 3 chemins")

    def test_a_filed_report_is_told_in_french(self):
        dialog = self.ready()
        dialog.title_edit.setText("Le jeu se fige au menu")
        dialog.send_btn.click()
        self.assertTrue(pump(lambda: dialog.pages.currentIndex() == 1))
        self.assertEqual(dialog.done_title.text(), "Rapport déposé")
        self.assertTrue(dialog.done_text.text().startswith("Merci."))
        self.assertIn(ISSUE, dialog.done_text.text())
        self.assertEqual(dialog.done_open.text(), "Ouvrir le ticket")
        self.assertEqual(dialog.done_copy.text(), "Copier le lien")
        dialog.done_copy.click()
        self.assertEqual(dialog.done_copy.text(), "Copié ✓")
        # What reached the relay is still the maintainers' English.
        (payload, _url), = self.sent
        self.assertIn("== System ==", payload["summary"])

    def test_a_problem_already_reported_is_told_in_french(self):
        def duplicate(sending, url):
            filed = report.Filed(ISSUE)
            filed.duplicate = True
            return filed

        dialog = self.ready(send=duplicate)
        dialog.title_edit.setText("Le jeu se fige au menu")
        dialog.send_btn.click()
        self.assertTrue(pump(lambda: dialog.pages.currentIndex() == 1))
        self.assertEqual(dialog.done_title.text(), "Déjà signalé")
        self.assertIn(f"«{self.NB}Signaler un problème{self.NB}»",
                      dialog.done_text.text())

    def test_a_refusal_points_at_the_browser_in_french(self):
        def refused(_report, _url):
            raise report.ReportError("Too many reports were sent.")

        dialog = self.ready(send=refused)
        dialog.title_edit.setText("Le jeu se fige au menu")
        dialog.send_btn.click()
        self.assertTrue(pump(lambda: "Too many" in dialog.status.text()))
        self.assertIn(f"«{self.NB}Utiliser mon navigateur{self.NB}»",
                      dialog.status.text())

    def test_the_browser_route_is_told_in_french(self):
        dialog = self.ready()
        dialog.relay = None
        dialog.title_edit.setText("Le jeu se fige au menu")
        dialog.send_btn.click()
        self.assertEqual(dialog.done_title.text(),
                         "Terminez dans votre navigateur")
        text = dialog.done_text.text()
        self.assertIn("<b>bedrock-on-linux-report-x.txt</b>", text)
        self.assertIn("Le lanceur n&#x27;a rien envoyé", text)
        self.assertNotIn("Nothing has been sent", text)
        self.assertEqual(dialog.done_open.text(), "Ouvrir le formulaire")
        self.assertEqual(dialog.done_folder.text(), "Afficher le fichier")

    def test_the_done_buttons_fit_in_every_language(self):
        from bol import i18n  # noqa: PLC0415
        cut = {}
        with headless_window() as window:
            for code, _name in i18n.LANGUAGES:
                i18n.set_language(code)
                dialog = gui_report.ReportDialog(
                    window, theme=window.theme, **self.fakes)
                dialog.relay = None
                dialog.show()
                self.assertTrue(pump(lambda d=dialog: d.report is not None))
                dialog.title_edit.setText("xyz")
                dialog.send_btn.click()
                QCoreApplication.processEvents()
                squeezed = sorted(
                    button.text() for button in
                    dialog.pages.widget(1).findChildren(QPushButton)
                    if button.isVisible()
                    and button.width() < button.sizeHint().width())
                self._dispose(dialog)
                if squeezed:
                    cut[code] = squeezed
        self.assertEqual(cut, {})


if __name__ == "__main__":
    unittest.main()
