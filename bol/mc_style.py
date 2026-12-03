"""bol.mc_style — Minecraft Launcher / Ore-UI widgets, smooth hover glow, and art.

Standard UI copy uses crisp system sans-serif typography matching the official
Minecraft Launcher proportions, while the bundled MinecraftDefault TTF font is
reserved for the 3D PLAY button and animated title splash text.
"""
# SPDX-License-Identifier: MIT

from __future__ import annotations

import html
import math
from pathlib import Path
from typing import Optional

from PySide6.QtCore import (
    QEasingCurve, QEvent, QObject, QPoint, QPropertyAnimation, QRect, QSize,
    Qt, QTimer, QVariantAnimation, Signal,
)
from PySide6.QtGui import (
    QColor, QFont, QFontDatabase, QFontMetrics, QLinearGradient, QPainter, QPen,
    QPixmap, QRadialGradient,
)
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPushButton, QScrollArea, QSizeGrip, QSizePolicy,
    QTabBar, QTabWidget, QToolTip, QVBoxLayout, QWidget,
)

from .i18n import tr


_ASSETS_DIR = Path(__file__).resolve().parent / "assets"
_MC_FONT_FAMILY: Optional[str] = None
_LOGO_CACHE: dict[bool, Optional[QPixmap]] = {}


def load_minecraft_font() -> str:
    """Register bundled MinecraftDefault TTF fonts once and return family name."""
    global _MC_FONT_FAMILY
    if _MC_FONT_FAMILY is not None:
        return _MC_FONT_FAMILY

    family = ""
    for fname in ("MinecraftDefault-Regular.ttf", "MinecraftDefault-Bold.ttf"):
        path = _ASSETS_DIR / fname
        if path.is_file():
            fid = QFontDatabase.addApplicationFont(str(path))
            if fid >= 0:
                fams = QFontDatabase.applicationFontFamilies(fid)
                if fams:
                    family = fams[0]
    _MC_FONT_FAMILY = family
    return _MC_FONT_FAMILY


def mc_font(base: QFont, pixel_size: int, bold: bool = False) -> QFont:
    """Return a QFont preferring the bundled Minecraft pixel font (for PLAY & Splash)."""
    fam = load_minecraft_font()
    f = QFont(fam) if fam else QFont(base)
    f.setPixelSize(pixel_size)
    f.setBold(bold)
    return f


def ui_font(base: QFont, pixel_size: int, bold: bool = False,
            weight: Optional[QFont.Weight] = None) -> QFont:
    """Crisp sans-serif UI font matching official launcher typography."""
    f = QFont(base)
    f.setPixelSize(pixel_size)
    if weight is not None:
        f.setWeight(weight)
    else:
        f.setBold(bold)
    return f


def load_logo_pixmap(preview: bool = False) -> Optional[QPixmap]:
    """Load and cache the transparent MCBE / Minecraft Preview logo PNG."""
    key = bool(preview)
    if key in _LOGO_CACHE:
        return _LOGO_CACHE[key]
    path = _ASSETS_DIR / ("logo-preview.png" if key else "logo-bedrock.png")
    pm = QPixmap(str(path)) if path.is_file() else QPixmap()
    _LOGO_CACHE[key] = pm if not pm.isNull() else None
    return _LOGO_CACHE[key]


def _lerp_color(c1: QColor, c2: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, float(t)))
    return QColor(
        round(c1.red() + (c2.red() - c1.red()) * t),
        round(c1.green() + (c2.green() - c1.green()) * t),
        round(c1.blue() + (c2.blue() - c1.blue()) * t),
        round(c1.alpha() + (c2.alpha() - c1.alpha()) * t),
    )


def _paint_soft_glow(p: QPainter, rect: QRect, t: float, *,
                     color: QColor = QColor(255, 255, 255),
                     max_alpha: int = 34):
    """Paint a subtle radial soft-glow wash that fades in smoothly with ``t``."""
    if t <= 0.005:
        return
    p.save()
    p.setPen(Qt.NoPen)
    cx = rect.center().x()
    cy = rect.top() + rect.height() * 0.35
    radius = max(rect.width(), rect.height()) * 0.72
    grad = QRadialGradient(cx, cy, max(1.0, radius))
    inner = QColor(color.red(), color.green(), color.blue(), int(max_alpha * t))
    outer = QColor(color.red(), color.green(), color.blue(), 0)
    grad.setColorAt(0.0, inner)
    grad.setColorAt(1.0, outer)
    p.fillRect(rect, grad)
    p.restore()


class _HoverAnimMixin:
    """Smooth 150ms ease-out hover-glow fade-in/out animation."""

    def _init_hover_anim(self, duration: int = 150):
        self._hover_t: float = 0.0
        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setDuration(duration)
        self._hover_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hover_anim.valueChanged.connect(self._on_hover_anim_value)

    def _on_hover_anim_value(self, value):
        self._hover_t = float(value)
        self.update()

    def _animate_hover(self, target: float):
        anim = getattr(self, "_hover_anim", None)
        if anim is None:
            self._hover_t = target
            self.update()
            return
        anim.stop()
        anim.setStartValue(self._hover_t)
        anim.setEndValue(target)
        anim.start()

    def enterEvent(self, event):
        self._animate_hover(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._animate_hover(0.0)
        super().leaveEvent(event)


# ======================================================================
# Ore-UI stacked sidebar tile & standalone oblique 3D button painters
# ======================================================================

def _paint_rail_tile(p: QPainter, rect: QRect, theme, *,
                     selected: bool = False, hover_t: float = 0.0,
                     pressed: bool = False):
    """Paint a matte Ore-UI stacked sidebar tile cleanly clipped by the rail edge.

    Deliberately paints NO right-edge highlight so the sidebar's dark right
    border cuts cleanly between navigation and content without buttons floating.
    """
    p.save()
    p.setRenderHint(QPainter.Antialiasing, False)
    p.setPen(Qt.NoPen)

    w, h = rect.width(), rect.height()
    dark = theme.dark

    if selected or pressed:
        face = QColor("#22201f" if dark else "#c0bdb8")
        top_groove = QColor("#080808" if dark else "#88857f")
        inner_sh = QColor("#171514" if dark else "#aca9a3")
        bot_seam = QColor("#0b0b0a" if dark else "#94918b")

        p.setBrush(face)
        p.drawRect(rect)
        if hover_t > 0.01 and not pressed:
            _paint_soft_glow(p, rect, hover_t,
                             color=QColor(255, 255, 255), max_alpha=16)
        # Recessed top shadow groove & clean bottom seam (no bright right rim)
        p.setBrush(top_groove)
        p.drawRect(0, 0, w, 1)
        p.setBrush(inner_sh)
        p.drawRect(0, 1, w, 2)
        p.setBrush(bot_seam)
        p.drawRect(0, h - 1, w, 1)
    else:
        idle_face = QColor("#312e2d" if dark else "#dbd8d2")
        hov_face = QColor("#3e3a38" if dark else "#e8e6e2")
        idle_top = QColor("#4d4947" if dark else "#f7f6f2")
        hov_top = QColor("#67625f" if dark else "#ffffff")
        idle_left = QColor("#3e3b39" if dark else "#eae8e4")
        hov_left = QColor("#54504d" if dark else "#ffffff")
        bot_sh = QColor("#1b1918" if dark else "#b2afa9")
        seam = QColor("#090909" if dark else "#8c8983")

        p.setBrush(_lerp_color(idle_face, hov_face, hover_t))
        p.drawRect(rect)
        _paint_soft_glow(p, rect, hover_t,
                         color=QColor(255, 255, 255), max_alpha=24)

        # Top 2px受光亮边 + subtle 1px left edge; right edge stays flush & matte
        p.setBrush(_lerp_color(idle_top, hov_top, hover_t))
        p.drawRect(0, 0, w, 2)
        p.setBrush(_lerp_color(idle_left, hov_left, hover_t))
        p.drawRect(0, 2, 1, max(0, h - 4))
        # Crisp bottom shadow bevel + 1px dark seam
        p.setBrush(bot_sh)
        p.drawRect(0, h - 2, w, 1)
        p.setBrush(seam)
        p.drawRect(0, h - 1, w, 1)

    p.restore()


def _paint_ore_button(p: QPainter, rect: QRect, theme, *,
                      hover_t: float = 0.0, pressed: bool = False,
                      active: bool = False):
    """Paint a standalone Ore-UI 3D oblique button (like the Dashboard Share button).

    Features a 2px dark outer frame, flat matte top cap with subtle rim, soft
    hover glow fade-in, and a thicker 4px shaded bottom skirt that compresses on press.
    """
    p.save()
    p.setRenderHint(QPainter.Antialiasing, False)
    p.setPen(Qt.NoPen)

    w, h = rect.width(), rect.height()
    dark = theme.dark
    border = 2
    shift = 2 if pressed else 0
    skirt = 2 if pressed else 4

    outer = QColor("#090909" if dark else "#2e2c2a")
    if active:
        face = _lerp_color(QColor("#363331" if dark else "#d2cfc9"),
                           QColor("#433f3d" if dark else "#dedbd5"), hover_t)
        rim = QColor(theme.accent)
        base = QColor("#1c1a19" if dark else "#9c9992")
    else:
        face = _lerp_color(QColor("#33302f" if dark else "#e6e4e0"),
                           QColor("#433f3d" if dark else "#f2f0ec"), hover_t)
        rim = _lerp_color(QColor("#4f4b48" if dark else "#f5f4f0"),
                          QColor("#75706c" if dark else "#ffffff"), hover_t)
        base = _lerp_color(QColor("#1c1a19" if dark else "#aba8a2"),
                           QColor("#262422" if dark else "#b8b5af"), hover_t)

    p.setBrush(outer)
    p.drawRect(0, shift, w, h - shift)

    ix, iy = border, shift + border
    iw, ih = w - border * 2, h - shift - border * 2
    cap_h = max(0, ih - skirt)

    p.setBrush(base)
    p.drawRect(ix, iy + cap_h, iw, skirt)

    p.setBrush(face)
    p.drawRect(ix, iy, iw, cap_h)
    _paint_soft_glow(p, QRect(ix, iy, iw, cap_h), hover_t,
                     color=QColor(theme.accent) if active else QColor(255, 255, 255),
                     max_alpha=28)

    # Crisp inner light rim around the cap
    p.setBrush(rim)
    p.drawRect(ix, iy, iw, 2)
    p.drawRect(ix, iy, 2, cap_h)
    p.drawRect(ix + iw - 2, iy, 2, cap_h)
    p.drawRect(ix, iy + cap_h - 1, iw, 1)

    p.restore()


# ======================================================================
# Pixel block & launcher icons
# ======================================================================

# Exact 8x8 pixel matrices sampled from official Minecraft Wiki icons:
# - Bedrock Edition: File:Bedrock Edition App Store icon 2.png
# - Preview:         File:Minecraft Preview App Store icon 2.png
# - Steve:           File:Steve (player) face.png
_BE_GRASS_8X8 = (
    ("#86d562", "#52a535", "#6cc349", "#86d562", "#6cc349", "#52a535", "#6cc349", "#52a535"),
    ("#52a535", "#66412c", "#52a535", "#3c8527", "#52a535", "#6cc349", "#66412c", "#6cc349"),
    ("#66412c", "#998f8b", "#66412c", "#66412c", "#6cc349", "#66412c", "#805539", "#52a535"),
    ("#976746", "#805539", "#976746", "#ad7a54", "#66412c", "#805539", "#976746", "#66412c"),
    ("#805539", "#66412c", "#66412c", "#976746", "#805539", "#ad7a54", "#66412c", "#66412c"),
    ("#ad7a54", "#805539", "#66412c", "#66412c", "#998f8b", "#805539", "#976746", "#805539"),
    ("#805539", "#976746", "#66412c", "#ad7a54", "#976746", "#ad7a54", "#805539", "#976746"),
    ("#66412c", "#805539", "#998f8b", "#805539", "#805539", "#976746", "#66412c", "#ad7a54"),
)

_BE_PREVIEW_8X8 = (
    ("#976746", "#ad7a54", "#976746", "#805539", "#66412c", "#66412c", "#976746", "#805539"),
    ("#ad7a54", "#66412c", "#805539", "#ad7a54", "#976746", "#66412c", "#998f8b", "#976746"),
    ("#66412c", "#998f8b", "#66412c", "#805539", "#ad7a54", "#976746", "#805539", "#ad7a54"),
    ("#976746", "#805539", "#976746", "#ad7a54", "#976746", "#805539", "#976746", "#66412c"),
    ("#805539", "#66412c", "#66412c", "#976746", "#805539", "#ad7a54", "#66412c", "#66412c"),
    ("#ad7a54", "#805539", "#66412c", "#66412c", "#998f8b", "#805539", "#976746", "#805539"),
    ("#805539", "#976746", "#66412c", "#ad7a54", "#976746", "#ad7a54", "#805539", "#976746"),
    ("#66412c", "#805539", "#998f8b", "#805539", "#805539", "#976746", "#66412c", "#ad7a54"),
)

# Exact 14x14 front-face pixel matrix composited from official Mojang Bedrock
# texture (Mojang/bedrock-samples: textures/entity/chest/normal.png):
# lid front (14,14,14x5) + base front (14,34,14x9) + 2x4 iron latch at (6..7, 3..6).
_CHEST_14X14 = (
    ("#463e32", "#413b2f", "#413b2f", "#413b2f", "#463e32", "#463e32", "#453d31", "#413b2f", "#463e32", "#463e32", "#463e32", "#463e32", "#463e32", "#332e25"),
    ("#463e32", "#ab792d", "#8f691d", "#8f691d", "#8f691d", "#a47227", "#855c1f", "#8b6224", "#ab792d", "#ab792d", "#a47227", "#a76e1f", "#ab792d", "#28241d"),
    ("#443c30", "#a26b23", "#a76e1f", "#a76e1f", "#a76e1f", "#885919", "#543e16", "#543e16", "#885919", "#a26b23", "#a26b23", "#a26b23", "#a76e1f", "#2a251d"),
    ("#463e32", "#7f5f22", "#7f5f22", "#7f5f22", "#956c2e", "#795825", "#cdcdcd", "#a5a5a5", "#543e16", "#7f5f22", "#926323", "#90662a", "#90662a", "#2b261f"),
    ("#413b2f", "#332e25", "#363026", "#363026", "#363026", "#2c271f", "#c2c2c2", "#868686", "#2c271e", "#363026", "#363026", "#332e25", "#332e25", "#1f1c17"),
    ("#463e32", "#775a30", "#73562e", "#775a30", "#775a30", "#614927", "#a5a5a5", "#767676", "#45351a", "#755429", "#775a30", "#775a30", "#775a30", "#2b261f"),
    ("#453c2f", "#926323", "#8e6126", "#8e6126", "#8e6126", "#734f1e", "#919191", "#767676", "#77501c", "#8e6126", "#8e6126", "#8e6126", "#825b26", "#2a251d"),
    ("#463e32", "#ab792d", "#ab792d", "#ab792d", "#a76e1f", "#8f691d", "#ab792d", "#ab792d", "#a47227", "#a47227", "#a47227", "#ab792d", "#956c2e", "#28241d"),
    ("#413b2f", "#8f691d", "#8f691d", "#8f691d", "#ab792d", "#a47227", "#a47227", "#8f691d", "#8f691d", "#8f691d", "#a76e1f", "#ab792d", "#7f5f22", "#28241d"),
    ("#463e32", "#a47227", "#a47227", "#ab792d", "#ab792d", "#8f691d", "#8f691d", "#8f691d", "#8f691d", "#a47227", "#a47227", "#a47227", "#90662a", "#28241d"),
    ("#453c2f", "#a26b23", "#a76e1f", "#a26b23", "#a26b23", "#a26b23", "#a76e1f", "#a76e1f", "#a76e1f", "#a76e1f", "#a76e1f", "#a26b23", "#8e6126", "#2a251d"),
    ("#463e32", "#ab792d", "#ab792d", "#ab792d", "#8f691d", "#ab792d", "#8f691d", "#8f691d", "#8f691d", "#8f691d", "#8f691d", "#a47227", "#956c2e", "#2b261f"),
    ("#463e32", "#956c2e", "#7f5f22", "#7f5f22", "#956c2e", "#956c2e", "#7f5f22", "#956c2e", "#956c2e", "#7f5f22", "#90662a", "#956c2e", "#84622f", "#2b261f"),
    ("#2a251d", "#2a251d", "#2c251d", "#2a251e", "#2a251e", "#2c251d", "#2a251e", "#2a251d", "#2a251d", "#2a251d", "#2a251e", "#27231e", "#2a251e", "#211d17"),
)

_PIXEL_ICON_CACHE: dict[tuple, QPixmap] = {}


def _render_8x8_matrix(cache_key: str, matrix: tuple, size: int,
                       border: bool = True) -> QPixmap:
    key = (cache_key, size, border)
    cached = _PIXEL_ICON_CACHE.get(key)
    if cached is not None:
        return cached

    grid = QPixmap(8, 8)
    grid.fill(Qt.transparent)
    gp = QPainter(grid)
    gp.setRenderHint(QPainter.Antialiasing, False)
    for ry, row in enumerate(matrix):
        for rx, hex_col in enumerate(row):
            gp.fillRect(rx, ry, 1, 1, QColor(hex_col))
    gp.end()

    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, False)
    if border and size >= 12:
        p.fillRect(0, 0, size, size, QColor("#0a0a0a"))
        inner = size - 2
        scaled = grid.scaled(inner, inner, Qt.IgnoreAspectRatio,
                             Qt.FastTransformation)
        p.drawPixmap(1, 1, scaled)
    else:
        scaled = grid.scaled(size, size, Qt.IgnoreAspectRatio,
                             Qt.FastTransformation)
        p.drawPixmap(0, 0, scaled)
    p.end()
    _PIXEL_ICON_CACHE[key] = pm
    return pm


