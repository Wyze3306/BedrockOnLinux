"""bol.navigation — drive the launcher window with a game controller (Qt).

`bol.gamepad` turns a controller into logical actions; this module turns those
actions into a moving focus ring over the PySide6 window, so the whole
launcher — PLAY, the version picker, sign-in, every Settings switch — can be
operated without a mouse. That is the difference between the launcher being a
five-second stop and being a dead end on a Steam Deck or any Game Mode session,
where the launcher deliberately still opens before the game.

The geometry — `choose_neighbour`, `reading_order`, `within` — knows nothing
about a toolkit; everything that touches a widget leans on what Qt already
does:

* `QScrollArea.ensureWidgetVisible` scrolls the target into view;
* `QApplication.activePopupWidget()` and `activeModalWidget()` say what is on
  top, so a dropdown or a dialog confines the ring with nothing to register;
* a `QListWidget`, a `QLineEdit` and a `QTabBar` already navigate themselves
  from arrow keys, so the ring hands those the key rather than reimplementing
  them.

The ring itself is an overlay widget that paints an outline over the target and
nothing else: nothing about the target is touched, which is why a switch, a
painted gear and a bare clickable frame all light up the same way.

What counts as a control is discovered, not declared: the widget tree of
whatever is on top is walked on each press. Qt answers most of it (a
`QAbstractButton` is a button), and the launcher's hand-made controls — the
version pill, the profile and account chips — are frames with a pointing-hand
cursor, which is exactly what they look like to a user and so is what they are
treated as here.

Two deliberate restraints, carried over because they were right:

* the ring stays hidden until a controller is actually used, and disappears
  again on the first mouse movement, so a mouse user never sees it;
* actions are dropped while the window is hidden or Minecraft is running,
  because the controller keeps reporting to whoever is listening and the
  launcher is still alive behind the game.

That second test deliberately does not ask whether the launcher holds the
input focus, which is the obvious way to write it. A window manager that
refuses focus to a window it did not see the user open — focus-stealing
prevention, focus-follows-mouse with the pointer elsewhere, a kiosk session —
would then leave the controller doing nothing at all, and the user has no
mouse with which to fix it.
"""
# SPDX-License-Identifier: MIT

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QKeyEvent, QMouseEvent, QPainter
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractScrollArea,
    QAbstractSlider,
    QApplication,
    QComboBox,
    QLineEdit,
    QListView,
    QPlainTextEdit,
    QScrollArea,
    QScrollBar,
    QTabBar,
    QTextEdit,
    QWidget,
)

from .gamepad import GamepadReader

# Widgets narrower or shorter than this are placeholders mid-layout.
_MIN_SIZE = 4

# How far past the edge of a view a control may sit and still be a ring item.
# A scroll area leaves the widgets below the fold in place and simply does not
# paint them, so without a bound the ring would jump to a Settings row nobody
# can see; with a margin roughly one row deep, the control just past the fold
# stays reachable, which is what makes walking down a long list scroll it.
_VIEWPORT_MARGIN = 48

# How far a candidate must lie in the pressed direction to count as a move.
_MIN_STEP = 6

# Cost multiplier for sideways drift, when the two boxes overlap on the other
# axis and when they do not. Overlapping neighbours win comfortably without a
# far-away one beating a close, slightly offset control.
_ALIGNED_DRIFT = 0.25
_UNALIGNED_DRIFT = 3.0

# Pixels the scroll stick moves a view per digital repeat, peak analog stick
# scroll velocity (px/s at full tilt), and how far a d-pad press scrolls when
# walking past the fold.
_SCROLL_STEP = 28
_ANALOG_MAX_SPEED = 1850.0
_SCROLL_PRESS = 78

_HORIZONTAL = ("left", "right")

# Widgets that navigate themselves once they have the key: the ring hands
# these the arrow press instead of moving off them.
_SELF_NAVIGATING = (QListView, QTabBar)

_ARROW_KEYS = {
    "up": Qt.Key_Up,
    "down": Qt.Key_Down,
    "left": Qt.Key_Left,
    "right": Qt.Key_Right,
}


# ----------------------------------------------------------------- geometry
def _centre(rect):
    x, y, width, height = rect
    return x + width / 2.0, y + height / 2.0


def _overlaps(start_a, size_a, start_b, size_b):
    return (start_a < start_b + size_b) and (start_b < start_a + size_a)


def within(rect, view, margin=0):
    """Whether a widget box shows up inside a view box, give or take a margin."""
    return (_overlaps(rect[0], rect[2], view[0] - margin, view[2] + 2 * margin)
            and _overlaps(rect[1], rect[3],
                          view[1] - margin, view[3] + 2 * margin))


def choose_neighbour(rects, current, direction, wrap=True):
    """Index of the item a d-pad press moves to, or None when there is none.

    `rects` are (x, y, width, height) boxes in a common coordinate space and
    `current` indexes the focused one. With `wrap`, a press with nothing ahead
    of it comes back around from the far side, so every control stays reachable
    with the d-pad alone; the caller turns wrapping off first to find out
    whether it should scroll rather than jump.
    """
    if not rects:
        return None
    if current is None or not 0 <= current < len(rects):
        return 0
    horizontal = direction in _HORIZONTAL
    forward = direction in ("right", "down")
    current_rect = rects[current]
    current_x, current_y = _centre(current_rect)

    def measure(rect):
        other_x, other_y = _centre(rect)
        if horizontal:
            step = other_x - current_x
            drift = abs(other_y - current_y)
            aligned = _overlaps(current_rect[1], current_rect[3],
                                rect[1], rect[3])
        else:
            step = other_y - current_y
            drift = abs(other_x - current_x)
            aligned = _overlaps(current_rect[0], current_rect[2],
                                rect[0], rect[2])
        if not forward:
            step = -step
        return step, drift, aligned

    def weigh(step, drift, aligned):
        return step + drift * (_ALIGNED_DRIFT if aligned else _UNALIGNED_DRIFT)

    best = best_cost = None
    behind = []
    for index, rect in enumerate(rects):
        if index == current:
            continue
        step, drift, aligned = measure(rect)
        if step < _MIN_STEP:
            behind.append((index, rect, drift, aligned))
            continue
        cost = weigh(step, drift, aligned)
        if best_cost is None or cost < best_cost:
            best, best_cost = index, cost
    if best is not None or not wrap:
        return best

    # Nothing ahead: wrap to the item furthest back, nearest in line with the
    # current one.
    axis = 0 if horizontal else 1
    size_axis = axis + 2
    edge = None
    for _index, rect, _drift, _aligned in behind:
        far_side = rect[axis] + (0 if forward else rect[size_axis])
        edge = far_side if edge is None else (
            min(edge, far_side) if forward else max(edge, far_side))
    if edge is None:
        return None
    for index, rect, drift, aligned in behind:
        far_side = rect[axis] + (0 if forward else rect[size_axis])
        cost = weigh(abs(far_side - edge), drift, aligned)
        if best_cost is None or cost < best_cost:
            best, best_cost = index, cost
    return best


