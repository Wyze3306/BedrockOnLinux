"""The first-run network notice and the Network tab of Settings."""
# SPDX-License-Identifier: MIT

import unittest
from unittest import mock

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QScreen
from PySide6.QtWidgets import QAbstractScrollArea, QLabel, QPushButton

from bol import gui, netpolicy
from tests.guiharness import headless_window, qt_app

_REAL_CHECK = gui.MainWindow.check_for_update_async


def _texts(widget, kind):
    return [w.text() for w in widget.findChildren(kind)]


class _Base(unittest.TestCase):
    def setUp(self):
        self.app = qt_app()
        patch = mock.patch.dict("os.environ", {netpolicy.ENV: ""})
        patch.start()
        self.addCleanup(patch.stop)

    def window(self, **settings):
        context = headless_window(**settings)
        window = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        self.app.processEvents()
        return window


class FirstRunTests(_Base):
    def test_nothing_is_fetched_before_the_notice_is_answered(self):
        with mock.patch.object(gui.MainWindow, "_start_network") as start:
            window = self.window(network_updates=None)
            start.assert_not_called()
        bar = window._network_notice
        self.assertTrue(gui._alive(bar))
        said = " ".join(_texts(bar, QLabel))
        self.assertIn("Nothing has been contacted yet", said)
        self.assertIn("No telemetry", said)
        # the first entry is the title bar's own close button
        self.assertEqual([t for t in _texts(bar, QPushButton) if t],
                         ["What is contacted…", "Continue"])
        self.assertEqual(list(bar.cards), ["auto", "ask", "off"])

    def test_the_picked_card_is_drawn_lit(self):
        """The dialog's own rules were set after wrap_ore_dialog's, and Qt
        kept the first sheet: no card had a border, none was lit, and
        picking one changed nothing on screen."""
        window = self.window(network_updates=None)
        notice = window._network_notice
        theme = window.theme

        def border(key):
            image = notice.cards[key].grab().toImage()
            return image.pixelColor(0, 0).name()

        self.app.processEvents()
        self.assertEqual(border("auto"), QColor(theme.accent).name())
        self.assertEqual(border("off"), QColor(theme.border).name())
        notice.cards["off"].picked.emit()
        self.app.processEvents()
        self.assertEqual(border("off"), QColor(theme.accent).name())
        self.assertEqual(border("auto"), QColor(theme.border).name())

    def test_the_notice_speaks_the_players_language(self):
        """The first window a new player sees, and every word of it was
        English whatever their language: title, cards, privacy line and
        buttons."""
        from bol import i18n  # noqa: PLC0415
        window = self.window()
        i18n.set_language("fr")
        self.addCleanup(i18n.set_language, "en")
        notice = gui.NetworkChoiceDialog(window, window.theme)
        self.addCleanup(notice.deleteLater)
        said = _texts(notice, QLabel)
        self.assertEqual(notice.windowTitle(),
                         "BedrockOnLinux\u00a0: mises à jour")
        self.assertIn("Comment BedrockOnLinux doit-il aller en ligne\u00a0?",
                      said)
        intro, = [t for t in said if t.startswith("Rien n'a encore")]
        self.assertIn("Le lanceur peut consulter GitHub", intro)
        self.assertEqual(notice.cards["ask"].title.text(),
                         "Seulement quand je le demande")
        self.assertTrue(notice.cards["off"].help.text().startswith(
            "Ne jamais vérifier"))
        self.assertIn("Recommandé", said)
        self.assertTrue(any(t.startswith("Aucune télémétrie") for t in said))
        self.assertEqual([t for t in _texts(notice, QPushButton) if t],
                         ["Ce qui est contacté…", "Continuer"])
        notice.details_btn.click()
        self.assertEqual(notice.details_btn.text(), "Masquer la liste")

    def test_the_notice_is_a_dialog_over_the_window(self):
        window = self.window(network_updates=None)
        notice = window._network_notice
        self.assertIsInstance(notice, gui.QDialog)
        self.assertTrue(notice.isModal())
        self.assertIs(notice.parent(), window)

    def test_the_notice_stays_over_the_window_it_blocks(self):
        """The window manager places the launcher after the notice opened,
        on the screen the mouse is on. The notice stayed on the first one:
        the launcher took no click and lost the focus as soon as it had it,
        with nothing in sight to say why (#590)."""
        patch = mock.patch.object(QScreen, "availableGeometry",
                                  return_value=QRect(0, 0, 3840, 1080))
        patch.start()
        self.addCleanup(patch.stop)
        context = headless_window(network_updates=None)
        window = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        window.show()
        self.app.processEvents()
        notice = window._network_notice
        self.assertTrue(notice.isVisible())
        for place in ((2267, 210), (1920, 0), (3000, 700)):
            with self.subTest(place=place):
                window.move(*place)
                self.app.processEvents()
                over, frame = window.frameGeometry(), notice.frameGeometry()
                self.assertTrue(over.intersects(frame))
                self.assertLessEqual(frame.right(), 3839)
                self.assertLessEqual(frame.bottom(), 1079)
                if place == (2267, 210):
                    self.assertLessEqual(
                        (over.center() - frame.center()).manhattanLength(), 2)

    def test_continue_saves_the_picked_card(self):
        window = self.window(network_updates=None)
        notice = window._network_notice
        notice.cards["ask"].picked.emit()
        self.assertTrue(notice.cards["ask"].isChecked())
        self.assertFalse(notice.cards["auto"].isChecked())
        notice.continue_btn.click()
        self.app.processEvents()
        self.assertEqual(window.settings["network_updates"], "ask")
        self.assertIsNone(window._network_notice)
        self.assertTrue(window._network_started)

    def test_closing_without_a_choice_records_nothing(self):
        window = self.window(network_updates=None)
        with mock.patch.object(window, "_save_setting") as save:
            window._network_notice.reject()
            self.app.processEvents()
        save.assert_not_called()
        self.assertIsNone(window._network_notice)
        self.assertTrue(window._network_started)

    def test_the_list_of_hosts_opens_inside_the_dialog(self):
        window = self.window(network_updates=None)
        notice = window._network_notice
        self.assertFalse(notice.disclosure_box.isVisibleTo(notice))
        notice.details_btn.click()
        self.assertTrue(notice.disclosure_box.isVisibleTo(notice))
        self.assertIn("github.com", notice.disclosure.text())

    def _notice_on(self, window, screen, lang="en"):
        """The dialog shown on a screen of that size, with its list open."""
        from bol import i18n  # noqa: PLC0415
        i18n.set_language(lang)
        self.addCleanup(i18n.set_language, "en")
        patch = mock.patch.object(QScreen, "availableGeometry",
                                  return_value=QRect(0, 0, *screen))
        patch.start()
        self.addCleanup(patch.stop)
        notice = gui.NetworkChoiceDialog(window, window.theme)
        self.addCleanup(notice.deleteLater)
        notice.show()
        self.app.processEvents()
        closed = notice.height()
        notice.details_btn.click()
        self.app.processEvents()
        return notice, closed

    def test_the_dialog_fits_a_small_screen_with_its_list_open(self):
        """832 px tall in English with the list open, 912 in Greek or
        Indonesian: on a laptop of 768 or a Steam Deck of 800, Continue was
        below the bottom of the screen."""
        window = self.window()
        for lang, screen in (("en", (1366, 768)), ("el", (1280, 800)),
                             ("id", (1366, 768))):
            with self.subTest(lang=lang, screen=screen):
                notice, _closed = self._notice_on(window, screen, lang)
                frame = notice.frameGeometry()
                self.assertGreaterEqual(frame.top(), 0)
                self.assertLess(frame.bottom(), screen[1])
                foot = notice.continue_btn.mapTo(
                    notice, notice.continue_btn.rect().bottomLeft())
                self.assertLess(foot.y(), notice.height())
                # What does not fit scrolls, the list in sight.
                self.assertTrue(notice.body_scroll.verticalScrollBar()
                                .maximum() > 0)
                self.assertTrue(notice.disclosure_box.isVisibleTo(notice))
                notice.reject()

    def test_the_list_scrolls_with_the_rest_in_one_area(self):
        """With the list open, two areas scrolled one inside the other:
        the dialog's body, and the list's own box, 200 px tall, which hid
        all but a few lines of it, even on a screen of 1080."""
        window = self.window()
        for screen in ((1920, 1080), (1366, 768)):
            with self.subTest(screen=screen):
                notice, closed = self._notice_on(window, screen)
                self.assertGreater(notice.height(), closed)
                self.assertLessEqual(notice.frameGeometry().height(),
                                     screen[1])
                areas = [area for area
                         in notice.findChildren(QAbstractScrollArea)
                         if area.isVisibleTo(notice)]
                self.assertEqual(areas, [notice.body_scroll])
                # The list starts in sight, and its last line can be
                # scrolled to.
                viewport = notice.body_scroll.viewport()
                start = notice.disclosure.mapTo(viewport, QPoint(0, 0))
                self.assertLess(start.y(), viewport.height())
                self.assertGreaterEqual(start.y(), 0)
                bar = notice.body_scroll.verticalScrollBar()
                bar.setValue(bar.maximum())
                self.app.processEvents()
                end = notice.disclosure.mapTo(
                    viewport, notice.disclosure.rect().bottomLeft())
                self.assertLess(end.y(), viewport.height())
                # Closed again, the dialog is as it was: on a tall screen
                # all of it shows without scrolling.
                notice.details_btn.click()
                self.app.processEvents()
                self.assertEqual(notice.height(), closed)
                if screen[1] >= 1080:
                    self.assertEqual(bar.maximum(), 0)
                notice.reject()

    def test_no_scroll_bar_is_kept_once_it_all_fits(self):
        """A scroll bar shown once took its width from the text, which in
        DejaVu Sans, the default font of many systems, then wrapped onto one
        more line and kept the bar for good, with 15 px to scroll."""
        window = self.window()
        notice, _closed = self._notice_on(window, (1920, 1080))
        scroll = notice.body_scroll
        # The list scrolls with the rest of the dialog, which then takes the
        # bar; closed again, it all fits, and the bar goes.
        notice.details_btn.click()
        self.app.processEvents()
        self.assertEqual(scroll.verticalScrollBarPolicy(),
                         Qt.ScrollBarAlwaysOff)
        self.assertFalse(scroll.verticalScrollBar().isVisible())
        self.assertEqual(scroll.widget().width(), scroll.width())
        notice.reject()
        # Where it does not fit, the bar is there to scroll with.
        small, _closed = self._notice_on(window, (1366, 768))
        self.assertEqual(small.body_scroll.verticalScrollBarPolicy(),
                         Qt.ScrollBarAsNeeded)
        small.reject()

    def test_an_answer_is_saved_and_only_then_does_the_window_go_online(self):
        window = self.window(network_updates=None)
        self.assertFalse(window._network_started)
        with mock.patch.object(window, "_save_setting",
                               wraps=window._save_setting) as save:
            window._choose_network_mode("auto")
        save.assert_called_once_with("network_updates", "auto")
        self.assertTrue(window._network_started)
        self.assertIsNone(window._network_notice)

    def test_refusing_still_loads_what_the_player_asked_to_see(self):
        """Off stops update checks, not the version list of the picker."""
        window = self.window(network_updates=None)
        window._choose_network_mode("off")
        self.assertTrue(window._network_started)
        self.assertEqual(window.settings["network_updates"], "off")

    def test_a_decided_player_never_sees_the_notice_again(self):
        for mode in netpolicy.MODES:
            window = self.window(network_updates=mode)
            self.assertFalse(gui._alive(
                getattr(window, "_network_notice", None)))
            self.assertTrue(window._network_started)

    def test_a_bootstrap_download_is_owned_up_to(self):
        with mock.patch.dict("os.environ", {"BOL_BOOTSTRAP_FETCHED": "1"}):
            window = self.window(network_updates=None)
        said = " ".join(_texts(window._network_notice, QLabel))
        self.assertIn("files.pythonhosted.org", said)
        self.assertNotIn("Nothing has been contacted", said)


