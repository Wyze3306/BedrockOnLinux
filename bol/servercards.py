"""The wide pictures of the servers that have none, for the Servers tab.

A server's card on Microsoft's page is a 16:9 picture. Most of the public
list's servers only have a square logo, which that frame cuts at the top and
bottom, and some have no picture at all. This draws the missing ones once,
beside the list's other pictures (see ``serverbrowser.prefetch_images``):
the whole logo over its own colours, or the server's name over one of the
game's landscapes.

Drawn with Qt, which the launcher's window already uses. Without it (a
command-line only install) nothing is drawn and the page shows what the list
has.
"""
# SPDX-License-Identifier: MIT

import hashlib
from pathlib import Path

WIDTH, HEIGHT = 640, 360
# Part of every card's file name: a new look redraws them all.
_LOOK = "1"
_QUALITY = 88
# The room a logo or a name may take, and how dark what is behind it gets.
_LOGO_BOX = (0.80, 0.80)
_NAME_BOX = (0.86, 0.62)
_LOGO_SHADE, _NAME_SHADE = 110, 130
_NAME_SIZES = range(84, 29, -6)


def stem(slug, name, logo=None):
    """The file name of one server's card: it changes with what is drawn."""
    what = "\0".join((_LOOK, str(name)))
    if logo is not None:
        try:
            what += "\0%d" % Path(logo).stat().st_size
        except OSError:
            pass
    return "%s-%s" % (slug, hashlib.sha1(
        what.encode("utf-8", "replace")).hexdigest()[:8])


def _covering(image, width, height):
    """``image`` filling the whole of a frame, what overflows cut evenly."""
    from PySide6.QtCore import Qt
    big = image.scaled(width, height, Qt.KeepAspectRatioByExpanding,
                       Qt.SmoothTransformation)
    return big.copy((big.width() - width) // 2, (big.height() - height) // 2,
                    width, height)


def _blurred(image):
    """The colours of ``image`` filling a card, without its shapes."""
    from PySide6.QtCore import Qt
    out = _covering(image, 16, 9)
    for size in ((64, 36), (WIDTH, HEIGHT)):
        out = out.scaled(*size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    return out


def _load(path):
    from PySide6.QtGui import QImage
    image = QImage(str(path))
    return None if image.isNull() else image


def _save(image, dst):
    """Written whole or not at all: the page may be copying the cards."""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tmp")
    if not image.save(str(tmp), "JPG", _QUALITY):
        return False
    tmp.replace(dst)
    return True


def _canvas(behind, shade):
    from PySide6.QtGui import QColor, QImage, QPainter
    card = QImage(WIDTH, HEIGHT, QImage.Format_RGB32)
    card.fill(QColor("#313233"))
    p = QPainter(card)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    if behind is not None:
        p.drawImage(0, 0, behind)
        p.fillRect(card.rect(), QColor(0, 0, 0, shade))
    return card, p


def draw_logo(logo, dst):
    """A card with the whole of ``logo``; True once written."""
    try:
        from PySide6.QtCore import Qt
    except ImportError:
        return False
    image = _load(logo)
    if image is None:
        return False
    box = int(WIDTH * _LOGO_BOX[0]), int(HEIGHT * _LOGO_BOX[1])
    card, p = _canvas(_blurred(image), _LOGO_SHADE)
    # A tiny icon is pixel art: enlarged as such rather than smeared.
    small = max(image.width(), image.height()) <= 64
    whole = image.scaled(*box, Qt.KeepAspectRatio,
                         Qt.FastTransformation if small
                         else Qt.SmoothTransformation)
    p.drawImage((WIDTH - whole.width()) // 2, (HEIGHT - whole.height()) // 2,
                whole)
    p.end()
    return _save(card, dst)


def _font_family(fonts):
    """The game's title font, from its own files; "" without it."""
    from PySide6.QtGui import QFontDatabase
    for path in sorted(Path(fonts).glob("Minecraft-Ten-*.otf")):
        families = QFontDatabase.applicationFontFamilies(
            QFontDatabase.addApplicationFont(str(path)))
        if families:
            return families[0]
    return ""


class Names:
    """Draws names in the game's title font over its landscapes.

    ``landscapes`` are picture files, ``fonts`` the game's font folder. Text
    needs a running Qt application, which only the launcher's window has:
    ``ready`` says whether there is one.
    """

    def __init__(self, landscapes, fonts):
        self.behind = []
        self.family = ""
        self.ready = False
        try:
            from PySide6.QtGui import QFontDatabase, QGuiApplication
        except ImportError:
            return
        if QGuiApplication.instance() is None:
            return
        for path in landscapes:
            image = _load(path)
            if image is not None:
                self.behind.append(_covering(image, WIDTH, HEIGHT))
        self.family = _font_family(fonts)
        # Never a card without its name: with no font at all, none is drawn.
        self.ready = bool(self.behind and (self.family
                                           or QFontDatabase.families()))

    def draw(self, name, dst):
        """A card with ``name`` written on it; True once written."""
        name = " ".join(str(name).split())
        if not self.ready or not name:
            return False
        from PySide6.QtCore import QRect, Qt
        from PySide6.QtGui import QColor, QFont, QFontMetrics
        at = int(hashlib.sha1(name.encode("utf-8", "replace")).hexdigest(), 16)
        card, p = _canvas(self.behind[at % len(self.behind)], _NAME_SHADE)
        flags = int(Qt.AlignCenter | Qt.TextWordWrap)
        wide, high = int(WIDTH * _NAME_BOX[0]), int(HEIGHT * _NAME_BOX[1])
        for size in _NAME_SIZES:
            font = QFont(self.family) if self.family else QFont()
            font.setPixelSize(size)
            font.setBold(not self.family)
            metrics = QFontMetrics(font)
            took = metrics.boundingRect(QRect(0, 0, wide, 4000), flags, name)
            # Whole words on their line: none sticks out of the box.
            if took.height() <= high and all(
                    metrics.horizontalAdvance(w) <= wide
                    for w in name.split()):
                break
        p.setFont(font)
        frame = QRect((WIDTH - wide) // 2, (HEIGHT - high) // 2, wide, high)
        p.setPen(QColor(0, 0, 0, 200))
        p.drawText(frame.translated(0, max(3, size // 14)), flags, name)
        p.setPen(QColor("#ffffff"))
        p.drawText(frame, flags, name)
        p.end()
        return _save(card, dst)