def reading_order(items, rects):
    """`items` sorted the way the eye reads them: down, then across."""
    return [item for _rect, item in
            sorted(zip(rects, items), key=lambda pair: (pair[0][1], pair[0][0]))]


# --------------------------------------------------------------------- ring
class FocusRing(QWidget):
    """Crisp 0px 1px-thin Ore-UI outline painted outside the focused control.

    A child of the window rather than of the control, and transparent to the
    mouse, so lighting a control up changes nothing about it and never covers
    any text or icon inside the target.
    """

    OUTSET = 2          # sits outside the control so content is never occluded
    WIDTH = 1
    RADIUS = 0

    def __init__(self, parent: QWidget, colour="#43a047"):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.NoFocus)
        self._colour = QColor(colour)
        self.hide()

    def set_colour(self, colour):
        self._colour = QColor(colour)
        self.update()

    def surround(self, target: QWidget, clip: QRect = None):
        """Put the outline around `target`, clipped to `clip` (both global)."""
        top_level = self.parentWidget()
        if target is None or top_level is None or target.window() is not top_level:
            self.hide()
            return
        rect = QRect(target.mapTo(top_level, QPoint(0, 0)), target.size())
        rect = rect.adjusted(-self.OUTSET, -self.OUTSET,
                             self.OUTSET, self.OUTSET)
        if clip is not None:
            clip_local = QRect(
                top_level.mapFromGlobal(clip.topLeft()), clip.size())
            rect = rect.intersected(
                clip_local.adjusted(-self.OUTSET, -self.OUTSET,
                                    self.OUTSET, self.OUTSET))
        # A control flush against the window edge would otherwise lose the
        # sides sticking out past it: pull those edges back inside instead.
        rect = rect.intersected(top_level.rect())
        if rect.isEmpty():
            self.hide()
            return
        self.setGeometry(rect)
        self.raise_()
        self.show()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, False)
        # Draw all 4 edges in exact physical device pixels so fractional HiDPI
        # scales (1.25x / 1.5x) never clip or thin the top/left edges.
        dpr = self.devicePixelRatioF() or 1.0
        painter.scale(1.0 / dpr, 1.0 / dpr)
        pw = int(round(self.width() * dpr))
        ph = int(round(self.height() * dpr))
        if pw <= 0 or ph <= 0:
            return
        t = max(1, int(round(1.5 * dpr)))
        col = self._colour.lighter(115)
        painter.fillRect(0, 0, pw, t, col)
        painter.fillRect(0, ph - t, pw, t, col)
        painter.fillRect(0, t, t, max(0, ph - 2 * t), col)
        painter.fillRect(pw - t, t, t, max(0, ph - 2 * t), col)


# ------------------------------------------------------------- the keyboard
def _visible_area(widget: QWidget) -> QRect:
    """Where `widget` can show, in global coordinates: its scroll view, or
    its window."""
    node = widget
    while node is not None and not node.isWindow():
        parent = node.parentWidget()
        if isinstance(parent, QScrollArea):
            viewport = parent.viewport()
            return QRect(viewport.mapToGlobal(QPoint(0, 0)), viewport.size())
        node = parent
    top = widget.window()
    return QRect(top.mapToGlobal(QPoint(0, 0)), top.size())


# The window's keyboard outline, once it has one; dialogs tell it of a Tab.
_KEYBOARD_RINGS: list = []
_SYNTHETIC_TAB_FOCUS = False


def is_synthetic_tab_focus() -> bool:
    """True while Qt is advancing focus internally (e.g. a focused widget was
    disabled, hidden, or deleted) with no keyboard Tab navigation active."""
    return _SYNTHETIC_TAB_FOCUS


def keyboard_tabbed():
    """Tab or Shift+Tab just moved the focus, in whatever window."""
    for keeper in list(_KEYBOARD_RINGS):
        try:
            keeper.tabbed()
        except RuntimeError:        # its window is gone
            _KEYBOARD_RINGS.remove(keeper)


# A grid of cards is one Tab stop, and the arrow keys go from card to card,
# as in a list: Tab through a page of 171 mods was 171 presses.
_CARD_ARROWS = {Qt.Key_Left: "left", Qt.Key_Right: "right",
                Qt.Key_Up: "up", Qt.Key_Down: "down"}


def _live_cards(cards):
    live = []
    for card in cards:
        try:
            card.focusPolicy()
        except RuntimeError:        # deleted with an older page of results
            continue
        live.append(card)
    return live


def card_focus_policy(cards) -> Qt.FocusPolicy:
    """The focus policy of a card about to join `cards`: the grid's Tab
    stop if it has none yet, else none of its own."""
    held = any(card.focusPolicy() & Qt.TabFocus
               for card in _live_cards(cards))
    return Qt.NoFocus if held else Qt.TabFocus


def card_tab_stop(cards, current):
    """Make `current` the grid's one Tab stop."""
    for card in _live_cards(cards):
        card.setFocusPolicy(Qt.TabFocus if card is current else Qt.NoFocus)


def card_arrow(card, cards, key) -> bool:
    """Move the focus from `card` to the card an arrow key points at; True
    when the key was an arrow, whether or not there was a card that way."""
    direction = _CARD_ARROWS.get(key)
    if direction is None:
        return False
    shown = [other for other in _live_cards(cards) if other.isVisible()]
    if not any(other is card for other in shown):
        return False
    top = card.window()
    rects = []
    for other in shown:
        corner = other.mapTo(top, QPoint(0, 0))
        rects.append((corner.x(), corner.y(), other.width(), other.height()))
    current = next(i for i, other in enumerate(shown) if other is card)
    index = choose_neighbour(rects, current, direction, wrap=False)
    if index is None:
        return True
    target = shown[index]
    card_tab_stop(cards, target)
    target.setFocus(Qt.OtherFocusReason)
    area = target.parentWidget()
    while area is not None and not isinstance(area, QScrollArea):
        area = area.parentWidget()
    if area is not None:
        area.ensureWidgetVisible(target, 0, 12)
    return True