class UpdateCheckTests(_Base):
    def _check(self, mode, manual=False):
        window = self.window(network_updates=mode)
        with mock.patch.object(gui.feed, "refresh",
                               return_value=("current", "")) as refresh, \
                mock.patch.object(gui.feed, "refresh_if_due",
                                  return_value=("skipped", "")) as due, \
                mock.patch.object(gui, "check_for_update",
                                  return_value=None) as check:
            _REAL_CHECK(window, manual=manual)
            worker = window._workers.get("update-check")
            if worker is not None:
                worker.wait(5000)
            self.app.processEvents()
        return window, refresh, due, check

    def test_off_checks_nothing(self):
        window, refresh, due, check = self._check("off")
        for call in (refresh, due, check):
            call.assert_not_called()
        self.assertIsNone(window._workers.get("update-check"))

    def test_ask_offers_a_button_instead_of_checking(self):
        window, refresh, due, check = self._check("ask")
        for call in (refresh, due, check):
            call.assert_not_called()
        self.assertEqual(_texts(window._ask_bar, QPushButton),
                         ["Not now", "Check now"])

    def test_auto_checks_in_the_background(self):
        _window, refresh, due, check = self._check("auto")
        due.assert_called_once()
        check.assert_called_once()
        refresh.assert_not_called()

    def test_check_now_works_whatever_the_setting(self):
        for mode in ("off", "ask"):
            window, refresh, _due, check = self._check(mode, manual=True)
            refresh.assert_called_once()
            check.assert_called_once()
            self.assertRegex(
                window.status_label.text(),
                gui.tr("{app} v{version} is up to date.")
                .replace("{app}", ".*").replace("{version}", ".*"))


