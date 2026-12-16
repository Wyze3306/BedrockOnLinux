"""bol.gui_cover — Ore-UI custom launcher cover crop & fill-scale dialog.

Measures against the launcher's canonical hero cover frame (1040 x 352 px):
- Images smaller than the target on either axis enter auto fill-scale mode
  (proportional cover scaling with drag-to-pan and zoom fine-tuning).
- Images equal to or larger than the target on both axes enter interactive
  manual crop mode (aspect-locked 1040:352 box with drag, corner resize
  handles, wheel/slider scale, and live output readout).
"""
# SPDX-License-Identifier: MIT

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QWidget,
)

from .artwork import HERO_COVER_HEIGHT, HERO_COVER_WIDTH
from .i18n import tr
from .mc_style import OreMessageBox, wrap_ore_dialog
from .navigation import TabShowsFocus


def image_file_filter() -> str:
    """The file picker's filter, in the player's language."""
    return (tr("Pictures") + " (*.png *.jpg *.jpeg *.webp *.bmp);;"
            + tr("All files") + " (*)")


def save_cover_image(image: QImage, dest: Path) -> None:
    """Atomically write ``image`` as PNG to ``dest``."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f"{dest.name}.{os.getpid()}.tmp")
    if not image.save(str(tmp), "PNG"):
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise OSError(f"Failed to save cover image to {dest}")
    tmp.replace(dest)


class _CoverEditorCanvas(QWidget):
    """Interactive Ore-UI crop / fill-scale darkroom canvas."""

    changed = Signal()

    _HANDLE_R = 6  # half-size of 12x12 sharp square corner handles

    def __init__(
        self,
        image: QImage,
        target_w: int,
        target_h: int,
        accent: str = "#3c8527",
        parent=None,
    ):
        super().__init__(parent)
        self.setMinimumSize(640, 340)
        self.setMouseTracking(True)
        self._target_w = max(1, int(target_w))
        self._target_h = max(1, int(target_h))
        self._aspect = self._target_w / self._target_h
        self._accent = QColor(accent)

        self._image = QImage()
        self._pixmap = QPixmap()
        self._mode = "crop"  # "crop" or "fill"

        # Manual crop state (in source image pixel coordinates)
        self._crop = QRectF()
        self._min_crop_w = float(self._target_w)
        self._max_crop_w = float(self._target_w)

        # Auto fill-scale state (normalized pan in [-1, 1] along overflow axes)
        self._fill_zoom = 1.0
        self._fill_pan_x = 0.0  # in target-pixel offset from center
        self._fill_pan_y = 0.0

        # Active drag tracking
        self._drag_kind: Optional[str] = None
        self._drag_start = QPointF()
        self._drag_orig_crop = QRectF()
        self._drag_orig_pan = (0.0, 0.0)

        self.set_image(image)

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def source_size(self) -> tuple[int, int]:
        return (self._image.width(), self._image.height())

    def set_image(self, image: QImage):
        self._image = image.convertToFormat(QImage.Format_ARGB32)
        self._pixmap = QPixmap.fromImage(self._image)
        iw, ih = self._image.width(), self._image.height()
        self._drag_kind = None

        if iw < self._target_w or ih < self._target_h:
            self._mode = "fill"
            self._fill_zoom = 1.0
            self._fill_pan_x = 0.0
            self._fill_pan_y = 0.0
        else:
            self._mode = "crop"
            self._min_crop_w = float(self._target_w)
            if (iw / ih) >= self._aspect:
                self._max_crop_w = min(float(iw), float(ih) * self._aspect)
            else:
                self._max_crop_w = float(iw)
            self._max_crop_w = max(self._min_crop_w, self._max_crop_w)
            self.reset_max_crop()
            return

        self.update()
        self.changed.emit()

    # --------------------------------------------------------- crop helpers
    def reset_max_crop(self):
        if self._mode != "crop":
            self._fill_zoom = 1.0
            self._fill_pan_x = 0.0
            self._fill_pan_y = 0.0
            self.update()
            self.changed.emit()
            return
        w = self._max_crop_w
        h = w / self._aspect
        cx = (self._image.width() - w) * 0.5
        cy = (self._image.height() - h) * 0.5
        self._crop = QRectF(cx, cy, w, h)
        self._clamp_crop()
        self.update()
        self.changed.emit()

    def snap_native_crop(self):
        if self._mode != "crop":
            return
        w = self._min_crop_w
        h = w / self._aspect
        center = self._crop.center() if not self._crop.isNull() else QPointF(
            self._image.width() * 0.5, self._image.height() * 0.5
        )
        self._crop = QRectF(center.x() - w * 0.5, center.y() - h * 0.5, w, h)
        self._clamp_crop()
        self.update()
        self.changed.emit()

    def set_slider_ratio(self, ratio: float):
        """Set scale slider in [0.0, 1.0].

        - In crop mode: 0.0 = native target size (tightest crop), 1.0 = max fit.
        - In fill mode: 0.0 = 100% cover fill, 1.0 = 220% zoom.
        """
        r = max(0.0, min(1.0, float(ratio)))
        if self._mode == "fill":
            self._fill_zoom = 1.0 + r * 1.2
            self._clamp_fill_pan()
            self.update()
            self.changed.emit()
            return
        w = self._min_crop_w + r * (self._max_crop_w - self._min_crop_w)
        h = w / self._aspect
        c = self._crop.center()
        self._crop = QRectF(c.x() - w * 0.5, c.y() - h * 0.5, w, h)
        self._clamp_crop()
        self.update()
        self.changed.emit()

    def slider_ratio(self) -> float:
        if self._mode == "fill":
            return max(0.0, min(1.0, (self._fill_zoom - 1.0) / 1.2))
        span = self._max_crop_w - self._min_crop_w
        if span <= 1e-3:
            return 1.0
        return max(0.0, min(1.0, (self._crop.width() - self._min_crop_w) / span))

    def selection_info(self) -> tuple[int, int, int, int]:
        """Return ``(sel_w, sel_h, out_w, out_h)``."""
        if self._mode == "fill":
            return (
                self._image.width(),
                self._image.height(),
                self._target_w,
                self._target_h,
            )
        sw = max(self._target_w, int(round(self._crop.width())))
        sh = max(self._target_h, int(round(self._crop.height())))
        # Keep up to 2x HiDPI resolution while matching exact target aspect ratio
        out_w = min(sw, self._target_w * 2)
        out_h = max(self._target_h, int(round(out_w / self._aspect)))
        return (sw, sh, out_w, out_h)

    def _clamp_crop(self):
        iw = float(self._image.width())
        ih = float(self._image.height())
        w = max(self._min_crop_w, min(self._max_crop_w, self._crop.width()))
        h = w / self._aspect
        if h > ih:
            h = ih
            w = h * self._aspect
        if w > iw:
            w = iw
            h = w / self._aspect
        x = max(0.0, min(iw - w, self._crop.x()))
        y = max(0.0, min(ih - h, self._crop.y()))
        self._crop = QRectF(x, y, w, h)

    def _fill_scaled_dims(self) -> tuple[float, float]:
        iw = max(1.0, float(self._image.width()))
        ih = max(1.0, float(self._image.height()))
        base = max(self._target_w / iw, self._target_h / ih)
        s = base * self._fill_zoom
        return (iw * s, ih * s)

    def _clamp_fill_pan(self):
        sw, sh = self._fill_scaled_dims()
        max_dx = max(0.0, (sw - self._target_w) * 0.5)
        max_dy = max(0.0, (sh - self._target_h) * 0.5)
        self._fill_pan_x = max(-max_dx, min(max_dx, self._fill_pan_x))
        self._fill_pan_y = max(-max_dy, min(max_dy, self._fill_pan_y))

    # ---------------------------------------------------- viewport mapping
    def _display_image_rect(self) -> QRectF:
        """Where the full source image sits inside the widget (crop mode)."""
        pad = 16.0
        avail_w = max(40.0, self.width() - pad * 2)
        avail_h = max(40.0, self.height() - pad * 2)
        iw = max(1.0, float(self._image.width()))
        ih = max(1.0, float(self._image.height()))
        scale = min(avail_w / iw, avail_h / ih)
        dw = iw * scale
        dh = ih * scale
        return QRectF((self.width() - dw) * 0.5, (self.height() - dh) * 0.5, dw, dh)

    def _display_fill_frame(self) -> QRectF:
        """Where the target 1040:352 preview frame sits inside the widget (fill mode)."""
        pad = 22.0
        avail_w = max(40.0, self.width() - pad * 2)
        avail_h = max(40.0, self.height() - pad * 2)
        scale = min(avail_w / self._target_w, avail_h / self._target_h)
        fw = self._target_w * scale
        fh = self._target_h * scale
        return QRectF((self.width() - fw) * 0.5, (self.height() - fh) * 0.5, fw, fh)

    def _crop_to_widget(self) -> QRectF:
        ir = self._display_image_rect()
        sx = ir.width() / max(1.0, float(self._image.width()))
        sy = ir.height() / max(1.0, float(self._image.height()))
        return QRectF(
            ir.left() + self._crop.x() * sx,
            ir.top() + self._crop.y() * sy,
            self._crop.width() * sx,
            self._crop.height() * sy,
        )

    def _handle_rects(self, wr: QRectF) -> dict[str, QRectF]:
        r = self._HANDLE_R
        return {
            "tl": QRectF(wr.left() - r, wr.top() - r, r * 2, r * 2),
            "tr": QRectF(wr.right() - r, wr.top() - r, r * 2, r * 2),
            "bl": QRectF(wr.left() - r, wr.bottom() - r, r * 2, r * 2),
            "br": QRectF(wr.right() - r, wr.bottom() - r, r * 2, r * 2),
        }

    def _hit_test(self, pos: QPointF) -> Optional[str]:
        if self._mode == "fill":
            return "pan" if self._display_fill_frame().contains(pos) else None
        wr = self._crop_to_widget()
        for name, hr in self._handle_rects(wr).items():
            if hr.adjusted(-4, -4, 4, 4).contains(pos):
                return name
        if wr.contains(pos):
            return "move"
        return None

    # ------------------------------------------------------------ painting
    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.fillRect(self.rect(), QColor("#121212"))

        if self._pixmap.isNull():
            p.end()
            return

        if self._mode == "fill":
            self._paint_fill_mode(p)
        else:
            self._paint_crop_mode(p)

        # Crisp 1px Ore-UI outer frame
        p.setRenderHint(QPainter.Antialiasing, False)
        p.setPen(QColor("#0a0a0a"))
        p.setBrush(Qt.NoBrush)
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        p.end()

    def _paint_fill_mode(self, p: QPainter):
        frame = self._display_fill_frame()
        self._clamp_fill_pan()
        sw, sh = self._fill_scaled_dims()
        fscale = frame.width() / self._target_w

        draw_w = sw * fscale
        draw_h = sh * fscale
        dx = frame.center().x() - draw_w * 0.5 + self._fill_pan_x * fscale
        dy = frame.center().y() - draw_h * 0.5 + self._fill_pan_y * fscale

        p.save()
        p.setClipRect(frame)
        p.drawPixmap(QRectF(dx, dy, draw_w, draw_h), self._pixmap, QRectF(self._pixmap.rect()))
        # Subtle rule-of-thirds guide
        self._draw_thirds(p, frame)
        p.restore()

        p.setRenderHint(QPainter.Antialiasing, False)
        p.setPen(QPen(self._accent, 2))
        p.setBrush(Qt.NoBrush)
        p.drawRect(frame.toAlignedRect())

    def _paint_crop_mode(self, p: QPainter):
        ir = self._display_image_rect()
        p.drawPixmap(ir, self._pixmap, QRectF(self._pixmap.rect()))

        wr = self._crop_to_widget()

        # Dim outside the active crop rectangle (4 matte dark bands)
        mask = QColor(0, 0, 0, 165)
        p.fillRect(QRectF(ir.left(), ir.top(), ir.width(), max(0.0, wr.top() - ir.top())), mask)
        p.fillRect(QRectF(ir.left(), wr.bottom(), ir.width(), max(0.0, ir.bottom() - wr.bottom())), mask)
        p.fillRect(QRectF(ir.left(), wr.top(), max(0.0, wr.left() - ir.left()), wr.height()), mask)
        p.fillRect(QRectF(wr.right(), wr.top(), max(0.0, ir.right() - wr.right()), wr.height()), mask)

        self._draw_thirds(p, wr)

        # Crisp 2px Ore-UI crop border
        p.setRenderHint(QPainter.Antialiasing, False)
        p.setPen(QPen(QColor("#0a0a0a"), 4))
        p.setBrush(Qt.NoBrush)
        p.drawRect(wr.toAlignedRect())
        p.setPen(QPen(self._accent, 2))
        p.drawRect(wr.toAlignedRect())

        # Sharp 0px square corner handles
        for hr in self._handle_rects(wr).values():
            p.fillRect(hr.toAlignedRect(), QColor("#f2f2f2"))
            p.setPen(QColor("#0a0a0a"))
            p.drawRect(hr.toAlignedRect())

    def _draw_thirds(self, p: QPainter, r: QRectF):
        p.save()
        p.setRenderHint(QPainter.Antialiasing, False)
        p.setPen(QPen(QColor(255, 255, 255, 55), 1))
        for k in (1, 2):
            x = r.left() + r.width() * k / 3.0
            y = r.top() + r.height() * k / 3.0
            p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
        p.restore()

    # ------------------------------------------------------ pointer input
    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return super().mousePressEvent(event)
        pos = event.position()
        hit = self._hit_test(pos)
        if hit:
            self._drag_kind = hit
            self._drag_start = pos
            self._drag_orig_crop = QRectF(self._crop)
            self._drag_orig_pan = (self._fill_pan_x, self._fill_pan_y)
            event.accept()

    def mouseMoveEvent(self, event):
        pos = event.position()
        if not self._drag_kind:
            hit = self._hit_test(pos)
            if hit in ("tl", "br"):
                self.setCursor(Qt.SizeFDiagCursor)
            elif hit in ("tr", "bl"):
                self.setCursor(Qt.SizeBDiagCursor)
            elif hit in ("move", "pan"):
                self.setCursor(Qt.SizeAllCursor)
            else:
                self.setCursor(Qt.ArrowCursor)
            return

        delta = pos - self._drag_start
        if self._mode == "fill":
            frame = self._display_fill_frame()
            fscale = max(1e-4, frame.width() / self._target_w)
            self._fill_pan_x = self._drag_orig_pan[0] + delta.x() / fscale
            self._fill_pan_y = self._drag_orig_pan[1] + delta.y() / fscale
            self._clamp_fill_pan()
            self.update()
            self.changed.emit()
            return

        ir = self._display_image_rect()
        inv_x = float(self._image.width()) / max(1.0, ir.width())
        inv_y = float(self._image.height()) / max(1.0, ir.height())
        dx = delta.x() * inv_x
        dy = delta.y() * inv_y
        orig = self._drag_orig_crop

        if self._drag_kind == "move":
            self._crop = QRectF(orig.x() + dx, orig.y() + dy, orig.width(), orig.height())
            self._clamp_crop()
        else:
            self._resize_from_corner(self._drag_kind, orig, dx, dy)
        self.update()
        self.changed.emit()

    def _resize_from_corner(self, corner: str, orig: QRectF, dx: float, dy: float):
        iw = float(self._image.width())
        ih = float(self._image.height())

        # Anchor opposite corner and project mouse movement onto target aspect ratio
        if corner == "br":
            ax, ay = orig.left(), orig.top()
            cand_w = orig.width() + dx
            cand_h = orig.height() + dy
            max_w = min(iw - ax, (ih - ay) * self._aspect)
        elif corner == "bl":
            ax, ay = orig.right(), orig.top()
            cand_w = orig.width() - dx
            cand_h = orig.height() + dy
            max_w = min(ax, (ih - ay) * self._aspect)
        elif corner == "tr":
            ax, ay = orig.left(), orig.bottom()
            cand_w = orig.width() + dx
            cand_h = orig.height() - dy
            max_w = min(iw - ax, ay * self._aspect)
        else:  # "tl"
            ax, ay = orig.right(), orig.bottom()
            cand_w = orig.width() - dx
            cand_h = orig.height() - dy
            max_w = min(ax, ay * self._aspect)

        # Blend horizontal & vertical drag intent smoothly
        w = max(cand_w, cand_h * self._aspect) if abs(dx) < abs(dy) * self._aspect else cand_w
        w = max(self._min_crop_w, min(self._max_crop_w, max_w, w))
        h = w / self._aspect

        if corner == "br":
            self._crop = QRectF(ax, ay, w, h)
        elif corner == "bl":
            self._crop = QRectF(ax - w, ay, w, h)
        elif corner == "tr":
            self._crop = QRectF(ax, ay - h, w, h)
        else:
            self._crop = QRectF(ax - w, ay - h, w, h)
        self._clamp_crop()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_kind = None
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        dy = event.angleDelta().y()
        if dy == 0:
            return
        step = 0.06 if dy > 0 else -0.06
        if self._mode == "fill":
            self.set_slider_ratio(self.slider_ratio() + step)
        else:
            # Scroll up = zoom in (tighter crop), scroll down = zoom out (wider crop)
            self.set_slider_ratio(self.slider_ratio() - step)
        event.accept()

    # ------------------------------------------------------- output render
    def render_output(self) -> QImage:
        if self._mode == "fill":
            self._clamp_fill_pan()
            out = QImage(self._target_w, self._target_h, QImage.Format_ARGB32)
            out.fill(QColor("#181818"))
            sw, sh = self._fill_scaled_dims()
            dx = (self._target_w - sw) * 0.5 + self._fill_pan_x
            dy = (self._target_h - sh) * 0.5 + self._fill_pan_y
            p = QPainter(out)
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            p.drawImage(QRectF(dx, dy, sw, sh), self._image, QRectF(self._image.rect()))
            p.end()
            return out

        self._clamp_crop()
        src_rect = QRect(
            max(0, int(round(self._crop.x()))),
            max(0, int(round(self._crop.y()))),
            max(1, int(round(self._crop.width()))),
            max(1, int(round(self._crop.height()))),
        ).intersected(self._image.rect())
        cropped = self._image.copy(src_rect)
        _, _, out_w, out_h = self.selection_info()
        if cropped.width() != out_w or cropped.height() != out_h:
            return cropped.scaled(
                out_w, out_h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation
            )
        return cropped


class CoverCropDialog(TabShowsFocus, QDialog):
    """Frameless Ore-UI secondary dialog for cropping or fill-scaling a cover image."""

    def __init__(
        self,
        source_image: QImage,
        edition_label: str,
        *,
        target_w: int = HERO_COVER_WIDTH,
        target_h: int = HERO_COVER_HEIGHT,
        is_preview: bool = False,
        theme=None,
        parent=None,
    ):
        super().__init__(parent)
        self._target_w = target_w
        self._target_h = target_h
        self._theme = theme
        self.result_image: Optional[QImage] = None

        self.setModal(True)
        self.resize(740, 560)
        self.setMinimumSize(680, 500)

        accent = "#e3a832" if is_preview else getattr(theme, "accent", "#3c8527")
        _frame, _tb, body = wrap_ore_dialog(
            self,
            tr("Edit {edition} Cover", edition=edition_label),
            theme,
            subtitle=tr("Launcher cover frame: {w} × {h} px", w=target_w, h=target_h),
        )

        # Status / mode hint banner
        self.hint_lbl = QLabel("")
        self.hint_lbl.setWordWrap(True)
        self.hint_lbl.setStyleSheet(
            f"background: #242424; border: 1px solid #141414; "
            f"border-left: 3px solid {accent}; padding: 8px 12px; font-size: 12px;"
        )
        body.addWidget(self.hint_lbl)

        # Interactive darkroom canvas
        self.canvas = _CoverEditorCanvas(
            source_image, target_w, target_h, accent=accent, parent=self
        )
        self.canvas.changed.connect(self._sync_controls)
        body.addWidget(self.canvas, 1)

        # Scale / Framing toolbar
        ctrl = QHBoxLayout()
        ctrl.setSpacing(10)
        self.slider_lbl = QLabel(tr("Crop frame"))
        self.slider_lbl.setObjectName("Muted")
        ctrl.addWidget(self.slider_lbl)

        self.scale_slider = QSlider(Qt.Horizontal)
        self.scale_slider.setRange(0, 1000)
        self.scale_slider.setFixedHeight(22)
        self.scale_slider.valueChanged.connect(self._on_slider)
        ctrl.addWidget(self.scale_slider, 1)

        self.native_btn = QPushButton(tr("1:1 Native"))
        self.native_btn.setObjectName("Ghost")
        self.native_btn.setCursor(Qt.PointingHandCursor)
        self.native_btn.setFixedHeight(30)
        self.native_btn.setMinimumWidth(88)
        self.native_btn.clicked.connect(self.canvas.snap_native_crop)
        ctrl.addWidget(self.native_btn)

        self.reset_btn = QPushButton(tr("Reset"))
        self.reset_btn.setObjectName("Ghost")
        self.reset_btn.setCursor(Qt.PointingHandCursor)
        self.reset_btn.setFixedHeight(30)
        self.reset_btn.setMinimumWidth(72)
        self.reset_btn.clicked.connect(self.canvas.reset_max_crop)
        ctrl.addWidget(self.reset_btn)
        body.addLayout(ctrl)

        # Bottom readout + action buttons
        foot = QHBoxLayout()
        foot.setSpacing(10)

        self.choose_btn = QPushButton(tr("Choose image…"))
        self.choose_btn.setObjectName("Ghost")
        self.choose_btn.setCursor(Qt.PointingHandCursor)
        self.choose_btn.setFixedHeight(34)
        self.choose_btn.setMinimumWidth(124)
        self.choose_btn.clicked.connect(self._choose_another)
        foot.addWidget(self.choose_btn)

        self.readout_lbl = QLabel("")
        self.readout_lbl.setObjectName("Muted")
        foot.addWidget(self.readout_lbl, 1)

        cancel_btn = QPushButton(tr("Cancel"))
        cancel_btn.setObjectName("Ghost")
        cancel_btn.setCursor(Qt.PointingHandCursor)
        cancel_btn.setFixedHeight(34)
        cancel_btn.setMinimumWidth(88)
        cancel_btn.clicked.connect(self.reject)
        foot.addWidget(cancel_btn)

        self.apply_btn = QPushButton(tr("Apply cover"))
        self.apply_btn.setObjectName("Primary")
        self.apply_btn.setCursor(Qt.PointingHandCursor)
        self.apply_btn.setFixedHeight(34)
        self.apply_btn.setMinimumWidth(116)
        self.apply_btn.setDefault(True)
        self.apply_btn.clicked.connect(self._apply)
        foot.addWidget(self.apply_btn)
        body.addLayout(foot)

        self._sync_controls()

    def _on_slider(self, value: int):
        self.canvas.set_slider_ratio(value / 1000.0)

    def _sync_controls(self):
        iw, ih = self.canvas.source_size
        sw, sh, out_w, out_h = self.canvas.selection_info()
        if self.canvas.mode == "fill":
            self.hint_lbl.setText(
                tr(
                    "Uploaded image is {iw} × {ih} px (smaller than {tw} × {th} px). Auto fill-scaled to cover the banner without distortion — drag to adjust framing or zoom.",
                    iw=iw, ih=ih, tw=self._target_w, th=self._target_h,
                )
            )
            self.slider_lbl.setText(tr("Zoom"))
            self.native_btn.hide()
            self.readout_lbl.setText(tr("Fill-scale output: {w} × {h} px", w=out_w, h=out_h))
        else:
            self.hint_lbl.setText(
                tr(
                    "Uploaded image is {iw} × {ih} px (larger than cover frame). Drag the box or corner handles to crop a {tw}:{th} region.",
                    iw=iw, ih=ih, tw=self._target_w, th=self._target_h,
                )
            )
            self.slider_lbl.setText(tr("Crop frame"))
            self.native_btn.show()
            self.readout_lbl.setText(
                tr("Crop: {sw} × {sh} px  →  Output: {ow} × {oh} px", sw=sw, sh=sh, ow=out_w, oh=out_h)
            )

        self.scale_slider.blockSignals(True)
        self.scale_slider.setValue(int(round(self.canvas.slider_ratio() * 1000)))
        self.scale_slider.blockSignals(False)

    def _choose_another(self):
        path, _ = QFileDialog.getOpenFileName(
            self, tr("Select cover image"), "", image_file_filter()
        )
        if not path:
            return
        img = QImage(path)
        if img.isNull():
            OreMessageBox.warning(
                self, tr("Could not open image"),
                tr("The selected file is not a supported image format.")
            )
            return
        self.canvas.set_image(img)

    def _apply(self):
        self.result_image = self.canvas.render_output()
        self.accept()