class TabShowsFocus:
    """For a window of the launcher's own: its Tab brings up the outline.

    Put before the Qt class: ``class MyDialog(TabShowsFocus, QDialog)``.
    Tab goes through ``focusNextPrevChild`` of the focused control's window,
    which is the one place a keyboard move can be told from any other —
    except Qt also invokes ``focusNextPrevChild`` when a focused widget is
    hidden or disabled (e.g. clicking Cancel on a banner that then hides),
    so ``KeyboardFocusRing`` only activates when a real Tab/Backtab key press
    is in progress.
    """

    def focusNextPrevChild(self, next_child):  # noqa: N802 - Qt override
        global _SYNTHETIC_TAB_FOCUS
        keyboard_active = (
            not _KEYBOARD_RINGS
            or any(
                getattr(k, "_tab_pressed", False) or getattr(k, "shown", False)
                for k in list(_KEYBOARD_RINGS)
            )
        )
        prev = _SYNTHETIC_TAB_FOCUS
        if not keyboard_active:
            _SYNTHETIC_TAB_FOCUS = True
        try:
            moved = super().focusNextPrevChild(next_child)
        finally:
            _SYNTHETIC_TAB_FOCUS = prev
        keyboard_tabbed()
        return moved


class KeyboardFocusRing(QObject):
    """The controller's outline, for the keyboard.

    Most of the window's controls draw nothing of their own when they take
    the focus -- the rail's tiles, the header's and the pages' tabs, the
    switches, the dropdowns, the lists -- so Tab went through them with
    nothing on screen to say where it was. Tab and Shift+Tab now put the
    controller's outline around where the focus went; it follows the focus
    from there (arrow keys along a row of tabs, a dialog opening and
    closing) and goes as soon as the mouse moves, as the controller's does.
    A control that draws its own outline for the keyboard is left to it.
    """

    MOUSE_POLL_MS = 250
    MOUSE_JITTER = 24

    def __init__(self, window: QWidget, accent="#43a047", controller=None):
        super().__init__(window)
        self._window = window
        self._accent = accent
        # A callable returning the ControllerNav, or None: the two outlines
        # never show at once.
        self._controller = controller
        self._rings = {}
        self._target = None
        self._on = False
        self._tab_pressed = False
        self._mouse_at = None
        self._timer = QTimer(self)
        self._timer.setInterval(self.MOUSE_POLL_MS)
        self._timer.timeout.connect(self._tick)
        app = QApplication.instance()
        app.focusChanged.connect(self._focus_changed)
        app.installEventFilter(self)
        _KEYBOARD_RINGS[:] = [self]

    def eventFilter(self, obj, event):  # noqa: N802 - Qt override
        et = event.type()
        if (et == QEvent.KeyPress
                and event.key() in (Qt.Key_Tab, Qt.Key_Backtab)
                and not (event.modifiers() & (
                    Qt.AltModifier | Qt.ControlModifier | Qt.MetaModifier))):
            self._tab_pressed = True
            QTimer.singleShot(0, self._clear_tab_pressed)
        elif et == QEvent.MouseButtonPress:
            self._tab_pressed = False
            if self._on:
                self.hide()
        return False

    def _clear_tab_pressed(self):
        self._tab_pressed = False

    @property
    def shown(self) -> bool:
        return self._on

    def set_accent(self, accent):
        self._accent = accent
        for ring in list(self._rings.values()):
            try:
                ring.set_colour(accent)
            except RuntimeError:
                pass

    def tabbed(self):
        if not self._tab_pressed:
            return
        self._tab_pressed = False
        self._on = True
        self._mouse_at = QCursor.pos()
        self._timer.start()
        self._follow(QApplication.focusWidget())

    def hide(self):
        self._on = False
        self._timer.stop()
        self._target = None
        self._hide_rings()

    def _focus_changed(self, _old, new):
        if self._on:
            self._follow(new)

    def _follow(self, widget):
        self._target = widget
        try:
            hidden = widget is None or not widget.isVisible()
        except RuntimeError:
            hidden = True
        if (hidden or isinstance(widget, QScrollArea)
                or getattr(widget, "_keyboard_focus", None) is not None):
            self._hide_rings()
            return
        nav = self._controller() if self._controller is not None else None
        if nav is not None and getattr(nav, "_shown", False):
            nav.hide_ring()
        ring = self._ring_for(widget.window())
        self._hide_rings(keep=ring)
        ring.surround(widget, _visible_area(widget))

    def _ring_for(self, top: QWidget) -> FocusRing:
        ring = self._rings.get(top)
        if ring is None:
            ring = FocusRing(top, self._accent)
            self._rings[top] = ring
            # A dialog's ring goes with it.
            ring.destroyed.connect(
                lambda _=None, top=top: self._rings.pop(top, None))
        return ring

    def _hide_rings(self, keep: FocusRing = None):
        for ring in list(self._rings.values()):
            if ring is keep:
                continue
            try:
                ring.hide()
            except RuntimeError:
                pass

    def _tick(self):
        position = QCursor.pos()
        if self._mouse_at is None:
            self._mouse_at = position
        moved = (abs(position.x() - self._mouse_at.x())
                 + abs(position.y() - self._mouse_at.y()))
        if moved >= self.MOUSE_JITTER:
            self.hide()
            return
        # Keep up with what moved under it: a page scrolled, a row grew.
        self._follow(self._target)