def make_block_pixmap(size: int = 30, preview: bool = False) -> QPixmap:
    """Software-rendered official 8x8 MCBE Grass Block (or Preview Dirt Block)."""
    return _render_8x8_matrix(
        "be_preview" if preview else "be_grass",
        _BE_PREVIEW_8X8 if preview else _BE_GRASS_8X8,
        size,
        border=True,
    )


def draw_pixel_block(p: QPainter, x: int, y: int, size: int, preview: bool = False):
    """Draw the cached software-rendered MCBE Grass / Preview Dirt block."""
    p.drawPixmap(x, y, make_block_pixmap(size, preview=preview))


def make_chest_pixmap(size: int = 28) -> QPixmap:
    """Official 14x14 Minecraft Chest front texture (crisp nearest-neighbour)."""
    key = ("chest_14", size)
    cached = _PIXEL_ICON_CACHE.get(key)
    if cached is not None:
        return cached
    grid = QPixmap(14, 14)
    grid.fill(Qt.transparent)
    gp = QPainter(grid)
    gp.setRenderHint(QPainter.Antialiasing, False)
    for ry, row in enumerate(_CHEST_14X14):
        for rx, hex_col in enumerate(row):
            gp.fillRect(rx, ry, 1, 1, QColor(hex_col))
    gp.end()
    pm = grid.scaled(size, size, Qt.IgnoreAspectRatio, Qt.FastTransformation)
    _PIXEL_ICON_CACHE[key] = pm
    return pm


_LEVILAMINA_16X16 = (
    "..........OO....",
    ".........OLMO...",
    "........OLMMO...",
    ".......OLMDMO...",
    ".......OLMDMO...",
    "..OOO..OMDMDO...",
    ".OLMMO.OMDMDO...",
    ".OMLDMO.ODDMO...",
    "..OMDMO.ODMO....",
    "...OMDMOODO.....",
    "....OODODO......",
    "......OODO......",
    "......ODO.......",
    ".....ODO........",
    ".....ODO........",
    ".....OO.........",
)

_LEVILAMINA_PALETTE = {
    "O": "#1c3d1b",
    "D": "#2f6629",
    "M": "#549940",
    "L": "#87cf67",
}

_LEVILAMINA_CACHE: dict[int, QPixmap] = {}


def make_levilamina_pixmap(size: int = 40) -> QPixmap:
    """Crisp software-rendered 16x16 Minecraft pixel-art LeviLamina sprout icon."""
    cached = _LEVILAMINA_CACHE.get(size)
    if cached is not None:
        return cached
    grid = QPixmap(16, 16)
    grid.fill(Qt.transparent)
    p = QPainter(grid)
    p.setRenderHint(QPainter.Antialiasing, False)
    for ry, row in enumerate(_LEVILAMINA_16X16):
        for rx, key in enumerate(row):
            col = _LEVILAMINA_PALETTE.get(key)
            if col is not None:
                p.fillRect(rx, ry, 1, 1, QColor(col))
    p.end()
    out = grid.scaled(size, size, Qt.KeepAspectRatio, Qt.FastTransformation)
    _LEVILAMINA_CACHE[size] = out
    return out


_STEVE_FACE_8X8 = (
    ("#332411", "#332411", "#3f2a15", "#3f2a15", "#3f2a15", "#3f2a15", "#332411", "#2b1e0d"),
    ("#241808", "#332411", "#332411", "#3f2a15", "#3f2a15", "#332411", "#3f2a15", "#332411"),
    ("#2b1e0d", "#9b6349", "#b3795e", "#b7836b", "#b3795e", "#aa7259", "#9b6349", "#342512"),
    ("#9b6349", "#aa7259", "#b3795e", "#b3795e", "#aa7259", "#aa7259", "#aa7259", "#9b6349"),
    ("#aa7259", "#ffffff", "#523d89", "#aa7259", "#9b6349", "#523d89", "#ffffff", "#aa7259"),
    ("#9b6349", "#aa7259", "#aa7259", "#6a4030", "#6a4030", "#aa7259", "#aa7259", "#9b6349"),
    ("#90593f", "#8f5e3e", "#492510", "#774235", "#774235", "#421d0a", "#8f5e3e", "#815339"),
    ("#94603e", "#815339", "#421d0a", "#492510", "#421d0a", "#492510", "#815339", "#8f5e3e"),
)


def make_steve_pixmap(size: int = 30) -> QPixmap:
    """Software-rendered official 8x8 Steve head icon from Minecraft Wiki."""
    return _render_8x8_matrix("steve_face", _STEVE_FACE_8X8, size, border=True)