class NetworkTabTests(_Base):
    def test_the_tab_lists_every_host_and_the_choice(self):
        window = self.window(network_updates="ask")
        _ = window.settings_page   # the tab builds lazily
        tab = window.settings_tabs.widget(window._network_tab)
        listing = " ".join(_texts(tab, QLabel))
        for endpoint in netpolicy.ENDPOINTS:
            for host in endpoint.hosts:
                self.assertIn(host, listing)
        self.assertEqual(window.network_mode_combo.currentData(), "ask")
        self.assertEqual(window.update_channel_combo.currentData(), "stable")

    def test_an_undecided_player_sees_no_choice_preselected(self):
        window = self.window(network_updates=None)
        _ = window.settings_page
        self.assertEqual(window.network_mode_combo.currentIndex(), -1)
        window._choose_network_mode("ask")
        self.assertEqual(window.network_mode_combo.currentData(), "ask")

    def test_a_choice_not_made_yet_says_so(self):
        """The box stood empty: "Not chosen yet" was set as its placeholder,
        which the box's own painting never drew. A value the launcher does
        not know counts as no choice, like none at all."""
        for value in (None, "maybe"):
            with self.subTest(value=value):
                window = self.window(network_updates=value)
                self.assertFalse(netpolicy.decided(window.settings))
                _ = window.settings_page
                combo = window.network_mode_combo
                self.assertEqual(combo.currentIndex(), -1)
                self.assertEqual(combo.placeholderText(),
                                 gui.tr("Not chosen yet"))
                # Something is written where the box shows its text: more
                # than the one colour of its face.
                image = combo.grab().toImage()
                colours = {image.pixel(x, y)
                           for x in range(12, combo.width() - 26)
                           for y in range(4, combo.height() - 7)}
                self.assertGreater(len(colours), 1)

    def test_incident_notices_show_once_and_can_be_dismissed(self):
        window = self.window(network_updates="auto")
        notice = {"id": "down", "level": "critical",
                  "title": "Xbox sign-in is down"}
        with mock.patch.object(gui.feed, "notices", return_value=[notice]):
            window._show_notices()
            window._show_notices()
        bars = [label for label in window.findChildren(QLabel)
                if label.text() == "Xbox sign-in is down"]
        self.assertEqual(len(bars), 1)
        with mock.patch.object(gui, "save_settings") as save:
            window._dismiss_notice(bars[0].parentWidget(), "down")
        self.assertEqual(save.call_args.args[0]["dismissed_notices"],
                         ["down"])


if __name__ == "__main__":
    unittest.main()