# ------------------------------------------------------------------ the nav
class ControllerNav(QObject):
    """Focus ring over the launcher window, driven by a controller.

    The window owns the widgets; this owns which one is lit and what a button
    press does to it. Callbacks keep the decisions that are not generic:
    `on_back` for the in-window pages (Settings, What's New) that Escape would
    leave, `on_start` for the Start button, `on_devices` to show or hide the
    on-screen button legend, and `accepts_input` for "not while the game is
    running".
    """

    #: Emitted from the reader thread; queued onto the GUI thread by Qt.
    action = Signal(str)
    analog_scroll = Signal(float)
    devices_changed = Signal(tuple)

    MOUSE_POLL_MS = 250
    #: Total pointer travel, in pixels, that counts as a mouse being used.
    MOUSE_JITTER = 24

    def __init__(self, window: QWidget, accent="#43a047", on_back=None,
                 on_start=None, on_devices=None, on_tab_step=None,
                 primary_item=None, accepts_input=None, reader_factory=None,
                 rail=None, active_rail_item=None, parent=None):
        super().__init__(parent or window)
        self._window = window
        self._on_back = on_back
        self._on_start = on_start
        self._on_devices = on_devices
        self._on_tab_step = on_tab_step
        self._primary_item = primary_item
        self._accepts_input = accepts_input
        self._reader_factory = reader_factory or GamepadReader
        self._rail = rail
        self._active_rail_item = active_rail_item
        self._reader = None
        self._current: QWidget = None
        self._watched_current: QWidget = None
        self._last_content_item: QWidget = None
        self._focus_gen = 0
        self._pre_popup_item: QWidget = None
        self._analog_area: QAbstractScrollArea = None
        self._watched_bars: set[int] = set()
        self._shown = False
        self._auto_activating = False
        self._accent = accent
        # One ring per top-level window: a child widget can only paint over
        # its own window, so a popup or a dialog — each its own window to
        # Qt — needs a ring of its own or nothing inside it can light up.
        self._ring = FocusRing(window, accent)
        self._rings = {window: self._ring}
        # Only runs while the ring is up: it exists to notice a mouse being
        # picked up, which cannot happen while there is nothing to take away.
        self._mouse_timer = QTimer(self)
        self._mouse_timer.setInterval(self.MOUSE_POLL_MS)
        self._mouse_timer.timeout.connect(self._check_mouse)
        self._mouse_at = None
        self.action.connect(self.dispatch)
        self.analog_scroll.connect(self._set_analog_scroll)
        self.devices_changed.connect(self._devices)
        # Resizing or moving the window leaves the outline behind, and hiding
        # it (Game Mode stepping aside) should take the outline with it. The
        # filter is on the window itself, which sees few events, rather than
        # on the application, which sees every event Qt delivers.
        window.installEventFilter(self)

    def eventFilter(self, watched, event):
        kind = event.type()
        if watched is self._window:
            if kind == QEvent.Hide:
                self._set_analog_scroll(0.0)
                if self._shown:
                    self.hide_ring()
            elif self._shown and kind in (
                QEvent.Resize, QEvent.Move, QEvent.LayoutRequest
            ):
                self.refresh_ring()
        elif watched in self._rings:
            # Another top-level holding a ring (a popup, a dialog). Hiding it
            # has to take its ring with it, or the outline resurfaces stale
            # where it was the next time that window opens.
            if kind == QEvent.Hide:
                self._rings[watched].hide()
            elif self._shown and kind in (
                QEvent.Resize, QEvent.Move, QEvent.LayoutRequest
            ):
                self.refresh_ring()
        elif watched is self._current and self._shown:
            if kind in (QEvent.Move, QEvent.Resize, QEvent.Show, QEvent.Hide):
                self.refresh_ring()
        return False

    # -- lifecycle --------------------------------------------------------
    def start(self) -> bool:
        """Start watching for a controller. False when none can be read."""
        if self._reader is not None:
            return True
        on_devs = lambda names: self.devices_changed.emit(tuple(names))
        try:
            reader = self._reader_factory(
                self.action.emit, on_devs,
                on_analog_scroll=self.analog_scroll.emit,
            )
        except TypeError:
            reader = self._reader_factory(self.action.emit, on_devs)
        if not reader.start():
            return False
        self._reader = reader
        return True

    def stop(self):
        self._set_analog_scroll(0.0)
        self.hide_ring()
        reader, self._reader = self._reader, None
        if reader is not None:
            reader.stop()

    def set_accent(self, accent):
        self._accent = accent
        for ring in self._rings.values():
            ring.set_colour(accent)

    @property
    def device_names(self):
        return self._reader.device_names if self._reader is not None else ()

    def _devices(self, names):
        if self._on_devices is not None:
            self._on_devices(tuple(names))

    # -- what is on top ---------------------------------------------------
    def _scope(self) -> QWidget:
        """The widget subtree the ring may move in right now.

        Qt already tracks this: a dropdown is a popup, a dialog is the active
        modal window. Neither has to be registered from the outside, which is
        the whole reason the old Tk version needed the launcher's help.
        """
        app = QApplication.instance()
        if app is not None:
            for candidate in (app.activePopupWidget(), app.activeModalWidget()):
                if candidate is not None and candidate.isVisible():
                    return candidate
        return self._window

    # -- discovery --------------------------------------------------------
    def _is_item(self, widget: QWidget) -> bool:
        if isinstance(widget, (QScrollBar, QAbstractSlider)):
            return False        # chrome: the ring reaches what it scrolls to
        if getattr(widget, "_nav_skip", False):
            return False
        if getattr(widget, "_nav_own_stop", False):
            return True
        if isinstance(widget, (QAbstractButton, QLineEdit, QComboBox,
                               QListView, QTabBar)):
            return True
        if isinstance(getattr(widget, "switch", None), QAbstractButton):
            return True         # a labelled switch row: one control, not two
        # The launcher's hand-made controls — the version pill, the profile
        # and account chips — are frames with a click handler. What marks them
        # out to a user is the pointing-hand cursor, so that is what marks
        # them out here.
        return widget.cursor().shape() == Qt.PointingHandCursor

    def _visible_enough(self, widget: QWidget) -> bool:
        if not widget.isVisible() or not widget.isEnabled():
            return False
        size = widget.size()
        return size.width() > _MIN_SIZE and size.height() > _MIN_SIZE

    def _scroll_area(self, widget: QWidget) -> QScrollArea:
        node = widget
        while node is not None and node is not self._window:
            parent = node.parentWidget()
            if isinstance(parent, QScrollArea):
                return parent
            if (parent is not None and isinstance(parent.parentWidget(),
                                                  QScrollArea)
                    and parent is parent.parentWidget().viewport()):
                return parent.parentWidget()
            node = parent
        return None

    def _clip_rect(self, widget: QWidget) -> QRect:
        """The area a control has to show up in: its scroll view, or the
        window."""
        area = self._scroll_area(widget)
        if area is not None:
            viewport = area.viewport()
            return QRect(viewport.mapToGlobal(QPoint(0, 0)), viewport.size())
        top = widget.window()
        return QRect(top.mapToGlobal(QPoint(0, 0)), top.size())

    @staticmethod
    def _box(widget: QWidget):
        top_left = widget.mapToGlobal(QPoint(0, 0))
        return (top_left.x(), top_left.y(), widget.width(), widget.height())

    def _items(self, scope: QWidget = None):
        """Every control the ring can land on right now, with its box."""
        if scope is None:
            scope = self._scope()
        found = []
        for widget in scope.findChildren(QWidget):
            if not self._visible_enough(widget) or not self._is_item(widget):
                continue
            found.append(widget)
        # A switch row holds a switch, a combo box holds a line edit: keep the
        # outer control so one thing on screen is one stop on the ring. The
        # "?" beside a switch says something the switch does not, and stays.
        outer = []
        for widget in found:
            parent = widget.parentWidget()
            nested = False
            while (parent is not None and parent is not scope
                   and not getattr(widget, "_nav_own_stop", False)):
                if parent in found:
                    nested = True
                    break
                parent = parent.parentWidget()
            if not nested:
                outer.append(widget)
        items, rects = [], []
        for widget in outer:
            rect = self._box(widget)
            clip = self._clip_rect(widget)
            if not within(rect, (clip.x(), clip.y(), clip.width(),
                                 clip.height()), _VIEWPORT_MARGIN):
                continue
            items.append(widget)
            rects.append(rect)
        return items, rects

    # -- the ring ---------------------------------------------------------
    def _ring_for(self, top: QWidget) -> FocusRing:
        """The outline drawn over `top`, creating it on first need.

        The launcher window, an open popup and a modal dialog are separate
        windows to Qt, and a ring can only paint inside the window it is a
        child of — so each gets its own, otherwise a control lighting up
        inside a popup stayed invisible there.
        """
        if top is None or top is self._window:
            return self._ring
        ring = self._rings.get(top)
        if ring is None:
            ring = FocusRing(top, self._accent)
            self._rings[top] = ring
            top.installEventFilter(self)
            top.destroyed.connect(
                lambda *_, dead=top: self._rings.pop(dead, None))
        return ring

    def _hide_rings(self, keep: FocusRing = None):
        """Hide every ring but `keep`; a popup's ring dies with its window."""
        for ring in list(self._rings.values()):
            if ring is keep:
                continue
            try:
                ring.hide()
            except RuntimeError:
                pass

    def _ring_visible(self) -> bool:
        """Whether the ring over the current target's window is on screen."""
        if not self._alive(self._current):
            return False
        ring = self._rings.get(self._current.window())
        return ring is not None and ring.isVisible()

    def _set_widget_nav_focus(self, widget: QWidget, focused: bool):
        if widget is None:
            return
        try:
            fn = getattr(widget, "set_nav_focused", None)
            if callable(fn):
                fn(focused)
        except RuntimeError:
            pass

    def _watch_current(self, widget: QWidget):
        prev = self._watched_current
        if prev is widget:
            return
        if prev is not None and prev is not self._window:
            try:
                prev.removeEventFilter(self)
            except RuntimeError:
                pass
        self._watched_current = None
        if widget is not None and widget is not self._window:
            try:
                widget.installEventFilter(self)
                self._watched_current = widget
            except RuntimeError:
                pass

    def show_ring(self, widget: QWidget, *, from_move: bool = False):
        if widget is None:
            return
        for keeper in list(_KEYBOARD_RINGS):
            try:
                keeper.hide()       # one outline at a time
            except RuntimeError:
                _KEYBOARD_RINGS.remove(keeper)
        if self._current is not None and self._current is not widget:
            self._set_widget_nav_focus(self._current, False)
        self._current = widget
        self._shown = True
        self._watch_current(widget)
        self._set_widget_nav_focus(widget, True)
        self._reveal(widget)
        if getattr(widget, "_nav_no_ring", False):
            self._hide_rings()
        else:
            ring = self._ring_for(widget.window())
            self._hide_rings(keep=ring)
            ring.surround(widget, self._clip_rect(widget))
        self._mouse_at = QCursor.pos()
        self._mouse_timer.start()

        # WYSIWYG ("所见即所得") auto-activation when stepping onto navigation
        # tabs / rail tiles with D-pad or Left Stick.
        if from_move and getattr(widget, "_nav_auto_activate", False):
            already_active = (
                bool(getattr(widget, "_current", False))
                or bool(getattr(widget, "_active_page", False))
                or (isinstance(widget, QAbstractButton)
                    and widget.isCheckable() and widget.isChecked())
            )
            if not already_active and isinstance(widget, QAbstractButton):
                self._last_content_item = None
                self._auto_activating = True
                try:
                    widget.click()
                finally:
                    self._auto_activating = False
                # Keep controller cursor anchored on the rail/tab item just moved onto
                self._current = widget
                self._shown = True
                self._watch_current(widget)
                self._set_widget_nav_focus(widget, True)

    def is_showing(self) -> bool:
        """Whether the ring is on screen right now."""
        return self._shown

    def hide_ring(self):
        if self._current is not None:
            self._set_widget_nav_focus(self._current, False)
        self._watch_current(None)
        self._shown = False
        self._mouse_timer.stop()
        self._hide_rings()

    def refresh_ring(self):
        """Put the outline back where it belongs after a layout change."""
        if self._shown and self._current is not None:
            if self._alive(self._current):
                if getattr(self._current, "_nav_no_ring", False):
                    self._hide_rings()
                else:
                    ring = self._ring_for(self._current.window())
                    self._hide_rings(keep=ring)
                    ring.surround(self._current,
                                  self._clip_rect(self._current))
            else:
                # The lit control vanished under the ring — a page switch hid
                # it, a row was deleted, its popup closed. That is not the
                # user hiding the ring: keep `_shown` so whatever now sits on
                # top — a freshly opened page, the popup's owner — picks the
                # session up instead of the next press starting it over.
                self._set_widget_nav_focus(self._current, False)
                self._hide_rings()

    @staticmethod
    def _alive(widget) -> bool:
        try:
            return widget is not None and widget.isVisible()
        except RuntimeError:      # the C++ object is gone
            return False

    def _check_mouse(self):
        """A mouse user is driving: take the ring away again.

        Two things have to be true before the ring goes, and both were learned
        the hard way on a real desktop. The pointer has to have moved a
        deliberate distance, because a resting mouse reports a pixel of drift
        and a ring that vanishes between two presses makes every press look
        like it did nothing. And it has to have moved *over this window*: a
        pointer wandering on another monitor says nothing about whether the
        person in front of the launcher is using a controller.

        Polled rather than filtered: an application-wide event filter would run
        Python for every event Qt delivers, and the only thing being asked is
        where the pointer is.
        """
        position = QCursor.pos()
        if self._mouse_at is None:
            self._mouse_at = position
            return
        moved = (abs(position.x() - self._mouse_at.x())
                 + abs(position.y() - self._mouse_at.y()))
        if moved < self.MOUSE_JITTER:
            return
        if not self._window.frameGeometry().contains(position):
            top = (self._current.window()
                   if self._alive(self._current) else None)
            if (top is None or top is self._window
                    or not top.frameGeometry().contains(position)):
                self._mouse_at = position     # elsewhere: not our business
                return
        self.hide_ring()

    # -- scrolling --------------------------------------------------------
    def _reveal(self, widget: QWidget):
        area = self._scroll_area(widget)
        if area is not None:
            area.ensureWidgetVisible(widget, 24, 24)

    def _watch_scrollbar(self, bar: QScrollBar):
        if bar is None:
            return
        bid = id(bar)
        if bid in self._watched_bars:
            return
        self._watched_bars.add(bid)
        bar.valueChanged.connect(
            lambda _v: self.refresh_ring()
            if (self._shown and self._ring_visible()) else None
        )
        bar.destroyed.connect(lambda _o=None, key=bid: self._watched_bars.discard(key))

    @staticmethod
    def _is_scrollable(area: QAbstractScrollArea) -> bool:
        if area is None or not area.isVisible():
            return False
        bar = area.verticalScrollBar()
        return bar is not None and bar.maximum() > bar.minimum()

    def _target_scroll_area(self) -> QAbstractScrollArea:
        widget = self._current if self._alive(self._current) else None
        area = self._scroll_area(widget) if widget is not None else None
        if not self._is_scrollable(area):
            area = self._largest_scroll_area()
        return area

    def _set_analog_scroll(self, rate: float):
        """Drive stepless proportional scrolling from the right analog stick."""
        rate = float(rate)
        if not self.ready() or abs(rate) < 1e-4:
            prev = self._analog_area
            self._analog_area = None
            if prev is not None and self._alive(prev):
                ctrl = getattr(prev, "_ore_smooth_scroll", None)
                if ctrl is not None and hasattr(ctrl, "set_analog_velocity"):
                    ctrl.set_analog_velocity(0.0)
            return

        area = self._target_scroll_area()
        if area is None or not self._is_scrollable(area):
            prev = self._analog_area
            self._analog_area = None
            if prev is not None and self._alive(prev):
                ctrl = getattr(prev, "_ore_smooth_scroll", None)
                if ctrl is not None and hasattr(ctrl, "set_analog_velocity"):
                    ctrl.set_analog_velocity(0.0)
            return

        if (self._analog_area is not None and self._analog_area is not area
                and self._alive(self._analog_area)):
            prev_ctrl = getattr(self._analog_area, "_ore_smooth_scroll", None)
            if prev_ctrl is not None and hasattr(prev_ctrl, "set_analog_velocity"):
                prev_ctrl.set_analog_velocity(0.0)

        self._analog_area = area
        ctrl = getattr(area, "_ore_smooth_scroll", None)
        if ctrl is None:
            from .mc_style import enable_smooth_scroll
            enable_smooth_scroll(area)
            ctrl = getattr(area, "_ore_smooth_scroll", None)
        self._watch_scrollbar(area.verticalScrollBar())
        if ctrl is not None and hasattr(ctrl, "set_analog_velocity"):
            ctrl.set_analog_velocity(rate * _ANALOG_MAX_SPEED)

    def _scroll(self, direction):
        area = self._target_scroll_area()
        if area is None:
            return
        bar = area.verticalScrollBar()
        if bar is None or bar.maximum() <= bar.minimum():
            return
        self._watch_scrollbar(bar)
        delta = -_SCROLL_STEP if direction == "scroll_up" else _SCROLL_STEP
        ctrl = getattr(area, "_ore_smooth_scroll", None)
        if ctrl is not None and hasattr(ctrl, "scroll_by"):
            ctrl.scroll_by(float(delta), tau=0.075)
        else:
            bar.setValue(bar.value() + delta)
        if self._shown and self._ring_visible():
            self.refresh_ring()

    def _largest_scroll_area(self) -> QAbstractScrollArea:
        """The biggest visible scrollable view on screen (QScrollArea, QTextBrowser,
        QListWidget, QTextEdit) — what the right stick scrolls like a mouse wheel."""
        best_scrollable = None
        best_scrollable_area = 0
        best_any = None
        best_any_area = 0
        for area in self._scope().findChildren(QAbstractScrollArea):
            if not area.isVisible():
                continue
            size = area.width() * area.height()
            if size > best_any_area:
                best_any, best_any_area = area, size
            if self._is_scrollable(area) and size > best_scrollable_area:
                best_scrollable, best_scrollable_area = area, size
        return best_scrollable if best_scrollable is not None else best_any

    def _scroll_towards(self, direction) -> bool:
        """Scroll the panel the ring sits in. True when anything moved."""
        if not self._alive(self._current):
            return False
        area = self._scroll_area(self._current)
        if area is None:
            return False
        bar = area.verticalScrollBar()
        if direction == "down" and bar.value() >= bar.maximum():
            return False
        if direction == "up" and bar.value() <= bar.minimum():
            return False
        bar.setValue(bar.value()
                     + (-_SCROLL_PRESS if direction == "up" else _SCROLL_PRESS))
        return True

    # -- moving -----------------------------------------------------------
    def _entry_item(self, items, rects):
        if self._primary_item is not None and self._scope() is self._window:
            try:
                preferred = self._primary_item()
            except Exception:
                preferred = None
            if preferred is not None and preferred in items:
                return preferred
        return reading_order(items, rects)[0] if items else None

    def move_to_entry(self):
        items, rects = self._items()
        target = self._entry_item(items, rects)
        if target is not None:
            self.show_ring(target)

    def enter(self, container: QWidget):
        """Put the ring on the first control inside a container."""
        items, rects = self._items(container)
        if items:
            self.show_ring(reading_order(items, rects)[0])
            return True
        return False

    def focus_content(self, container, fallback=None, final=None, attempts=8):
        """Land the ring inside content the user just switched to (LB/RB).

        Switching tabs means the user is now working in the content area, so
        the ring must leave the sidebar. Lists fill in asynchronously, so keep
        trying for a short while; meanwhile park the ring on the first control
        of `fallback` (e.g. the page around the tab widget), never on the
        rail. `final` runs if nothing at all could be reached.
        """
        self._focus_gen += 1
        gen = self._focus_gen

        def land(scope):
            if scope is None or not self._alive(scope):
                return None
            items, rects = self._items(scope)
            pairs = [(w, r) for w, r in zip(items, rects)
                     if not self._in_rail(w)]
            if not pairs:
                return None
            target = reading_order([w for w, _ in pairs],
                                   [r for _, r in pairs])[0]
            self._last_content_item = target
            self.show_ring(target)
            return target

        def attempt(n, parked):
            if gen != self._focus_gen or not self._alive(container):
                return
            if parked is not None and (
                    not self._shown or self._current is not parked):
                return  # mouse hid the ring, or it moved elsewhere
            if land(container) is not None:
                return
            if parked is None and fallback is not None:
                parked = land(fallback)
            if n < attempts:
                QTimer.singleShot(60 * (n + 1),
                                  lambda: attempt(n + 1, parked))
            elif parked is None and final is not None:
                final()

        QTimer.singleShot(0, lambda: attempt(0, None))

    def _in_rail(self, widget: QWidget) -> bool:
        if widget is None or self._rail is None or self._scope() is not self._window:
            return False
        try:
            return widget is self._rail or self._rail.isAncestorOf(widget)
        except RuntimeError:
            return False

    def _resolve_active_rail_item(self, items):
        """Return the sidebar's own currently active item, ignoring content scroll."""
        if self._active_rail_item is not None:
            try:
                target = self._active_rail_item()
            except Exception:
                target = None
            if target is not None and target in items:
                return target
        rail_items = [w for w in items if self._in_rail(w)]
        return rail_items[0] if rail_items else None

    def _relocate_scrolled_off(self, items, rects):
        """The focused control was scrolled out of view (right stick / wheel):
        return the visible control nearest to where it went, preferring its
        own scroll area, so the next press continues from the content on
        screen instead of jumping back to the page entry. None if n/a."""
        cur = self._current
        if (cur is None or not self._alive(cur)
                or self._scope() is not self._window
                or cur.window() is not self._window or self._in_rail(cur)):
            return None
        area = self._scroll_area(cur)
        if area is None:
            return None
        cx, cy, cw, ch = self._box(cur)
        ccx, ccy = cx + cw / 2.0, cy + ch / 2.0

        def nearest(indices):
            best, best_d = None, None
            for i in indices:
                x, y, w, h = rects[i]
                dx = (x + w / 2.0) - ccx
                dy = (y + h / 2.0) - ccy
                d = dy * dy * 4.0 + dx * dx   # vertical distance dominates
                if best_d is None or d < best_d:
                    best, best_d = i, d
            return best

        same = [i for i, w in enumerate(items)
                if not self._in_rail(w) and area.isAncestorOf(w)]
        pick = nearest(same)
        if pick is None:
            pick = nearest([i for i, w in enumerate(items)
                            if not self._in_rail(w)])
        return items[pick] if pick is not None else None

    def _spatial_in_area(self, items, rects, current, direction):
        """Strict 2D directional step inside the current scroll area.

        Pushing UP always moves to a widget physically above, DOWN strictly
        below, LEFT strictly left, RIGHT strictly right — never mapping
        up/down to horizontal previous/next across a multi-column grid.
        """
        area = self._scroll_area(items[current])
        if area is None:
            return None
        group = [i for i in range(len(items))
                 if self._scroll_area(items[i]) is area]
        if current not in group or len(group) < 2:
            return None
        group_rects = [rects[i] for i in group]
        local_idx = group.index(current)
        picked = choose_neighbour(group_rects, local_idx, direction, wrap=False)
        return group[picked] if picked is not None else None

    def _move(self, direction):
        # A list or a tab bar navigates itself: give it the key rather than
        # stepping off it, so a version list scrolls its own selection.
        if isinstance(self._current, _SELF_NAVIGATING) and self._alive(
                self._current):
            if self._send_self_navigation(self._current, direction):
                return
        items, rects = self._items()
        if not items:
            return
        if self._current not in items:
            if (self._scope() is not self._window
                    and self._current is not None
                    and self._alive(self._current)
                    and self._current.window() is self._window):
                self._pre_popup_item = self._current
            elif (self._scope() is self._window
                    and self._pre_popup_item is not None
                    and self._pre_popup_item in items):
                anchor = self._pre_popup_item
                self._pre_popup_item = None
                self.show_ring(anchor)
                return
            target = self._relocate_scrolled_off(items, rects)
            if target is not None:
                self._last_content_item = target
                self.show_ring(target)
                return
            self.move_to_entry()
            return

        # Independent left-sidebar navigation zone: sidebar state is decoupled
        # from content scrolling so returning left from a scrolled page always
        # lands on the sidebar's own active item rather than a random Y-aligned tab.
        if self._rail is not None and self._scope() is self._window:
            in_rail = self._in_rail(self._current)
            rail_indices = [i for i, w in enumerate(items) if self._in_rail(w)]
            content_indices = [i for i, w in enumerate(items) if not self._in_rail(w)]

            if in_rail:
                if direction in ("up", "down"):
                    rail_rects = [rects[i] for i in rail_indices]
                    cur_r = rail_indices.index(items.index(self._current))
                    picked = choose_neighbour(rail_rects, cur_r, direction, wrap=False)
                    if picked is not None:
                        self.show_ring(items[rail_indices[picked]], from_move=True)
                    return
                if direction == "left":
                    # Stay cleanly anchored on the sidebar; never wrap across window.
                    return
                if direction == "right":
                    # Return to remembered content item if still visible, else page entry.
                    last = self._last_content_item
                    if (last is not None and last in items
                            and not self._in_rail(last)):
                        self.show_ring(last, from_move=True)
                        return
                    content_items = [items[i] for i in content_indices]
                    content_rects = [rects[i] for i in content_indices]
                    target = self._entry_item(content_items, content_rects)
                    if target is not None:
                        self.show_ring(target, from_move=True)
                    return

            # Outside the sidebar: restrict spatial search to content/header first.
            cur_idx = items.index(self._current)
            index = None
            if direction in ("up", "down"):
                index = self._spatial_in_area(items, rects, cur_idx, direction)
                if index is None and self._scroll_area(self._current) is not None:
                    if self._scroll_towards(direction):
                        items, rects = self._items()
                        if self._current not in items:
                            self.refresh_ring()
                            return
                        cur_idx = items.index(self._current)
                        index = self._spatial_in_area(items, rects, cur_idx, direction)
                        if index is None:
                            self.refresh_ring()
                            return
                        content_indices = [i for i, w in enumerate(items)
                                           if not self._in_rail(w)]
            if index is None and cur_idx in content_indices:
                c_rects = [rects[i] for i in content_indices]
                c_cur = content_indices.index(cur_idx)
                picked = choose_neighbour(c_rects, c_cur, direction, wrap=False)
                if picked is not None:
                    index = content_indices[picked]

            if index is not None:
                self._last_content_item = items[index]
                self.show_ring(items[index], from_move=True)
                return

            # Leftmost edge of content pane + LEFT press -> jump to sidebar's own
            # active item (independent of content scroll position).
            if direction == "left":
                self._last_content_item = self._current
                rail_target = self._resolve_active_rail_item(items)
                if rail_target is not None:
                    self.show_ring(rail_target, from_move=True)
            return

        # Popup / modal dialog scope (no sidebar): pure 2D spatial navigation
        current = items.index(self._current)
        index = None
        if direction in ("up", "down"):
            index = self._spatial_in_area(items, rects, current, direction)
            if index is None and self._scroll_area(self._current) is not None:
                if self._scroll_towards(direction):
                    items, rects = self._items()
                    if self._current not in items:
                        self.refresh_ring()
                        return
                    current = items.index(self._current)
                    index = self._spatial_in_area(items, rects, current, direction)
                    if index is None:
                        self.refresh_ring()
                        return
        if index is None:
            index = choose_neighbour(rects, current, direction, wrap=False)
        if index is not None:
            self.show_ring(items[index], from_move=True)

    def _send_self_navigation(self, widget, direction) -> bool:
        """Hand an arrow press to a widget that knows what to do with it.

        A tab bar only answers left and right, a list only up and down; the
        other axis is a move off the widget and is left to the ring.
        """
        if isinstance(widget, QTabBar):
            if direction not in _HORIZONTAL:
                return False
        elif direction in _HORIZONTAL:
            return False
        self._send_key(widget, _ARROW_KEYS[direction])
        self.refresh_ring()
        return True

    @staticmethod
    def _send_key(widget: QWidget, key, modifiers=Qt.NoModifier):
        app = QApplication.instance()
        for kind in (QEvent.KeyPress, QEvent.KeyRelease):
            app.sendEvent(widget, QKeyEvent(kind, key, modifiers))

    def _enter_popup(self):
        """Hand controller focus straight into a freshly opened popup/dialog."""
        scope = self._scope()
        if scope is self._window:
            return
        items, rects = self._items(scope)
        if not items:
            self._hide_rings()
            return
        target = self._entry_item(items, rects) or items[0]
        self.show_ring(target)

    def _restore_after_popup(self):
        """Return controller focus to the control that opened the popup."""
        if self._scope() is not self._window:
            return
        anchor = self._pre_popup_item
        self._pre_popup_item = None
        if anchor is not None and self._alive(anchor) and anchor.isVisible():
            self.show_ring(anchor)
        else:
            self.refresh_ring()

    # -- acting -----------------------------------------------------------
    def _activate(self):
        if not self._shown or not self._alive(self._current):
            self._resume()          # never activate what is not lit up
            return
        if self._scope() is self._window:
            items, rects = self._items()
            if self._current not in items:
                target = self._relocate_scrolled_off(items, rects)
                if target is not None:
                    self._last_content_item = target
                    self.show_ring(target)
                    return
        widget = self._current
        was_main = (self._scope() is self._window)
        if isinstance(widget, QAbstractButton):
            widget.click()
            if was_main and self._scope() is not self._window:
                self._pre_popup_item = widget
                self._enter_popup()
            elif not was_main and self._scope() is self._window:
                self._restore_after_popup()
            elif self._shown:
                QTimer.singleShot(0, self.refresh_ring)
            return
        switch = getattr(widget, "switch", None)
        if isinstance(switch, QAbstractButton):
            switch.click()
            if self._shown:
                QTimer.singleShot(0, self.refresh_ring)
            return
        if isinstance(widget, (QLineEdit, QTextEdit, QPlainTextEdit)):
            widget.setFocus(Qt.OtherFocusReason)
            return
        if isinstance(widget, QComboBox):
            if was_main:
                self._pre_popup_item = widget
            widget.showPopup()
            self._enter_popup()
            return
        if isinstance(widget, (QListView, QTabBar)):
            self._send_key(widget, Qt.Key_Return)
            if not was_main:
                if self._scope() is self._window:
                    self._restore_after_popup()
                else:
                    QTimer.singleShot(0, self._restore_after_popup)
            return
        self._click(widget)
        if was_main and self._scope() is not self._window:
            self._pre_popup_item = widget
            self._enter_popup()
        elif not was_main and self._scope() is self._window:
            self._restore_after_popup()
        elif self._shown:
            QTimer.singleShot(0, self.refresh_ring)

    @staticmethod
    def _click(widget: QWidget):
        """Press and release a widget that only answers the mouse."""
        centre = widget.rect().center()
        app = QApplication.instance()
        for kind, button in ((QEvent.MouseButtonPress, Qt.LeftButton),
                             (QEvent.MouseButtonRelease, Qt.NoButton)):
            app.sendEvent(widget, QMouseEvent(
                kind, centre, widget.mapToGlobal(centre), Qt.LeftButton,
                button, Qt.NoModifier))

    def _back(self):
        app = QApplication.instance()
        popup = app.activePopupWidget() if app is not None else None
        if popup is not None:
            popup.close()
            self._restore_after_popup()
            return
        modal = app.activeModalWidget() if app is not None else None
        if modal is not None:
            self._send_key(modal, Qt.Key_Escape)
            QTimer.singleShot(0, self._restore_after_popup)
            return
        if self._on_back is not None:
            self._on_back()

    def _switch_tab(self, step):
        bar = self._tab_bar()
        if bar is not None and bar.count() >= 2:
            bar.setCurrentIndex((bar.currentIndex() + step) % bar.count())
            # The old tab's controls are gone; land on the new tab's first one
            # rather than leaving the ring on something that no longer shows.
            self._enter_current_tab(bar)
            return
        if self._scope() is self._window and self._on_tab_step is not None:
            self._on_tab_step(step)

    def _tab_bar(self) -> QTabBar:
        if isinstance(self._current, QTabBar) and self._alive(self._current):
            return self._current
        for bar in self._scope().findChildren(QTabBar):
            if bar.isVisible() and bar.count():
                return bar
        return None

    def _enter_current_tab(self, bar: QTabBar):
        tabs = bar.parentWidget()
        page = getattr(tabs, "currentWidget", None)
        container = page() if callable(page) else None
        # Controls around the tab widget (search box, filters) hold the ring
        # while the tab's own list is still loading.
        fallback = tabs.parentWidget() if tabs is not None else None
        if container is None:
            container, fallback = (fallback or self._scope()), None
        self.focus_content(container, fallback=fallback)

    def _resume(self):
        """Bring the ring back where it was, or start it somewhere sensible.

        The first press after the ring is hidden — at startup, or once a mouse
        movement has taken it away — only makes it visible again. It does not
        move and it does not activate, so picking the mouse up and putting it
        down again never costs the user their place.
        """
        items, _rects = self._items()
        if self._current is not None and self._current in items:
            self.show_ring(self._current)
        else:
            target = self._relocate_scrolled_off(items, _rects)
            if target is not None:
                self._last_content_item = target
                self.show_ring(target)
            else:
                self.move_to_entry()

    # -- input ------------------------------------------------------------
    def ready(self) -> bool:
        """Whether the launcher should be acting on controller input at all.

        False while the window is hidden — which is what it does in Game Mode
        when it steps aside for Minecraft — and while the owner says the game
        is running.
        """
        if not self._window.isVisible() or self._window.isMinimized():
            return False
        if self._accepts_input is None:
            return True
        try:
            return bool(self._accepts_input())
        except Exception:
            return True

    def dispatch(self, action):
        """Apply one logical controller action to the window."""
        if not self.ready():
            return
        if action in ("up", "down", "left", "right", "accept", "back"):
            self._focus_gen += 1  # a hand-driven move cancels pending focus
        if action in ("up", "down", "left", "right"):
            if self._shown:
                self._move(action)
            else:
                self._resume()
        elif action == "accept":
            self._activate()
        elif action == "back":
            self._back()
        elif action == "start":
            if self._scope() is self._window and self._on_start is not None:
                self._on_start()
        elif action == "prev_tab":
            self._switch_tab(-1)
        elif action == "next_tab":
            self._switch_tab(1)
        elif action in ("scroll_up", "scroll_down"):
            self._scroll(action)