class McAvatarBadge(QWidget):
    """Square Ore-UI account avatar (0px radius, no box-in-box overlay).

    Shows the cached Xbox Live Gamerpic when signed in, falling back cleanly
    to the 8x8 Steve head when signed out or before the avatar finishes loading.
    """

    def __init__(self, size: int = 32, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._pixmap: Optional[QPixmap] = None
        self._scaled_cache: tuple[int, int, float, QPixmap] | None = None

    def set_dot_color(self, _color: str):
        """Legacy no-op: status indicator sits inline beside the status text
        instead of overlapping the avatar as a nested box."""

    def set_pixmap(self, pixmap: Optional[QPixmap]):
        if pixmap is not None and pixmap.isNull():
            pixmap = None
        if pixmap is self._pixmap:
            return
        self._pixmap = pixmap
        self._scaled_cache = None
        self.update()

    def _scaled_avatar(self) -> Optional[QPixmap]:
        if self._pixmap is None or self._pixmap.isNull():
            return None
        w, h = self.width(), self.height()
        dpr = max(1.0, float(self.devicePixelRatioF()))
        if (self._scaled_cache is not None
                and self._scaled_cache[0] == w
                and self._scaled_cache[1] == h
                and abs(self._scaled_cache[2] - dpr) < 0.01):
            return self._scaled_cache[3]
        pw = max(1, int(round(w * dpr)))
        ph = max(1, int(round(h * dpr)))
        scaled = self._pixmap.scaled(
            pw, ph, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        # Center-crop to an exact square matching the widget
        cx = max(0, (scaled.width() - pw) // 2)
        cy = max(0, (scaled.height() - ph) // 2)
        cropped = scaled.copy(cx, cy, pw, ph)
        cropped.setDevicePixelRatio(dpr)
        self._scaled_cache = (w, h, dpr, cropped)
        return cropped

    def paintEvent(self, _event):
        p = QPainter(self)
        pix = self._scaled_avatar()
        if pix is not None:
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            p.drawPixmap(0, 0, pix)
        else:
            p.setRenderHint(QPainter.Antialiasing, False)
            p.drawPixmap(0, 0, make_steve_pixmap(self.width()))
        p.end()


def _draw_rail_glyph(p: QPainter, rect: QRect, kind: str, color: QColor):
    """Crisp pixel/geometric icons for the left rail and dock."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, False)
    p.setPen(Qt.NoPen)
    cx, cy = rect.center().x(), rect.center().y()
    p.setBrush(color)

    if kind == "sliders":
        left = cx - 9
        w = 18
        for yy, kx in ((cy - 6, 4), (cy, 11), (cy + 6, 6)):
            p.drawRect(left, yy, w, 2)
            p.drawRect(left + kx, yy - 2, 3, 6)
    elif kind == "news":
        ox, oy = cx - 9, cy - 8
        p.setPen(QPen(color, 2))
        p.setBrush(Qt.NoBrush)
        p.drawRect(ox, oy, 17, 15)
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawRect(ox + 3, oy + 3, 5, 5)
        p.drawRect(ox + 10, oy + 3, 5, 2)
        p.drawRect(ox + 10, oy + 6, 5, 2)
        p.drawRect(ox + 3, oy + 10, 12, 2)
    elif kind == "terminal":
        ox, oy = cx - 8, cy - 5
        p.drawRect(ox, oy, 2, 2)
        p.drawRect(ox + 2, oy + 2, 2, 2)
        p.drawRect(ox + 4, oy + 4, 2, 2)
        p.drawRect(ox + 2, oy + 6, 2, 2)
        p.drawRect(ox, oy + 8, 2, 2)
        p.drawRect(ox + 8, oy + 8, 8, 2)
    elif kind in ("chevron_down", "chevron_up"):
        up = kind == "chevron_up"
        for step in range(4):
            dy = -step if up else step
            base_y = cy + (2 if up else -2) + dy
            p.drawRect(cx - 4 + step, base_y, 2, 2)
            p.drawRect(cx + 3 - step, base_y, 2, 2)
    p.restore()


class McChevron(QWidget):
    """Crisp pixel chevron indicator (`v` or `^`)."""

    def __init__(self, direction: str = "down", theme=None, parent=None):
        super().__init__(parent)
        self._kind = "chevron_up" if direction == "up" else "chevron_down"
        self._theme = theme
        self.setFixedSize(16, 16)

    def set_theme(self, theme):
        self._theme = theme
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        col = QColor(self._theme.sub if self._theme else "#b0b0b0")
        _draw_rail_glyph(p, self.rect(), self._kind, col)


# ======================================================================
# Interactive Minecraft Launcher Controls (with smooth hover glow)
# ======================================================================

def _paint_dock_control(p: QPainter, rect: QRect, theme, *,
                        hover_t: float = 0.0, pressed: bool = False,
                        active: bool = False, accent_bar: bool = False,
                        open_state: bool = False):
    """Tactile single-border Ore-UI control for the PlayBar (strong visual hierarchy, zero box-in-box)."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, False)
    dark = getattr(theme, "dark", True)
    accent = QColor(getattr(theme, "accent", "#3c8527"))

    w, h = rect.width(), rect.height()
    if w <= 2 or h <= 2:
        p.restore()
        return

    # 1px crisp outer frame (matches connected Popup border when open_state=True)
    if open_state:
        outer = QColor("#484848" if dark else "#a0a0a0")
    elif active:
        outer = accent
    elif hover_t > 0.05:
        outer = _lerp_color(QColor("#0a0a0a" if dark else "#888888"),
                            QColor("#585858" if dark else "#555555"), hover_t)
    else:
        outer = QColor("#0a0a0a" if dark else "#888888")

    p.setPen(Qt.NoPen)
    p.setBrush(outer)
    p.drawRect(rect)

    # Interior matte stone face (distinct elevation above the #1b1b1b PlayBar)
    ix, iy, iw, ih = rect.x() + 1, rect.y() + 1, w - 2, h - 2
    if open_state:
        face = QColor("#2a2a2a" if dark else "#e4e4e4")
        hi_top = None
        skirt = QColor("#151515" if dark else "#b5b5b5")
        skirt_h = 2
    elif pressed or active:
        face = QColor("#252525" if dark else "#d2d2d2")
        hi_top = QColor("#2c2c2c" if dark else "#c4c4c4")
        skirt = QColor("#141414" if dark else "#b0b0b0")
        skirt_h = 1
    else:
        face = _lerp_color(QColor("#2f2f2f" if dark else "#ededed"),
                           QColor("#3c3c3c" if dark else "#f7f7f7"), hover_t)
        hi_top = _lerp_color(QColor("#484848" if dark else "#ffffff"),
                             QColor("#606060" if dark else "#ffffff"), hover_t)
        skirt = QColor("#151515" if dark else "#b5b5b5")
        skirt_h = 3

    p.setBrush(face)
    p.drawRect(ix, iy, iw, ih)

    # Subtle 1px inner top highlight & bottom 3D skirt for real tactile depth
    if hi_top is not None:
        p.setBrush(hi_top)
        p.drawRect(ix, iy, iw, 1)
    p.setBrush(skirt)
    p.drawRect(ix, iy + ih - skirt_h, iw, skirt_h)

    # Optional left accent anchor bar (marks the primary version selector)
    if accent_bar:
        bar_col = _lerp_color(accent, accent.lighter(118), hover_t)
        p.setBrush(bar_col)
        p.drawRect(ix, iy, 3, ih)
    elif active:
        p.setBrush(accent)
        p.drawRect(ix, iy + ih - 3, iw, 3)

    p.restore()


class _InstantPressFilter(QObject):
    """Triggers non-drag, non-destructive QAbstractButton interactions
    immediately on left mouse press (pointerdown) instead of waiting for mouse
    release, eliminating ~90ms click latency while swallowing the paired release."""

    def __init__(self, button):
        super().__init__(button)
        self._btn = button
        self._handled = False

    def eventFilter(self, obj, event):
        if obj is not self._btn:
            return False
        etype = event.type()
        if etype in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick) \
                and event.button() == Qt.LeftButton:
            if not self._btn.isEnabled():
                return False
            self._handled = True
            self._btn.click()
            return True
        if etype == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            if self._handled:
                self._handled = False
                return True
        return False


def make_instant_press(button):
    """Enable instant pointerdown response on a non-drag, non-destructive button."""
    if getattr(button, "_ore_instant_press", None) is None:
        flt = _InstantPressFilter(button)
        button.installEventFilter(flt)
        button._ore_instant_press = flt
    return button


class McClickableBox(_HoverAnimMixin, QFrame):
    """Crisp Ore-UI box (stacked rail tile when subtle=True, tactile dock control when flat=True, oblique 3D button otherwise).

    Triggers immediately on left-button press (pointerdown) for instant popup/menu
    opening without latching depressed state when a Qt.Popup grabs the pointer.
    """
    clicked = Signal()

    def __init__(self, theme, parent=None, subtle: bool = False,
                 flat: bool = False, accent_bar: bool = False):
        super().__init__(parent)
        self._theme = theme
        self._subtle = subtle
        self._flat = flat
        self._accent_bar = accent_bar
        self._pressed = False
        self._open_state = False
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self._init_hover_anim(150)

    def set_theme(self, theme):
        self._theme = theme
        self.update()

    def set_open_state(self, is_open: bool):
        if self._open_state != bool(is_open):
            self._open_state = bool(is_open)
            self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.isEnabled():
            self._pressed = False
            self.update()
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            if self._pressed:
                self._pressed = False
                self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event):
        if self._pressed:
            self._pressed = False
            self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        t = self._theme
        if self._flat:
            _paint_dock_control(p, self.rect(), t,
                                hover_t=self._hover_t,
                                pressed=self._pressed,
                                accent_bar=self._accent_bar,
                                open_state=self._open_state)
        elif self._subtle:
            _paint_rail_tile(p, self.rect(), t,
                             selected=False, hover_t=self._hover_t,
                             pressed=self._pressed)
        else:
            _paint_ore_button(p, self.rect(), t,
                              hover_t=self._hover_t, pressed=self._pressed)


class McRailEditionButton(_HoverAnimMixin, QPushButton):
    """Compact left-rail game edition tile (Bedrock / Preview)."""

    def __init__(self, edition_title: str, preview: bool, theme, parent=None):
        super().__init__(parent)
        self._edition_title = edition_title
        self._preview = preview
        self._theme = theme
        self._bar_t = 0.0
        self.setText("Preview" if preview else "Stable")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setFixedHeight(58)
        self._init_hover_anim(150)

        self._bar_anim = QVariantAnimation(self)
        self._bar_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._bar_anim.valueChanged.connect(self._on_bar_tick)
        self.toggled.connect(self._animate_bar)
        make_instant_press(self)

    def _on_bar_tick(self, value):
        self._bar_t = float(value)
        self.update()

    def _animate_bar(self, active: bool):
        target = 1.0 if active else 0.0
        self._bar_anim.stop()
        if not self.isVisible():
            self._bar_t = target
            self.update()
            return
        self._bar_anim.setDuration(190 if active else 120)
        self._bar_anim.setStartValue(0.0 if active else self._bar_t)
        self._bar_anim.setEndValue(target)
        self._bar_anim.start()

    def set_theme(self, theme):
        self._theme = theme
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        t = self._theme
        checked = self.isChecked()

        _paint_rail_tile(p, self.rect(), t,
                         selected=checked, hover_t=self._hover_t,
                         pressed=self.isDown())

        if self._bar_t > 0.01:
            full_h = max(8, self.height() - 22)
            bar_h = max(2, int(round(full_h * self._bar_t)))
            by = (self.height() - bar_h) // 2
            bar_col = QColor("#f5c84c" if self._preview else "#ffffff") if t.dark else QColor(t.accent)
            p.setRenderHint(QPainter.Antialiasing, False)
            p.fillRect(0, by, 4, bar_h, bar_col)

        draw_pixel_block(p, 12, (self.height() - 26) // 2, 26, preview=self._preview)

        tx = 46
        p.setRenderHint(QPainter.TextAntialiasing, True)
        f_top = ui_font(self.font(), 10, weight=QFont.Weight.DemiBold)
        f_top.setLetterSpacing(QFont.AbsoluteSpacing, 0.2)
        p.setFont(f_top)
        p.setPen(QColor(t.fg if checked else t.sub))
        p.drawText(QRect(tx, 12, self.width() - tx - 6, 15),
                   Qt.AlignLeft | Qt.AlignVCenter, "MINECRAFT:")

        f_bot = ui_font(self.font(), 11, bold=True)
        f_bot.setLetterSpacing(QFont.AbsoluteSpacing, 0.2)
        p.setFont(f_bot)
        p.setPen(_lerp_color(QColor("#d4d2cf" if t.dark else t.fg),
                             QColor(t.fg), 1.0 if checked else self._hover_t))
        p.drawText(QRect(tx, 28, self.width() - tx - 6, 17),
                   Qt.AlignLeft | Qt.AlignVCenter, self._edition_title)


class McRailActionButton(_HoverAnimMixin, QPushButton):
    """Bottom-left rail tile (WHAT'S NEW / SETTINGS) with smooth hover glow."""

    def __init__(self, label: str, glyph: str, theme, parent=None):
        super().__init__(label, parent)
        self._label = label
        self._glyph = glyph
        self._theme = theme
        self._active_page = False
        self._bar_t = 0.0
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setFixedHeight(46)
        self._init_hover_anim(150)

        self._bar_anim = QVariantAnimation(self)
        self._bar_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._bar_anim.valueChanged.connect(self._on_bar_tick)
        self.toggled.connect(self._animate_bar)
        make_instant_press(self)

    def _on_bar_tick(self, value):
        self._bar_t = float(value)
        self.update()

    def _animate_bar(self, active: bool):
        target = 1.0 if active else 0.0
        self._bar_anim.stop()
        if not self.isVisible():
            self._bar_t = target
            self.update()
            return
        self._bar_anim.setDuration(190 if active else 120)
        self._bar_anim.setStartValue(0.0 if active else self._bar_t)
        self._bar_anim.setEndValue(target)
        self._bar_anim.start()

    def set_theme(self, theme):
        self._theme = theme
        self.update()

    def set_active_page(self, active: bool):
        self._active_page = bool(active)
        if self.isChecked() != self._active_page:
            self.setChecked(self._active_page)
        else:
            if self._active_page and self._bar_t < 0.01 and self._bar_anim.state() != QVariantAnimation.Running:
                self._animate_bar(True)
            elif not self._active_page and self._bar_t > 0.01 and self._bar_anim.state() != QVariantAnimation.Running:
                self._animate_bar(False)
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        t = self._theme
        active = self._active_page or self.isChecked()

        _paint_rail_tile(p, self.rect(), t,
                         selected=active, hover_t=self._hover_t,
                         pressed=self.isDown())

        if self._bar_t > 0.01:
            full_h = max(8, self.height() - 18)
            bar_h = max(2, int(round(full_h * self._bar_t)))
            by = (self.height() - bar_h) // 2
            p.setRenderHint(QPainter.Antialiasing, False)
            p.fillRect(0, by, 4, bar_h, QColor(t.fg))

        fg = _lerp_color(QColor("#d4d2cf" if t.dark else t.sub),
                         QColor(t.fg), 1.0 if active else self._hover_t)
        _draw_rail_glyph(p, QRect(12, 0, 24, self.height()), self._glyph, fg)

        p.setRenderHint(QPainter.TextAntialiasing, True)
        f = ui_font(self.font(), 11, bold=True)
        f.setLetterSpacing(QFont.AbsoluteSpacing, 0.4)
        p.setFont(f)
        p.setPen(fg)
        p.drawText(QRect(42, 0, self.width() - 48, self.height()),
                   Qt.AlignLeft | Qt.AlignVCenter, self._label)


class McIconToggleButton(_HoverAnimMixin, QPushButton):
    """Compact square Ore-UI oblique icon button (e.g. Activity Log)."""

    def __init__(self, text: str, glyph: str, theme, parent=None, tip: str = "", flat: bool = False):
        super().__init__(text, parent)
        self._glyph = glyph
        self._theme = theme
        self._flat = flat
        self._open_state = False
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setFixedSize(48, 48)
        self._init_hover_anim(150)
        make_instant_press(self)

    def set_theme(self, theme):
        self._theme = theme
        self.update()

    def set_open_state(self, is_open: bool):
        self._open_state = is_open
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        t = self._theme
        if self._flat:
            _paint_dock_control(p, self.rect(), t,
                                hover_t=self._hover_t,
                                pressed=self.isDown(),
                                active=self._open_state)
            fg = QColor(t.accent).lighter(120) if self._open_state else _lerp_color(
                QColor("#d4d4d4" if t.dark else t.fg), QColor("#ffffff" if t.dark else t.fg), self._hover_t)
            _draw_rail_glyph(p, self.rect().adjusted(0, -1, 0, -1), self._glyph, fg)
            return
        _paint_ore_button(p, self.rect(), t,
                          hover_t=self._hover_t, pressed=self.isDown(),
                          active=self._open_state)
        fg = QColor(t.accent) if self._open_state else _lerp_color(
            QColor(t.sub), QColor(t.fg), self._hover_t)
        _draw_rail_glyph(p, self.rect().adjusted(0, -2, 0, -2), self._glyph, fg)


class McHeaderTab(_HoverAnimMixin, QPushButton):
    """Official-launcher top sub-navigation tab with smooth hover glow and
    center-outward expanding Ore-UI active underline."""

    def __init__(self, text: str, theme, parent=None):
        super().__init__(text, parent)
        self._theme = theme
        self._current = False
        self._bar_t = 0.0
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setFixedHeight(34)
        f = ui_font(self.font(), 14, bold=True)
        self.setFont(f)
        fm_w = self.fontMetrics().horizontalAdvance(text)
        self.setMinimumWidth(fm_w + 16)
        self._init_hover_anim(140)

        self._bar_anim = QVariantAnimation(self)
        self._bar_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._bar_anim.valueChanged.connect(self._on_bar_tick)
        self.toggled.connect(self._animate_bar)
        make_instant_press(self)

    def _on_bar_tick(self, value):
        self._bar_t = float(value)
        self.update()

    def _animate_bar(self, active: bool):
        target = 1.0 if active else 0.0
        self._bar_anim.stop()
        if not self.isVisible():
            self._bar_t = target
            self.update()
            return
        self._bar_anim.setDuration(190 if active else 120)
        self._bar_anim.setStartValue(0.0 if active else self._bar_t)
        self._bar_anim.setEndValue(target)
        self._bar_anim.start()

    def set_theme(self, theme):
        self._theme = theme
        self.update()

    def set_current(self, current: bool):
        self._current = bool(current)
        if self.isChecked() != self._current:
            self.setChecked(self._current)
        else:
            # Ensure initial non-toggled state syncs cleanly
            if self._current and self._bar_t < 0.01 and self._bar_anim.state() != QVariantAnimation.Running:
                self._animate_bar(True)
            elif not self._current and self._bar_t > 0.01 and self._bar_anim.state() != QVariantAnimation.Running:
                self._animate_bar(False)
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        t = self._theme
        active = self._current or self.isChecked()

        if self._hover_t > 0.01:
            _paint_soft_glow(p, self.rect(), self._hover_t,
                             color=QColor(255, 255, 255), max_alpha=20)

        p.setFont(ui_font(self.font(), 14,
                          weight=QFont.Weight.Bold if active else QFont.Weight.Normal))
        idle_col = QColor("#c8c6c2" if t.dark else t.sub)
        p.setPen(_lerp_color(idle_col, QColor(t.fg), 1.0 if active else self._hover_t))
        p.drawText(self.rect().adjusted(0, 0, 0, -4), Qt.AlignCenter, self.text())

        if self._bar_t > 0.01:
            full_w = max(20, self.width() - 12)
            bar_w = max(2, int(round(full_w * self._bar_t)))
            bx = (self.width() - bar_w) // 2
            p.setRenderHint(QPainter.Antialiasing, False)
            p.fillRect(bx, self.height() - 3, bar_w, 3, QColor(t.accent))


class OreTabBar(QTabBar):
    """Pure Ore-UI QTabBar (no Fusion white base-line artifacts) with
    center-outward expanding green active underline."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDrawBase(False)
        self.setExpanding(False)
        self.setUsesScrollButtons(False)
        self.setCursor(Qt.PointingHandCursor)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_Hover, True)
        self._hover_idx = -1
        self._bar_t = 1.0
        self._bar_anim = QVariantAnimation(self)
        self._bar_anim.setDuration(190)
        self._bar_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._bar_anim.valueChanged.connect(self._on_bar_tick)
        self.currentChanged.connect(self._on_tab_changed)

    def tabSizeHint(self, index: int) -> QSize:
        f = ui_font(self.font(), 13, bold=True)
        fm = QFontMetrics(f)
        w = max(64, fm.horizontalAdvance(self.tabText(index)) + 34)
        return QSize(w, 38)

    def _on_bar_tick(self, value):
        self._bar_t = float(value)
        self.update()

    def _on_tab_changed(self, _index: int):
        self._bar_anim.stop()
        if not self.isVisible():
            self._bar_t = 1.0
            self.update()
            return
        self._bar_t = 0.0
        self._bar_anim.setStartValue(0.0)
        self._bar_anim.setEndValue(1.0)
        self._bar_anim.start()

    def mouseMoveEvent(self, event):
        idx = self.tabAt(event.position().toPoint())
        if idx != self._hover_idx:
            self._hover_idx = idx
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        if self._hover_idx != -1:
            self._hover_idx = -1
            self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        theme = _resolve_theme(self)
        fg_col = QColor(getattr(theme, "fg", "#f2f2f2"))
        sub_col = QColor(getattr(theme, "sub", "#a0a0a0"))
        hov_bg = QColor(getattr(theme, "card2", "#2c2c2c"))
        accent = QColor(getattr(theme, "accent", "#3c8527"))

        cur = self.currentIndex()
        f_bold = ui_font(self.font(), 13, bold=True)
        p.setFont(f_bold)

        for i in range(self.count()):
            r = self.tabRect(i)
            if r.isNull() or r.width() <= 0:
                continue
            is_cur = (i == cur)
            is_hov = (i == self._hover_idx)
            if is_hov and not is_cur:
                p.fillRect(r, hov_bg)
            p.setPen(fg_col if (is_cur or is_hov) else sub_col)
            p.drawText(r.adjusted(0, 0, 0, -2), Qt.AlignCenter, self.tabText(i))

        if cur >= 0 and self._bar_t > 0.01:
            rect = self.tabRect(cur)
            if not rect.isNull() and rect.width() > 0:
                bar_w = max(2, int(round(rect.width() * self._bar_t)))
                bx = rect.left() + (rect.width() - bar_w) // 2
                p.setRenderHint(QPainter.Antialiasing, False)
                p.fillRect(bx, rect.bottom() - 2, bar_w, 3, accent)
        p.end()


class OreTabWidget(QTabWidget):
    """Drop-in QTabWidget using OreTabBar for smooth center-outward tab underline animation."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("oreAnim", True)
        self.setTabBar(OreTabBar(self))


class McPlayButton(_HoverAnimMixin, QPushButton):
    """Official Minecraft Launcher pixel-notched PLAY / KILL button.

    Features the signature 3px stepped pixel-notched silhouette, matte Ore
    green face with 4-sided 3D bevel, black outer outline at rest transitioning
    smoothly to crisp white on hover, and bundled Minecraft Default pixel text.
    """

    def __init__(self, text: str, cmd, theme, w: int = 248, h: int = 58, tip: str = ""):
        super().__init__(text)
        self._theme = theme
        if cmd:
            self.clicked.connect(cmd)
        self.setFixedSize(w, h)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setStyleSheet("background: transparent; border: none;")
        self._init_hover_anim(140)

    def set_theme(self, theme):
        self._theme = theme
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)

        is_kill = self.objectName() == "Kill" or "KILL" in self.text().upper()
        ht = self._hover_t if self.isEnabled() else 0.0
        down = self.isDown() and self.isEnabled()

        if not self.isEnabled():
            face = QColor("#4a4a4a")
            hi_top = QColor("#666666")
            hi_left = QColor("#575757")
            sh_right = QColor("#363636")
            lo_bot = QColor("#2a2a2a")
            text_shadow = QColor("#222222")
        elif is_kill:
            face = _lerp_color(QColor("#c2352b"), QColor("#d9493e"), ht)
            hi_top = _lerp_color(QColor("#e55c52"), QColor("#f77970"), ht)
            hi_left = _lerp_color(QColor("#d4463c"), QColor("#e86056"), ht)
            sh_right = _lerp_color(QColor("#99241c"), QColor("#b32e24"), ht)
            lo_bot = _lerp_color(QColor("#781b15"), QColor("#8f221b"), ht)
            text_shadow = QColor("#470e0a")
        else:
            face = _lerp_color(QColor("#3c8527"), QColor("#4ca832"), ht)
            hi_top = _lerp_color(QColor("#63c944"), QColor("#82e660"), ht)
            hi_left = _lerp_color(QColor("#50ad36"), QColor("#64c746"), ht)
            sh_right = _lerp_color(QColor("#2c6b1c"), QColor("#398425"), ht)
            lo_bot = _lerp_color(QColor("#1d4d11"), QColor("#266117"), ht)
            text_shadow = QColor("#15380c")

        if down and self.isEnabled():
            face = face.darker(110)

        w, h = self.width(), self.height()
        u = 3  # Pixel-notched corner & outline unit
        press_shift = 2 if down else 0
        y0 = press_shift
        bh = h - y0

        p.setPen(Qt.NoPen)

        # Stepped pixel-notched outer outline (black at rest -> crisp white on hover)
        outline = _lerp_color(QColor("#0a0a0a"), QColor("#ffffff"), ht)
        if not self.isEnabled():
            outline = QColor("#181818")

        # Outer 4 stepped pixel bars (extreme 3x3 corners stay transparent)
        p.setBrush(outline)
        p.drawRect(u, y0, w - 2 * u, u)               # top bar
        p.drawRect(u, h - u, w - 2 * u, u)            # bottom bar
        p.drawRect(0, y0 + u, u, bh - 2 * u)          # left bar
        p.drawRect(w - u, y0 + u, u, bh - 2 * u)      # right bar

        # Subtle dark 1px hairline outside the white hover border for contrast on bright art
        if ht > 0.15 and self.isEnabled():
            halo = QColor(0, 0, 0, int(150 * ht))
            p.setBrush(halo)
            p.drawRect(u, y0, w - 2 * u, 1)
            p.drawRect(u, h - 1, w - 2 * u, 1)
            p.drawRect(0, y0 + u, 1, bh - 2 * u)
            p.drawRect(w - 1, y0 + u, 1, bh - 2 * u)

        # Interior bevelled green/red face
        ix, iy = u, y0 + u
        iw, ih = w - 2 * u, bh - 2 * u
        bevel_top = 4
        bevel_side = 3
        bevel_bot = 2 if down else 5

        p.setBrush(face)
        p.drawRect(ix, iy, iw, ih)

        # Top & left highlights
        p.setBrush(hi_top)
        p.drawRect(ix, iy, iw, bevel_top)
        p.setBrush(hi_left)
        p.drawRect(ix, iy + bevel_top, bevel_side, max(0, ih - bevel_top - bevel_bot))

        # Right & bottom 3D shadow bevels
        p.setBrush(sh_right)
        p.drawRect(ix + iw - bevel_side, iy + bevel_top, bevel_side,
                   max(0, ih - bevel_top - bevel_bot))
        p.setBrush(lo_bot)
        p.drawRect(ix, iy + ih - bevel_bot, iw, bevel_bot)

        # Crisp label + solid downward pixel shadow (Minecraft pixel TTF for ASCII, bold UI sans for CJK/Cyrillic)
        label = (self.text()
                 .replace("▶", "").replace("■", "").replace("⏹", "")
                 .strip() or self.text())
        if label.isascii():
            f = mc_font(self.font(), 22, bold=True)
            f.setLetterSpacing(QFont.AbsoluteSpacing, 1.8)
        else:
            f = ui_font(self.font(), 19, bold=True)
            f.setLetterSpacing(QFont.AbsoluteSpacing, 0.8)
        p.setFont(f)

        text_rect = QRect(ix, iy + 1, iw, ih - bevel_bot)
        p.setPen(text_shadow)
        p.drawText(text_rect.translated(0, 3), Qt.AlignCenter, label)
        p.setPen(QColor("#ffffff" if self.isEnabled() else "#a8a8a8"))
        p.drawText(text_rect, Qt.AlignCenter, label)


# ======================================================================
# Hero Stage: Official Mojang Cover Art + Voxel Fallback + Pulsing Splash
# ======================================================================

class MinecraftStage(QFrame):
    """Full-bleed Mojang key art (or voxel fallback) with official logo & pulsing splash."""

    splash_clicked = Signal()

    def __init__(self, theme, splash_text: str = "Bedrock on Linux!", parent=None):
        super().__init__(parent)
        self._theme = theme
        self._splash_text = splash_text
        self._bg_cache: Optional[QPixmap] = None
        self._cache_key: Optional[tuple] = None
        self._art_pixmap: Optional[QPixmap] = None
        self._art_cache: Optional[QPixmap] = None
        self._art_cache_key: Optional[tuple] = None
        self._splash_phase: float = 0.0
        self._splash_timer = QTimer(self)
        self._splash_timer.setInterval(33)
        self._splash_timer.timeout.connect(self._tick_splash)

    def set_backdrop_pixmap(self, pixmap: Optional[QPixmap]):
        if pixmap is not None and pixmap.isNull():
            pixmap = None
        if pixmap is self._art_pixmap or (
            pixmap is not None and self._art_pixmap is not None
            and pixmap.cacheKey() == self._art_pixmap.cacheKey()
        ):
            return
        self._art_pixmap = pixmap
        self._art_cache = None
        self._art_cache_key = None
        self.update()

    def _ensure_art_backdrop(self, w: int, h: int) -> Optional[QPixmap]:
        if self._art_pixmap is None or self._art_pixmap.isNull():
            return None
        key = (w, h, self._art_pixmap.cacheKey())
        if self._art_cache is not None and self._art_cache_key == key:
            return self._art_cache

        scaled = self._art_pixmap.scaled(
            max(1, w), max(1, h),
            Qt.KeepAspectRatioByExpanding,
            Qt.SmoothTransformation,
        )
        sx = max(0, (scaled.width() - w) // 2)
        sy = max(0, (scaled.height() - h) // 2)

        pm = QPixmap(max(1, w), max(1, h))
        p = QPainter(pm)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.drawPixmap(0, 0, scaled, sx, sy, w, h)

        top_vig = QLinearGradient(0, 0, 0, 84)
        top_vig.setColorAt(0.0, QColor(12, 12, 12, 120))
        top_vig.setColorAt(0.55, QColor(12, 12, 12, 42))
        top_vig.setColorAt(1.0, QColor(12, 12, 12, 0))
        p.fillRect(0, 0, w, 84, top_vig)

        # Compact bottom seam blend (official launcher keeps key art vivid right down to PlayBar)
        bot_vig = QLinearGradient(0, h - 26, 0, h)
        bot_vig.setColorAt(0.0, QColor(18, 18, 18, 0))
        bot_vig.setColorAt(1.0, QColor(18, 18, 18, 88))
        p.fillRect(0, h - 26, w, 26, bot_vig)
        p.end()

        self._art_cache = pm
        self._art_cache_key = key
        return pm

    def showEvent(self, event):
        super().showEvent(event)
        if not self._splash_timer.isActive():
            self._splash_timer.start()

    def hideEvent(self, event):
        self._splash_timer.stop()
        super().hideEvent(event)

    def _tick_splash(self):
        self._splash_phase = (self._splash_phase + 0.14) % (math.pi * 2.0)
        self.update()

    def set_theme(self, theme):
        self._theme = theme
        self.update()

    def set_splash(self, text: str):
        self._splash_text = text
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.splash_clicked.emit()
        super().mousePressEvent(event)

    def _ensure_backdrop(self, w: int, h: int) -> QPixmap:
        key = (w, h, bool(self._theme.beta), bool(self._theme.dark))
        if self._bg_cache is not None and self._cache_key == key:
            return self._bg_cache

        pm = QPixmap(max(1, w), max(1, h))
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing, False)
        p.setPen(Qt.NoPen)

        beta = self._theme.beta
        sky = QLinearGradient(0, 0, 0, h * 0.78)
        if beta:
            sky.setColorAt(0.00, QColor("#18101a"))
            sky.setColorAt(0.36, QColor("#421d26"))
            sky.setColorAt(0.72, QColor("#8c461e"))
            sky.setColorAt(1.00, QColor("#d98c2b"))
        else:
            sky.setColorAt(0.00, QColor("#0d1729"))
            sky.setColorAt(0.36, QColor("#1b3254"))
            sky.setColorAt(0.70, QColor("#2c5c6e"))
            sky.setColorAt(1.00, QColor("#659467"))
        p.fillRect(0, 0, w, h, sky)

        for i in range(42):
            sx = ((i * 173 + 29) % max(1, w - 16)) + 8
            sy = ((i * 97 + 13) % max(1, int(h * 0.36))) + 6
            sz = 3 if i % 5 == 0 else 2
            alpha = 160 if i % 3 == 0 else 85
            p.setBrush(QColor(255, 248, 225, alpha))
            p.drawRect(sx, sy, sz, sz)

        sun_s = max(40, min(62, h // 7))
        sun_x = int(w * 0.68) - sun_s // 2
        sun_y = int(h * 0.48) - sun_s // 2
        glow_col = QColor(255, 190, 92) if beta else QColor(255, 224, 138)
        for ring, alpha in ((26, 22), (14, 40), (6, 70)):
            c = QColor(glow_col)
            c.setAlpha(alpha)
            p.setBrush(c)
            p.drawRect(sun_x - ring, sun_y - ring, sun_s + ring * 2, sun_s + ring * 2)
        p.setBrush(QColor("#fff3c4" if not beta else "#ffd984"))
        p.drawRect(sun_x, sun_y, sun_s, sun_s)
        p.setBrush(QColor("#ffffff"))
        p.drawRect(sun_x + 6, sun_y + 6, sun_s - 12, sun_s - 12)

        block = 16
        cols = w // block + 2
        far_col = QColor("#381b22" if beta else "#1c364a")
        far_hi = QColor("#4d252c" if beta else "#274961")
        cur_h = 5
        for c in range(cols):
            target = int(abs(c - cols * 0.62) * 0.35) + (2 if (c // 4) % 2 == 0 else 0)
            if c % 2 == 0:
                cur_h += 1 if cur_h < target else (-1 if cur_h > target else 0)
            fh = min(10, max(1, cur_h))
            ry = int(h * 0.68) - fh * (block // 2)
            p.setBrush(far_col)
            p.drawRect(c * block, ry, block, h - ry)
            p.setBrush(far_hi)
            p.drawRect(c * block, ry, block, 3)

        water_y = int(h * 0.72)
        water_grad = QLinearGradient(0, water_y, 0, h)
        water_grad.setColorAt(0.0, QColor("#3d1e19" if beta else "#143447"))
        water_grad.setColorAt(1.0, QColor("#241211" if beta else "#0d2230"))
        p.fillRect(0, water_y, w, h - water_y, water_grad)

        bot_vig = QLinearGradient(0, h - 90, 0, h)
        bot_vig.setColorAt(0.0, QColor(20, 20, 20, 0))
        bot_vig.setColorAt(1.0, QColor(20, 20, 20, 240))
        p.fillRect(0, h - 90, w, 90, bot_vig)

        p.end()
        self._bg_cache = pm
        self._cache_key = key
        return pm

    def paintEvent(self, _event):
        w, h = self.width(), self.height()
        p = QPainter(self)
        art = self._ensure_art_backdrop(w, h)
        p.drawPixmap(0, 0, art if art is not None else self._ensure_backdrop(w, h))

        logo = load_logo_pixmap(preview=self._theme.beta)
        logo_rect = QRect(w // 2 - 200, max(16, int(h * 0.08)), 400, 84)
        if logo is not None:
            target_w = min(int(w * 0.44), 420)
            scaled = logo.scaledToWidth(target_w, Qt.SmoothTransformation)
            lx = (w - scaled.width()) // 2
            ly = max(16, int(h * 0.07))
            logo_rect = QRect(lx, ly, scaled.width(), scaled.height())
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            p.drawPixmap(lx, ly, scaled)

        if self._splash_text:
            p.save()
            pulse = 1.0 + 0.065 * abs(math.sin(self._splash_phase))
            anchor_x = logo_rect.right() - int(logo_rect.width() * 0.08)
            anchor_y = logo_rect.bottom() + 8
            p.translate(anchor_x, anchor_y)
            p.rotate(-14.0)
            p.scale(pulse, pulse)
            sf = mc_font(self.font(), 16, bold=True)
            p.setFont(sf)
            fm = p.fontMetrics()
            tw = fm.horizontalAdvance(self._splash_text)
            tx = -tw // 2
            p.setPen(QColor("#3f3f00"))
            p.drawText(QPoint(tx + 2, 2), self._splash_text)
            p.setPen(QColor("#ffff55"))
            p.drawText(QPoint(tx, 0), self._splash_text)
            p.restore()


# ======================================================================
# Global Ore-UI Loading Components (Image 3-Square Loader & Skeletons)
# ======================================================================

class _SharedAnimClock:
    """Single shared 25fps QTimer driving all visible Ore-UI loaders & skeletons.

    Eliminates per-widget timer storms (e.g. 12+ cards × 30fps = 360 events/s)
    on cold startup while automatically stopping when nothing is visible.
    """

    def __init__(self):
        self._listeners: list = []
        self._timer: Optional[QTimer] = None
        self.block_phase: float = 0.0
        self.shimmer_phase: float = -0.35

    def _ensure_timer(self):
        if self._timer is None:
            self._timer = QTimer()
            self._timer.setInterval(40)
            self._timer.timeout.connect(self._tick)

    def register(self, widget):
        if widget not in self._listeners:
            self._listeners.append(widget)
        self._ensure_timer()
        if not self._timer.isActive():
            self._timer.start()

    def unregister(self, widget):
        try:
            self._listeners.remove(widget)
        except ValueError:
            pass
        if not self._listeners and self._timer is not None and self._timer.isActive():
            self._timer.stop()

    def _tick(self):
        self.block_phase = (self.block_phase + 0.10) % 3.0
        self.shimmer_phase += 0.038
        if self.shimmer_phase > 1.45:
            self.shimmer_phase = -0.35
        alive = []
        for w in list(self._listeners):
            try:
                if w.isVisible():
                    w.update()
                    alive.append(w)
            except RuntimeError:
                pass
        self._listeners = alive
        if not self._listeners and self._timer is not None:
            self._timer.stop()


_ANIM_CLOCK = _SharedAnimClock()


class OreBlockLoader(QWidget):
    """Minecraft Ore-UI 3-square sequential fade loader (e.g. for images).

    Draws three sharp 0px squares side-by-side that pulse/brighten in sequence
    (simulating Minecraft's blocky ``...`` loading indicator). Driven by the
    single shared animation clock while visible.
    """

    def __init__(self, theme=None, block_size: int = 9, gap: int = 6,
                 accent: bool = False, parent=None):
        super().__init__(parent)
        self._theme = theme
        self._block_size = block_size
        self._gap = gap
        self._accent = accent
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        total_w = block_size * 3 + gap * 2 + 4
        total_h = block_size + 4
        self.setFixedSize(total_w, total_h)

    def set_theme(self, theme):
        self._theme = theme
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        _ANIM_CLOCK.register(self)

    def hideEvent(self, event):
        super().hideEvent(event)
        _ANIM_CLOCK.unregister(self)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        dark = getattr(self._theme, "dark", True) if self._theme else True
        dim_col = QColor("#3e3e3e" if dark else "#b4b4b4")
        if self._accent and self._theme is not None:
            lit_col = QColor(self._theme.accent)
        else:
            lit_col = QColor("#e8e8e8" if dark else "#383838")
        border_col = QColor("#0c0c0c" if dark else "#7a7a7a")

        bs = self._block_size
        gap = self._gap
        x0 = (self.width() - (bs * 3 + gap * 2)) // 2
        y0 = (self.height() - bs) // 2
        phase = _ANIM_CLOCK.block_phase

        for i in range(3):
            d = abs(phase - i)
            d = min(d, 3.0 - d)
            raw = max(0.0, 1.0 - d / 1.15)
            t = raw * raw * (3.0 - 2.0 * raw)

            bx = x0 + i * (bs + gap)
            fill = _lerp_color(dim_col, lit_col, t)
            p.fillRect(bx, y0, bs, bs, fill)
            if t > 0.25:
                hi = QColor(255, 255, 255, int(90 * t))
                p.fillRect(bx + 1, y0 + 1, max(1, bs - 2), 1, hi)
            p.setPen(border_col)
            p.setBrush(Qt.NoBrush)
            p.drawRect(bx, y0, bs - 1, bs - 1)


def _paint_ore_shimmer(p: QPainter, rect: QRect, phase: float, dark: bool):
    """Paint a sharp 0px matte Ore-UI shimmer block inside ``rect``."""
    base = QColor("#2a2a2a" if dark else "#d8d8d8")
    peak = QColor("#3a3a3a" if dark else "#ebebeb")
    grad = QLinearGradient(rect.left(), rect.top(), rect.right(), rect.top())
    c0 = max(0.0, min(1.0, phase - 0.28))
    c1 = max(0.0, min(1.0, phase))
    c2 = max(0.0, min(1.0, phase + 0.28))
    grad.setColorAt(0.0, base)
    if c0 > 0.0:
        grad.setColorAt(c0, base)
    grad.setColorAt(c1, peak)
    if c2 < 1.0:
        grad.setColorAt(c2, base)
    grad.setColorAt(1.0, base)
    p.fillRect(rect, grad)


class OreSkeletonCard(QFrame):
    """Pure Ore-UI 0px shimmer skeleton matching ``ContentCard`` for grid loading."""

    def __init__(self, width: int = 236, thumb_height: int = 132,
                 theme=None, parent=None):
        super().__init__(parent)
        self._theme = theme
        self._thumb_h = thumb_height
        self.setObjectName("CardFlat")
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setFixedSize(width, thumb_height + 106)

    def showEvent(self, event):
        super().showEvent(event)
        _ANIM_CLOCK.register(self)

    def hideEvent(self, event):
        super().hideEvent(event)
        _ANIM_CLOCK.unregister(self)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        dark = getattr(self._theme, "dark", True) if self._theme else True
        phase = _ANIM_CLOCK.shimmer_phase
        w = self.width()

        thumb_rect = QRect(1, 1, w - 2, self._thumb_h)
        _paint_ore_shimmer(p, thumb_rect, phase, dark)

        p.fillRect(1, self._thumb_h + 1, w - 2, 1,
                   QColor("#141414" if dark else "#bdbdbd"))

        x = 10
        inner_w = max(40, w - 20)
        y = self._thumb_h + 12
        _paint_ore_shimmer(p, QRect(x, y, int(inner_w * 0.84), 13), phase, dark)
        _paint_ore_shimmer(p, QRect(x, y + 19, int(inner_w * 0.56), 13), phase, dark)
        _paint_ore_shimmer(p, QRect(x, y + 46, int(inner_w * 0.42), 10), phase, dark)
        _paint_ore_shimmer(p, QRect(x, y + 64, int(inner_w * 0.34), 10), phase, dark)


class OreSkeletonRow(QFrame):
    """Ore-UI 0px shimmer skeleton row for vertical lists (Installations, Mods, Library)."""

    def __init__(self, height: int = 58, theme=None, parent=None):
        super().__init__(parent)
        self._theme = theme
        self.setFixedHeight(height)

    def showEvent(self, event):
        super().showEvent(event)
        _ANIM_CLOCK.register(self)

    def hideEvent(self, event):
        super().hideEvent(event)
        _ANIM_CLOCK.unregister(self)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        dark = getattr(self._theme, "dark", True) if self._theme else True
        phase = _ANIM_CLOCK.shimmer_phase
        w, h = self.width(), self.height()

        iy = (h - 32) // 2
        _paint_ore_shimmer(p, QRect(16, iy, 32, 32), phase, dark)

        tx = 60
        max_tw = max(80, w - 260)
        _paint_ore_shimmer(p, QRect(tx, iy + 2, min(220, int(max_tw * 0.6)), 13), phase, dark)
        _paint_ore_shimmer(p, QRect(tx, iy + 20, min(320, int(max_tw * 0.85)), 10), phase, dark)

        if w > 340:
            by = (h - 28) // 2
            _paint_ore_shimmer(p, QRect(w - 168, by, 70, 28), phase, dark)
            _paint_ore_shimmer(p, QRect(w - 88, by, 70, 28), phase, dark)


class OreSkeletonText(QFrame):
    """Ore-UI 0px shimmer skeleton for multi-line description panels."""

    _WIDTH_RATIOS = (0.94, 0.88, 0.96, 0.72, 0.0, 0.90, 0.82, 0.60)

    def __init__(self, theme=None, parent=None):
        super().__init__(parent)
        self._theme = theme
        self.setObjectName("CardFlat")

    def showEvent(self, event):
        super().showEvent(event)
        _ANIM_CLOCK.register(self)

    def hideEvent(self, event):
        super().hideEvent(event)
        _ANIM_CLOCK.unregister(self)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        dark = getattr(self._theme, "dark", True) if self._theme else True
        phase = _ANIM_CLOCK.shimmer_phase
        inner_w = max(60, self.width() - 28)
        y = 14
        for ratio in self._WIDTH_RATIOS:
            if y + 12 > self.height() - 12:
                break
            if ratio > 0.0:
                _paint_ore_shimmer(
                    p, QRect(14, y, int(inner_w * ratio), 11), phase, dark
                )
                y += 20
            else:
                y += 12


class OreAsyncImage(QFrame):
    """Ore-UI 0px async image container with 3-square loader, fade-in & fallback.

    States:
      - ``loading``: matte Ore-UI frame + centered ``OreBlockLoader``
      - ``loaded``: center-cropped 0px pixmap with smooth 180ms opacity fade-in
      - ``fallback``: graceful matte Ore-UI placeholder with initials (never spins forever)
    """

    def __init__(self, width: int, height: int, theme=None, parent=None):
        super().__init__(parent)
        self._theme = theme
        self._state = "loading"
        self._pixmap: Optional[QPixmap] = None
        self._fallback_text = ""
        self._fade = 0.0
        self.setFixedSize(width, height)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

        self._loader = OreBlockLoader(theme=theme, block_size=8, gap=6, parent=self)
        self._center_loader()

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(180)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_fade)

    def _center_loader(self):
        lx = (self.width() - self._loader.width()) // 2
        ly = (self.height() - self._loader.height()) // 2
        self._loader.move(lx, ly)

    def _on_fade(self, val):
        self._fade = float(val)
        self.update()

    def _start_fade(self, animate: bool):
        self._anim.stop()
        if not animate or not self.isVisible():
            self._fade = 1.0
            self.update()
            return
        self._fade = 0.0
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.start()

    def set_theme(self, theme):
        self._theme = theme
        self._loader.set_theme(theme)
        self.update()

    def set_loading(self):
        self._state = "loading"
        self._pixmap = None
        self._anim.stop()
        self._fade = 0.0
        self._center_loader()
        self._loader.show()
        self.update()

    def set_pixmap(self, pixmap: QPixmap, animate: bool = True):
        if pixmap is None or pixmap.isNull():
            self.set_fallback(self._fallback_text, animate=animate)
            return
        was_loaded = (self._state == "loaded" and self._pixmap is not None)
        self._state = "loaded"
        self._pixmap = pixmap
        self._loader.hide()
        self._start_fade(animate and not was_loaded)

    def set_fallback(self, text: str = "", animate: bool = True):
        was_fallback = (self._state == "fallback" and self._fallback_text == text)
        self._state = "fallback"
        self._pixmap = None
        self._fallback_text = text or "?"
        self._loader.hide()
        if was_fallback:
            self._fade = 1.0
            self.update()
        else:
            self._start_fade(animate)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._center_loader()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        dark = getattr(self._theme, "dark", True) if self._theme else True
        w, h = self.width(), self.height()

        # Base matte surface
        bg = QColor("#252525" if dark else "#d4d4d4")
        p.fillRect(0, 0, w, h, bg)

        if self._state == "loaded" and self._pixmap is not None:
            p.save()
            p.setOpacity(max(0.0, min(1.0, self._fade)))
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            p.drawPixmap(0, 0, self._pixmap)
            p.restore()
        elif self._state == "fallback":
            p.save()
            p.setOpacity(max(0.0, min(1.0, self._fade)))
            # Subtle Ore-UI matte block frame for graceful offline/missing-image fallback
            tile = QColor("#2f2f2f" if dark else "#c8c8c8")
            p.fillRect(0, 0, w, h, tile)
            p.fillRect(0, 0, w, 1, QColor("#3f3f3f" if dark else "#e2e2e2"))
            p.fillRect(0, h - 2, w, 2, QColor("#181818" if dark else "#a8a8a8"))
            if self._fallback_text:
                f = ui_font(self.font(), max(16, int(min(w, h) * 0.24)), bold=True)
                p.setFont(f)
                p.setPen(QColor("#8c8c8c" if dark else "#555555"))
                p.drawText(QRect(0, 0, w, h), Qt.AlignCenter, self._fallback_text)
            p.restore()


class _OreTitleCloseButton(_HoverAnimMixin, QPushButton):
    """Sharp 0px Ore-UI window close button with smooth Ore-Red hover fade."""

    def __init__(self, theme, parent=None):
        super().__init__(parent)
        self._theme = theme
        self.setFixedSize(40, 38)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self._init_hover_anim(140)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        ht = self._hover_t
        down = self.isDown()
        if down:
            p.fillRect(self.rect(), QColor("#9e261e"))
        elif ht > 0.01:
            c = QColor("#c2352b")
            c.setAlpha(int(235 * ht))
            p.fillRect(self.rect(), c)

        cx, cy = self.width() // 2, self.height() // 2
        r = 5
        dark = getattr(self._theme, "dark", True)
        base_fg = QColor("#b8b8b8" if dark else "#404040")
        fg = _lerp_color(base_fg, QColor("#ffffff"), 1.0 if down else ht)
        pen = QPen(fg, 1.8)
        p.setPen(pen)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.drawLine(cx - r, cy - r, cx + r, cy + r)
        p.drawLine(cx + r, cy - r, cx - r, cy + r)


class OreDialogTitleBar(QFrame):
    """Custom Ore-UI frameless title bar for secondary dialogs (avoids GNOME white CSD)."""

    close_requested = Signal()

    def __init__(self, title: str, theme, subtitle: str = "",
                 integrated: bool = False, parent=None):
        super().__init__(parent)
        self._theme = theme
        self._integrated = integrated
        self._drag_offset: Optional[QPoint] = None
        self.setFixedHeight(40)

        h = QHBoxLayout(self)
        h.setContentsMargins(20 if integrated else 16, 4 if integrated else 0, 2 if integrated else 0, 0)
        h.setSpacing(10)

        self.title_label = QLabel(title)
        self.title_label.setFont(ui_font(self.font(), 13 if integrated else 12, bold=True))
        self.title_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        h.addWidget(self.title_label, 1)

        self.sub_label = QLabel(subtitle)
        self.sub_label.setObjectName("Muted")
        self.sub_label.setVisible(bool(subtitle))
        h.addWidget(self.sub_label)

        self.close_btn = _OreTitleCloseButton(theme, self)
        self.close_btn.clicked.connect(self.close_requested.emit)
        h.addWidget(self.close_btn)

    def set_title(self, title: str):
        self.title_label.setText(title)

    def set_subtitle(self, subtitle: str):
        self.sub_label.setText(subtitle)
        self.sub_label.setVisible(bool(subtitle))

    def paintEvent(self, _event):
        if self._integrated:
            return
        p = QPainter(self)
        dark = getattr(self._theme, "dark", True)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, QColor("#141414" if dark else "#dcdcdc"))
        p.fillRect(0, 0, w, 1, QColor("#2a2a2a" if dark else "#f5f5f5"))
        p.fillRect(0, h - 1, w, 1, QColor("#080808" if dark else "#a0a0a0"))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            win = self.window()
            wh = win.windowHandle() if win is not None else None
            if wh is not None and wh.startSystemMove():
                event.accept()
                return
            if win is not None:
                self._drag_offset = (
                    event.globalPosition().toPoint() - win.frameGeometry().topLeft()
                )
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and (event.buttons() & Qt.LeftButton):
            win = self.window()
            if win is not None:
                win.move(event.globalPosition().toPoint() - self._drag_offset)
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        super().mouseReleaseEvent(event)


class _OreFadeVeil(QWidget):
    """Lightweight QPainter veil overlay (avoids heavy QGraphicsOpacityEffect)."""

    def __init__(self, parent: QWidget, color: QColor, duration: int = 160):
        super().__init__(parent)
        self._color = QColor(color)
        self._alpha = 1.0
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setGeometry(parent.rect())
        self.raise_()
        self.show()

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(duration)
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._step)
        self._anim.finished.connect(self._done)
        self._anim.start()

    def _step(self, val):
        self._alpha = float(val)
        p = self.parentWidget()
        if p is not None and self.geometry() != p.rect():
            self.setGeometry(p.rect())
        self.update()

    def _done(self):
        self.hide()
        self.setParent(None)
        self.deleteLater()

    def paintEvent(self, _event):
        a = int(max(0.0, min(1.0, self._alpha)) * 255)
        if a <= 0:
            return
        p = QPainter(self)
        c = QColor(self._color)
        c.setAlpha(a)
        p.fillRect(self.rect(), c)


def fade_in_widget(widget: QWidget, duration: int = 160):
    """Smoothly fade a newly populated container in without QGraphicsOpacityEffect stalls."""
    if widget is None or not widget.isVisible() or widget.width() <= 0 or widget.height() <= 0:
        return
    prev = getattr(widget, "_ore_fade_veil", None)
    if prev is not None:
        try:
            prev._anim.stop()
            prev._done()
        except RuntimeError:
            pass
    theme = _resolve_theme(widget)
    dark = getattr(theme, "dark", True) if theme is not None else True
    veil_color = QColor("#1e1e1e" if dark else "#e6e6e6")
    widget._ore_fade_veil = _OreFadeVeil(widget, veil_color, duration=duration)


class OreScrollArea(QScrollArea):
    """Vertical-only QScrollArea whose content width ALWAYS matches viewport width.

    Prevents fixed-width child grids from inflating ``minimumSizeHint().width()``
    and locking a page wide when the window is maximized, switched away in a
    ``QStackedWidget``, and later restored or switched back.
    """

    viewport_resized = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.horizontalScrollBar().setEnabled(False)
        self._last_vw = 0

    def _sync_content_width(self):
        vw = self.viewport().width()
        if vw <= 0:
            return
        w = self.widget()
        if w is not None:
            if w.minimumWidth() != vw or w.maximumWidth() != vw:
                w.setMinimumWidth(vw)
                w.setMaximumWidth(vw)
        if vw != self._last_vw:
            self._last_vw = vw
            self.viewport_resized.emit(vw)

    def setWidget(self, widget):
        super().setWidget(widget)
        self._last_vw = 0
        self._sync_content_width()

    def viewportEvent(self, event):
        res = super().viewportEvent(event)
        if event.type() == QEvent.Resize:
            self._sync_content_width()
        return res

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_content_width()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_content_width()
        QTimer.singleShot(0, self._sync_content_width)


# ======================================================================
# Unified Ore-UI Frameless Dialogs (replaces all Qt default dialogs)
# ======================================================================

def _resolve_theme(parent, theme=None):
    if theme is not None:
        return theme
    w = parent
    while w is not None:
        t = getattr(w, "theme", None)
        if t is not None:
            return t
        w = w.parentWidget() if hasattr(w, "parentWidget") else None
    return None


def _center_dialog_on_parent(dlg: QDialog):
    parent = dlg.parentWidget()
    if parent is not None and parent.isVisible():
        pg = parent.frameGeometry()
        dlg.adjustSize()
        x = pg.x() + (pg.width() - dlg.width()) // 2
        y = pg.y() + (pg.height() - dlg.height()) // 2
        dlg.move(max(0, x), max(0, y))


def wrap_ore_dialog(
    dlg: QDialog, title: str, theme=None, subtitle: str = "",
) -> tuple[QFrame, OreDialogTitleBar, QVBoxLayout]:
    """Configure ``dlg`` as a frameless Ore-UI window with a custom title bar.

    Returns ``(outer_frame, title_bar, content_layout)`` so callers simply add
    their widgets into ``content_layout``.
    """
    t = _resolve_theme(dlg.parentWidget(), theme)
    dlg.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
    dlg.setWindowTitle(title)
    if t is not None and hasattr(t, "qss"):
        dlg.setStyleSheet(t.qss())

    root = QVBoxLayout(dlg)
    root.setContentsMargins(0, 0, 0, 0)
    root.setSpacing(0)

    frame = QFrame(dlg)
    frame.setObjectName("OreDialogFrame")
    root.addWidget(frame)

    shell = QVBoxLayout(frame)
    shell.setContentsMargins(0, 0, 0, 0)
    shell.setSpacing(0)

    title_bar = OreDialogTitleBar(title, t, subtitle=subtitle, parent=frame)
    title_bar.close_requested.connect(dlg.reject)
    shell.addWidget(title_bar)

    body = QWidget(frame)
    body_lay = QVBoxLayout(body)
    body_lay.setContentsMargins(24, 18, 24, 18)
    body_lay.setSpacing(12)
    shell.addWidget(body, 1)
    return frame, title_bar, body_lay


def make_ore_status_icon(icon_type, size: int = 44) -> QPixmap:
    """Render a crisp 16x16 pixel-art Minecraft Ore-UI status block icon."""
    # (face, top_hi, bot_skirt, glyph_color, 16x16 pixel glyph coords)
    palettes = {
        QMessageBox.Information: (
            "#3c8527", "#5cb840", "#1d4d11", "#ffffff",
            # Crisp pixel "i"
            [(7, 3), (8, 3), (7, 4), (8, 4),
             (7, 6), (8, 6), (7, 7), (8, 7), (7, 8), (8, 8),
             (7, 9), (8, 9), (7, 10), (8, 10), (6, 11), (7, 11), (8, 11), (9, 11)],
        ),
        QMessageBox.Warning: (
            "#e3a832", "#f8cc5c", "#96630d", "#18140c",
            # Crisp pixel "!"
            [(7, 3), (8, 3), (7, 4), (8, 4), (7, 5), (8, 5),
             (7, 6), (8, 6), (7, 7), (8, 7), (7, 8), (8, 8),
             (7, 10), (8, 10), (7, 11), (8, 11)],
        ),
        QMessageBox.Critical: (
            "#c2352b", "#e35b52", "#751a14", "#ffffff",
            # Crisp pixel "X"
            [(4, 4), (5, 4), (10, 4), (11, 4),
             (5, 5), (6, 5), (9, 5), (10, 5),
             (6, 6), (7, 6), (8, 6), (9, 6),
             (7, 7), (8, 7),
             (6, 8), (7, 8), (8, 8), (9, 8),
             (5, 9), (6, 9), (9, 9), (10, 9),
             (4, 10), (5, 10), (10, 10), (11, 10)],
        ),
        QMessageBox.Question: (
            "#3b78c2", "#629ee6", "#1f4575", "#ffffff",
            # Crisp pixel "?"
            [(6, 3), (7, 3), (8, 3), (9, 3),
             (5, 4), (6, 4), (9, 4), (10, 4),
             (9, 5), (10, 5),
             (8, 6), (9, 6),
             (7, 7), (8, 7),
             (7, 8), (8, 8),
             (7, 10), (8, 10), (7, 11), (8, 11)],
        ),
    }
    face, hi, lo, glyph_col, pixels = palettes.get(
        icon_type, palettes[QMessageBox.Information]
    )

    grid = QPixmap(16, 16)
    grid.fill(Qt.transparent)
    p = QPainter(grid)
    p.setRenderHint(QPainter.Antialiasing, False)

    # Outer 1px crisp dark border
    p.fillRect(0, 0, 16, 16, QColor("#101010"))
    # Matte block face
    p.fillRect(1, 1, 14, 14, QColor(face))
    # Subtle top bevel + left edge highlight
    p.fillRect(1, 1, 14, 1, QColor(hi))
    p.fillRect(1, 2, 1, 11, QColor(255, 255, 255, 45))
    # Signature Ore-UI thicker 2px bottom 3D skirt
    p.fillRect(1, 13, 14, 2, QColor(lo))
    p.fillRect(14, 2, 1, 11, QColor(0, 0, 0, 55))

    # Crisp pixel-art glyph with subtle 1px drop shadow
    shadow = QColor(0, 0, 0, 90) if glyph_col == "#ffffff" else QColor(255, 255, 255, 70)
    gc = QColor(glyph_col)
    for gx, gy in pixels:
        if gy + 1 < 13:
            p.fillRect(gx, gy + 1, 1, 1, shadow)
    for gx, gy in pixels:
        p.fillRect(gx, gy, 1, 1, gc)
    p.end()
    return grid.scaled(size, size, Qt.KeepAspectRatio, Qt.FastTransformation)


class OreMessageBox(QDialog):
    """Flat, 0px Ore-UI message/confirm dialog with Minecraft pixel status icons."""

    _STD_META = (
        (QMessageBox.Ok, "OK", QMessageBox.AcceptRole),
        (QMessageBox.Yes, "Yes", QMessageBox.AcceptRole),
        (QMessageBox.No, "No", QMessageBox.RejectRole),
        (QMessageBox.Cancel, "Cancel", QMessageBox.RejectRole),
        (QMessageBox.Close, "Close", QMessageBox.RejectRole),
    )

    _KIND_LABELS = {
        QMessageBox.Information: "NOTICE",
        QMessageBox.Warning: "WARNING",
        QMessageBox.Critical: "ERROR",
        QMessageBox.Question: "CONFIRM",
    }

    def __init__(self, parent=None, icon=QMessageBox.NoIcon, title="", text="",
                 theme=None):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self._theme = _resolve_theme(parent, theme)
        self._icon = icon
        self._clicked_btn: Optional[QPushButton] = None
        self._btn_std: dict[QPushButton, int] = {}
        self._std_btns: dict[int, QPushButton] = {}
        self._checkbox = None
        self._result_code = QMessageBox.Cancel

        self.setModal(True)
        self.setMinimumWidth(440)
        self.setMaximumWidth(580)
        if self._theme is not None and hasattr(self._theme, "qss"):
            self.setStyleSheet(self._theme.qss())

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        frame = QFrame(self)
        frame.setObjectName("OreDialogFrame")
        root.addWidget(frame)

        shell = QVBoxLayout(frame)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        # Integrated seamless title strip (same unified matte surface, still draggable)
        self.title_bar = OreDialogTitleBar(
            title or tr("Notice"), self._theme, integrated=True, parent=frame
        )
        self.title_bar.close_requested.connect(self._on_close_x)
        shell.addWidget(self.title_bar)

        # Unified body with 44x44 pixel-art Minecraft Ore-UI status block icon
        body_row = QHBoxLayout()
        body_row.setContentsMargins(22, 12, 24, 18)
        body_row.setSpacing(18)

        self._icon_lbl = QLabel(frame)
        self._icon_lbl.setFixedSize(44, 44)
        body_row.addWidget(self._icon_lbl, 0, Qt.AlignTop)

        self._body_col = QVBoxLayout()
        self._body_col.setContentsMargins(0, 0, 0, 0)
        self._body_col.setSpacing(6)

        self._kind_lbl = QLabel("")
        self._kind_lbl.setObjectName("SectionTitle")
        self._body_col.addWidget(self._kind_lbl)

        self._text_lbl = QLabel(text)
        self._text_lbl.setWordWrap(True)
        self._text_lbl.setTextFormat(Qt.PlainText)
        self._text_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._text_lbl.setStyleSheet("font-size: 13px; line-height: 1.45;")
        self._body_col.addWidget(self._text_lbl)

        self._info_lbl = QLabel("")
        self._info_lbl.setObjectName("Sub")
        self._info_lbl.setWordWrap(True)
        self._info_lbl.setTextFormat(Qt.PlainText)
        self._info_lbl.hide()
        self._body_col.addWidget(self._info_lbl)

        body_row.addLayout(self._body_col, 1)
        shell.addLayout(body_row, 1)

        # Seamless bottom button row on the exact same unified surface
        self._btn_row = QHBoxLayout()
        self._btn_row.setContentsMargins(22, 2, 22, 18)
        self._btn_row.setSpacing(10)
        self._btn_row.addStretch(1)
        shell.addLayout(self._btn_row)

        self._apply_tone()
        if title:
            self.setWindowTitle(title)

    def _apply_tone(self):
        t = self._theme
        green = getattr(t, "green", "#3c8527")
        gold = getattr(t, "gold", "#e3a832")
        red = getattr(t, "red", "#c2352b")
        blue = getattr(t, "blue", "#4a90d9")
        has_icon = self._icon in self._KIND_LABELS
        self._icon_lbl.setVisible(has_icon)
        self._kind_lbl.setVisible(has_icon)
        if has_icon:
            self._icon_lbl.setPixmap(make_ore_status_icon(self._icon, 44))
            color = {
                QMessageBox.Information: green,
                QMessageBox.Warning: gold,
                QMessageBox.Critical: red,
                QMessageBox.Question: blue,
            }.get(self._icon, getattr(t, "sub", "#b0b0b0"))
            self._kind_lbl.setText(tr(self._KIND_LABELS[self._icon]))
            self._kind_lbl.setStyleSheet(
                f"color: {color}; font-size: 11px; font-weight: 700; letter-spacing: 0.8px;"
            )

    def setIcon(self, icon):
        self._icon = icon
        self._apply_tone()

    def setWindowTitle(self, title):
        super().setWindowTitle(title)
        if hasattr(self, "title_bar"):
            self.title_bar.set_title(title)

    def setText(self, text):
        self._text_lbl.setText(str(text))

    def setInformativeText(self, text):
        self._info_lbl.setText(str(text))
        self._info_lbl.setVisible(bool(str(text).strip()))

    def setCheckBox(self, cb):
        if self._checkbox is not None:
            self._body_col.removeWidget(self._checkbox)
            self._checkbox.setParent(None)
        self._checkbox = cb
        if cb is not None:
            self._body_col.addWidget(cb)

    def checkBox(self):
        return self._checkbox

    def _role_kind(self, role):
        if role in (QMessageBox.AcceptRole, QMessageBox.YesRole):
            return "Primary"
        if role == QMessageBox.DestructiveRole:
            return "Danger"
        return "Ghost"

    def _make_btn(self, label: str, role, std_code=None) -> QPushButton:
        b = QPushButton(label)
        b.setObjectName(self._role_kind(role))
        b.setCursor(Qt.PointingHandCursor)
        b.setFixedHeight(32)
        b.setMinimumWidth(84)
        b.setStyleSheet("padding: 0px 14px;")
        if std_code is not None:
            self._btn_std[b] = std_code
            self._std_btns[std_code] = b
        b.clicked.connect(lambda _=False, btn=b, r=role: self._on_btn(btn, r))
        self._btn_row.addWidget(b)
        return b

    def addButton(self, text_or_std, role=None) -> QPushButton:
        if isinstance(text_or_std, QMessageBox.StandardButton) or isinstance(text_or_std, int):
            for std, label, std_role in self._STD_META:
                if text_or_std == std:
                    return self._make_btn(label, role or std_role, std_code=std)
            return self._make_btn("OK", role or QMessageBox.AcceptRole, std_code=int(text_or_std))
        return self._make_btn(str(text_or_std), role or QMessageBox.ActionRole)

    def setStandardButtons(self, buttons):
        # Clear existing buttons (keep leading stretch at index 0)
        while self._btn_row.count() > 1:
            it = self._btn_row.takeAt(1)
            if it.widget() is not None:
                it.widget().setParent(None)
                it.widget().deleteLater()
        self._btn_std.clear()
        self._std_btns.clear()
        # Reject/Cancel on left, Primary/Accept on right (Ore-UI convention)
        ordered = (
            (QMessageBox.Cancel, tr("Cancel"), QMessageBox.RejectRole),
            (QMessageBox.No, tr("No"), QMessageBox.RejectRole),
            (QMessageBox.Close, tr("Close"), QMessageBox.RejectRole),
            (QMessageBox.Yes, tr("Yes"), QMessageBox.AcceptRole),
            (QMessageBox.Ok, tr("OK"), QMessageBox.AcceptRole),
        )
        for std, label, role in ordered:
            if buttons & std:
                self._make_btn(label, role, std_code=std)

    def setDefaultButton(self, button):
        if isinstance(button, QPushButton):
            button.setDefault(True)
            button.setFocus()
        elif button in self._std_btns:
            b = self._std_btns[button]
            b.setDefault(True)
            b.setFocus()

    def clickedButton(self):
        return self._clicked_btn

    def _on_btn(self, b: QPushButton, role):
        self._clicked_btn = b
        if b in self._btn_std:
            self._result_code = self._btn_std[b]
        elif role in (QMessageBox.AcceptRole, QMessageBox.YesRole):
            self._result_code = QMessageBox.Yes
        elif role == QMessageBox.DestructiveRole:
            self._result_code = QMessageBox.Ok
        else:
            self._result_code = QMessageBox.Cancel
        self.done(int(self._result_code))

    def _on_close_x(self):
        self._clicked_btn = None
        self._result_code = QMessageBox.Cancel
        self.done(int(QMessageBox.Cancel))

    def exec(self):
        if self._btn_row.count() <= 1:
            self.setStandardButtons(QMessageBox.Ok)
            self.setDefaultButton(QMessageBox.Ok)
        _center_dialog_on_parent(self)
        super().exec()
        return self._result_code

    @classmethod
    def information(cls, parent, title, text, buttons=QMessageBox.Ok, default=QMessageBox.Ok):
        box = cls(parent, QMessageBox.Information, title, text)
        box.setStandardButtons(buttons)
        box.setDefaultButton(default)
        return box.exec()

    @classmethod
    def warning(cls, parent, title, text, buttons=QMessageBox.Ok, default=QMessageBox.Ok):
        box = cls(parent, QMessageBox.Warning, title, text)
        box.setStandardButtons(buttons)
        box.setDefaultButton(default)
        return box.exec()

    @classmethod
    def critical(cls, parent, title, text, buttons=QMessageBox.Ok, default=QMessageBox.Ok):
        box = cls(parent, QMessageBox.Critical, title, text)
        box.setStandardButtons(buttons)
        box.setDefaultButton(default)
        return box.exec()

    @classmethod
    def question(cls, parent, title, text,
                 buttons=QMessageBox.Yes | QMessageBox.No,
                 default=QMessageBox.No):
        box = cls(parent, QMessageBox.Question, title, text)
        box.setStandardButtons(buttons)
        box.setDefaultButton(default)
        return box.exec()


class OreInputDialog(QDialog):
    """Unified, 0px Ore-UI input/picker dialog replacing Qt's QInputDialog."""

    def __init__(self, parent, title: str, label: str, *, text: str = "",
                 items=None, current: int = 0, editable: bool = False):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self._theme = _resolve_theme(parent)
        self.setModal(True)
        self.setWindowTitle(title)
        self.setMinimumWidth(420)
        self.setMaximumWidth(540)
        if self._theme is not None and hasattr(self._theme, "qss"):
            self.setStyleSheet(self._theme.qss())

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        frame = QFrame(self)
        frame.setObjectName("OreDialogFrame")
        root.addWidget(frame)

        shell = QVBoxLayout(frame)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        tb = OreDialogTitleBar(title, self._theme, integrated=True, parent=frame)
        tb.close_requested.connect(self.reject)
        shell.addWidget(tb)

        body = QVBoxLayout()
        body.setContentsMargins(22, 10, 22, 18)
        body.setSpacing(12)

        lbl = QLabel(label)
        lbl.setWordWrap(True)
        body.addWidget(lbl)

        self._combo: Optional[QComboBox] = None
        self._edit: Optional[QLineEdit] = None
        if items is not None:
            self._combo = QComboBox()
            self._combo.setEditable(editable)
            self._combo.setFixedHeight(36)
            for it in items:
                self._combo.addItem(str(it))
            if 0 <= current < len(items):
                self._combo.setCurrentIndex(current)
            body.addWidget(self._combo)
        else:
            self._edit = QLineEdit(text)
            self._edit.setFixedHeight(36)
            self._edit.returnPressed.connect(self.accept)
            body.addWidget(self._edit)

        fl = QHBoxLayout()
        fl.setContentsMargins(0, 6, 0, 0)
        fl.setSpacing(10)
        fl.addStretch(1)
        cancel_b = QPushButton(tr("Cancel"))
        cancel_b.setObjectName("Ghost")
        cancel_b.setCursor(Qt.PointingHandCursor)
        cancel_b.setFixedSize(88, 32)
        cancel_b.setStyleSheet("padding: 0px 14px;")
        cancel_b.clicked.connect(self.reject)
        fl.addWidget(cancel_b)
        ok_b = QPushButton(tr("OK"))
        ok_b.setObjectName("Primary")
        ok_b.setCursor(Qt.PointingHandCursor)
        ok_b.setFixedSize(88, 32)
        ok_b.setStyleSheet("padding: 0px 14px;")
        ok_b.setDefault(True)
        ok_b.clicked.connect(self.accept)
        fl.addWidget(ok_b)
        body.addLayout(fl)
        shell.addLayout(body)

    def showEvent(self, event):
        super().showEvent(event)
        _center_dialog_on_parent(self)
        if self._edit is not None:
            self._edit.setFocus()
            self._edit.selectAll()
        elif self._combo is not None:
            self._combo.setFocus()

    @classmethod
    def getText(cls, parent, title: str, label: str, text: str = "") -> tuple[str, bool]:
        dlg = cls(parent, title, label, text=text)
        ok = dlg.exec() == QDialog.Accepted
        return (dlg._edit.text() if dlg._edit is not None else "", ok)

    @classmethod
    def getItem(cls, parent, title: str, label: str, items, current: int = 0,
                editable: bool = False) -> tuple[str, bool]:
        dlg = cls(parent, title, label, items=list(items), current=current,
                  editable=editable)
        ok = dlg.exec() == QDialog.Accepted
        return (dlg._combo.currentText() if dlg._combo is not None else "", ok)


class OreHelpBadge(_HoverAnimMixin, QWidget):
    """Square 0px Ore-UI '?' tile that displays a rich wrapped tooltip on hover."""

    def __init__(self, tip: str, theme=None, title: str = "", parent=None):
        super().__init__(parent)
        self._theme = theme
        self._tip_text = tip
        self._title = title
        self._tip_html = self._format_html(tip, title)
        self.setFixedSize(18, 18)
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.WhatsThisCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setToolTip(self._tip_html)
        self._init_hover_anim(150)

        self._tip_timer = QTimer(self)
        self._tip_timer.setSingleShot(True)
        self._tip_timer.setInterval(100)
        self._tip_timer.timeout.connect(self._show_tip)

    @staticmethod
    def _format_html(tip: str, title: str = "") -> str:
        body = html.escape(str(tip or "")).replace("\n", "<br>")
        if title:
            return (
                f"<p style='margin:0 0 6px 0;'><b>{html.escape(title)}</b></p>"
                f"<p style='margin:0; color:#cfcfcf;'>{body}</p>"
            )
        return f"<p style='margin:0;'>{body}</p>"

    def set_theme(self, theme):
        self._theme = theme
        self.update()

    def _show_tip(self):
        if self.underMouse():
            pos = self.mapToGlobal(QPoint(self.width() // 2, self.height() + 2))
            QToolTip.showText(pos, self._tip_html, self, self.rect(), 15000)

    def enterEvent(self, event):
        super().enterEvent(event)
        self._tip_timer.start()

    def leaveEvent(self, event):
        self._tip_timer.stop()
        QToolTip.hideText()
        super().leaveEvent(event)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        w, h = self.width(), self.height()
        dark = getattr(self._theme, "dark", True)
        accent = QColor(getattr(self._theme, "accent", "#3c8527"))
        ht = self._hover_t

        # 1px crisp dark outer border (0px corners)
        outer = QColor("#0a0a0a" if dark else "#7a7a7a")
        p.fillRect(0, 0, w, h, outer)

        # Matte Ore-UI stone face with smooth hover tonal lift
        base_face = QColor("#2e2e2e" if dark else "#dcdcdc")
        hov_face = QColor("#3e3e3e" if dark else "#ebebeb")
        face = _lerp_color(base_face, hov_face, ht)
        p.fillRect(1, 1, w - 2, h - 2, face)

        # 1px inner top highlight (tints subtly toward accent on hover)
        top_hi = _lerp_color(QColor("#484848" if dark else "#f5f5f5"), accent, ht * 0.65)
        p.fillRect(1, 1, w - 2, 1, top_hi)

        # 2px bottom 3D skirt
        skirt = QColor("#161616" if dark else "#9c9c9c")
        p.fillRect(1, h - 3, w - 2, 2, skirt)

        # Crisp centered '?' glyph
        fg = _lerp_color(
            QColor("#b8b8b8" if dark else "#3c3c3c"),
            QColor("#ffffff" if dark else "#111111"),
            ht,
        )
        p.setPen(fg)
        p.setFont(ui_font(self.font(), 11, bold=True))
        p.drawText(QRect(1, 0, w - 2, h - 2), Qt.AlignCenter, "?")
        p.end()
