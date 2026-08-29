# -*- coding: utf-8 -*-
"""左侧 PDF 查看器：拖入、空格平移、滚轮缩放、标注高亮。

渲染方式：画布本身就是视口，平移只修改浮点偏移量后整幅重绘，
不再依赖滚动区域的搬移/滚动条步进，从根源上避免平移抖动；
水平/垂直滚动条常显，可直接拖动，也可滚轮缩放（空格/ctrl+滚轮）。
"""

from __future__ import annotations

import math

import fitz
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QKeyEvent, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QGridLayout, QScrollBar, QWidget

from ..core.model import Bubble, DimItem


class PdfCanvas(QWidget):
    """视口画布：手动偏移渲染页面 + 识别标注 + 气泡。"""

    itemClicked = Signal(int)
    bubbleClicked = Signal(int)
    bubbleSelectionFinished = Signal(float, float, float, float, int)

    def __init__(self, view: "PdfView", parent=None):
        super().__init__(parent)
        self.view = view
        self.pixmap: QPixmap | None = None
        self.items: list[DimItem] = []
        self.selected: int = -1
        self.show_overlay: bool = True
        self.bubbles: list[Bubble] = []
        self.bubble_mode: bool = False
        self.highlight_bubble: Bubble | None = None
        self._panning: bool = False
        self._drag_bubble: Bubble | None = None
        self._bubble_moved: bool = False
        self._drag_start = QPoint()
        self._rubber: QRect | None = None
        self.pan_mode: bool = False
        self._last_pos = QPoint()
        self._panning_middle = False
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)

    # ---- 坐标换算：画布(视口)坐标 <-> 页面像素坐标 ----
    def draw_offset(self) -> QPointF:
        """把页面像素坐标画到画布上需要的平移量（含居中）。"""
        cw, ch = self.view.content_dim()
        vw, vh = self.width(), self.height()
        dx = -round(self.view.offset_x)
        dy = -round(self.view.offset_y)
        if cw < vw:
            dx += (vw - cw) // 2
        if ch < vh:
            dy += (vh - ch) // 2
        return QPointF(dx, dy)

    def to_page(self, pos: QPoint) -> QPointF:
        """画布坐标 -> 页面像素坐标。"""
        d = self.draw_offset()
        return QPointF(pos.x() - d.x(), pos.y() - d.y())

    # ---- 渲染 ----
    def set_pixmap(self, pm: QPixmap) -> None:
        self.pixmap = pm
        self.update()

    def set_items(self, items: list) -> None:
        self.items = items or []
        self.selected = -1
        self.update()

    def toggle_bubble_mode(self, on: bool) -> None:
        self.bubble_mode = on
        self.setCursor(Qt.CrossCursor if on else Qt.ArrowCursor)
        self.update()

    def select(self, index: int) -> None:
        self.selected = index
        self.update()

    def _hit_bubble(self, pos: QPoint) -> Bubble | None:
        z = self.view.zoom
        pp = self.to_page(pos)
        for b in reversed(self.bubbles):
            d = math.hypot(pp.x() - b.cx * z, pp.y() - b.cy * z)
            if d <= b.radius * z + 5:
                return b
        return None

    # ---- 绘制 ----
    def paintEvent(self, ev) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#f2f2f2"))
        if self.pixmap:
            d = self.draw_offset()
            p.drawPixmap(int(d.x()), int(d.y()), self.pixmap)
        if self._panning:
            # 平移过程中只画图纸，减轻重绘负担
            p.end()
            return
        d = self.draw_offset()
        p.translate(d.x(), d.y())
        z = self.view.zoom
        pno = self.view.page_index + 1
        # ---- 识别项高亮（气泡标注模式下不显示，保持画面干净）----
        if self.show_overlay and self.items and not self.bubble_mode:
            for i, item in enumerate(self.items):
                if item.page != pno:
                    continue
                r = self.view.item_rect(item)
                if r.width() < 1 or r.height() < 1:
                    continue
                if i == self.selected:
                    pen = QPen(QColor("#e02020"), 3)
                    fill = QColor(224, 32, 32, 45)
                else:
                    color = {
                        "gdt": "#ff8c00",
                        "datum": "#9b59b6",
                        "diameter": "#0a7d33",
                        "fit": "#0a7d33",
                        "thread": "#0a7d33",
                    }.get(item.kind, "#0a7d33")
                    pen = QPen(QColor(color), 2)
                    fill = QColor(color)
                    fill.setAlpha(30)
                p.setPen(pen)
                p.setBrush(fill)
                p.drawRect(r)
                if r.height() >= 8:
                    p.setPen(QColor("#c00000") if i == self.selected else QColor("#0a7d33"))
                    f = QFont()
                    f.setPixelSize(max(10, int(10 * z)))
                    p.setFont(f)
                    label = item.spec if len(item.spec) <= 22 else item.spec[:21] + "…"
                    tr = r.translated(0, -16 * z)
                    if tr.y() < 4:
                        tr = r.translated(0, r.height() + 2)
                    p.drawText(tr, label)
        # ---- 框选矩形 ----
        if self._rubber is not None:
            p.setPen(QPen(QColor("#1e88e5"), 1, Qt.DashLine))
            p.setBrush(QColor(30, 136, 229, 28))
            p.drawRect(self._rubber)
        # ---- 气泡 ----
        if self.bubbles:
            for b in self.bubbles:
                if b.page != pno:
                    continue
                cx, cy = b.cx * z, b.cy * z
                r = b.radius * z
                hl = b is self.highlight_bubble
                p.setPen(QPen(QColor("#2e9e44" if hl else "#d63031"),
                              max(2.0 if hl else 1.5, (2.2 if hl else 1.6) * z)))
                p.setBrush(QColor(232, 245, 233, 240) if hl else QColor(255, 255, 255, 235))
                p.drawEllipse(QRectF(cx - r, cy - r, r * 2, r * 2))
                if 0 <= b.item_idx < len(self.items):
                    it = self.items[b.item_idx]
                    if it.page == pno:
                        tx = (it.x0 + it.x1) / 2 * z
                        ty = (it.y0 + it.y1) / 2 * z
                        dx = tx - cx
                        dy = ty - cy
                        L = math.hypot(dx, dy)
                        if L > 0.5:
                            ux, uy = dx / L, dy / L
                            lc = QColor("#2e9e44" if hl else "#d63031")
                            # 箭头：90°尖角、两边与外圆相切、底边为圆弧贴合圆圈
                            c45 = math.cos(math.radians(45.0))
                            s45 = math.sin(math.radians(45.0))
                            d = r * math.sqrt(2.0)   # 尖点距圆心（尖角 90°）
                            tipx = cx + ux * d
                            tipy = cy + uy * d
                            t1x = cx + r * (c45 * ux - s45 * uy)   # +45° 切点
                            t1y = cy + r * (s45 * ux + c45 * uy)
                            t2x = cx + r * (c45 * ux + s45 * uy)   # -45° 切点
                            t2y = cy + r * (-s45 * ux + c45 * uy)
                            poly = [QPointF(tipx, tipy), QPointF(t1x, t1y)]
                            n = 10
                            for i in range(1, n):
                                phi = 45.0 - 90.0 * i / n
                                a = math.radians(phi)
                                poly.append(QPointF(
                                    cx + r * (math.cos(a) * ux - math.sin(a) * uy),
                                    cy + r * (math.sin(a) * ux + math.cos(a) * uy)))
                            poly.append(QPointF(t2x, t2y))
                            p.setBrush(lc)
                            p.setPen(Qt.NoPen)
                            p.drawPolygon(QPolygonF(poly))
                p.setPen(QColor("#1e7e34" if hl else "#c0392b"))
                f = QFont()
                f.setBold(True)
                f.setPixelSize(max(8, int(r * 1.15)))
                p.setFont(f)
                p.drawText(QRectF(cx - r, cy - r, r * 2, r * 2),
                           str(b.number), Qt.AlignCenter)
        # ---- 气泡标注模式提示（覆盖在最上层，画布坐标）----
        if self.bubble_mode:
            p.resetTransform()
            hint = QRect(10, 6, self.width() - 20, 22)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 210))
            p.drawRect(hint)
            p.setPen(QColor("#1e88e5"))
            f = QFont()
            f.setPixelSize(13)
            p.setFont(f)
            p.drawText(hint, Qt.AlignLeft | Qt.AlignVCenter,
                       "气泡标注模式：单击/框选标注尺寸 · 拖动气泡可移动 · 右键删除气泡")
        p.end()

    def _hit(self, pos: QPoint) -> int:
        if not self.items:
            return -1
        z = self.view.zoom
        pno = self.view.page_index + 1
        pp = self.to_page(pos)
        hit = QPoint(int(pp.x()), int(pp.y()))
        for i, item in enumerate(self.items):
            if item.page != pno:
                continue
            r = self.view.item_rect(item).adjusted(-6 * z, -6 * z, 6 * z, 6 * z)
            if r.contains(hit):
                return i
        return -1

    # ---- 事件 ----
    def mousePressEvent(self, ev) -> None:
        # 空格/中键平移优先于气泡模式
        if ev.button() == Qt.MiddleButton:
            self._panning_middle = True
            self._last_pos = ev.position().toPoint()
            self.setCursor(Qt.ClosedHandCursor)
            self._panning = True
            ev.accept()
            return
        if self.pan_mode and ev.button() == Qt.LeftButton:
            self._last_pos = ev.position().toPoint()
            self.setCursor(Qt.ClosedHandCursor)
            self._panning = True
            ev.accept()
            return
        if self.bubble_mode:
            pos = ev.position().toPoint()
            if ev.button() == Qt.RightButton:
                b = self._hit_bubble(pos)
                if b:
                    self.view.remove_bubble(b)
                ev.accept()
                return
            if ev.button() == Qt.LeftButton:
                b = self._hit_bubble(pos)
                if b:
                    self._drag_bubble = b
                    self._last_pos = pos
                    self._drag_start = pos
                    self._bubble_moved = False
                else:
                    pp = self.to_page(pos)
                    self._rubber = QRect(int(pp.x()), int(pp.y()), 1, 1)
                ev.accept()
                return
        if ev.button() == Qt.LeftButton:
            pos = ev.position().toPoint()
            b = self._hit_bubble(pos)
            if b is not None:
                # 非气泡模式点击气泡：与右侧表格点行对称，跳到对应尺寸行
                if b.item_idx >= 0:
                    self.bubbleClicked.emit(b.item_idx)
                ev.accept()
                return
            idx = self._hit(pos)
            self.selected = idx
            self.update()
            if idx >= 0:
                self.itemClicked.emit(idx)
            ev.accept()
            return
        super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev) -> None:
        if self.bubble_mode:
            pos = ev.position().toPoint()
            if self._drag_bubble is not None:
                z = self.view.zoom or 1.0
                self._drag_bubble.cx += (pos.x() - self._last_pos.x()) / z
                self._drag_bubble.cy += (pos.y() - self._last_pos.y()) / z
                self._last_pos = pos
                if math.hypot(pos.x() - self._drag_start.x(),
                              pos.y() - self._drag_start.y()) > 4:
                    self._bubble_moved = True
                self.update()
                ev.accept()
                return
            if self._rubber is not None:
                pp = self.to_page(pos)
                self._rubber = QRect(self._rubber.topLeft(),
                                     QPoint(int(pp.x()), int(pp.y()))).normalized()
                self.update()
                ev.accept()
                return
        if self._panning_middle or (self.pan_mode and ev.buttons() & Qt.LeftButton):
            pos = ev.position().toPoint()
            dx = pos.x() - self._last_pos.x()
            dy = pos.y() - self._last_pos.y()
            self._last_pos = pos
            self.view.pan_by(dx, dy)
            ev.accept()
            return
        super().mouseMoveEvent(ev)

    def mouseReleaseEvent(self, ev) -> None:
        if self.bubble_mode and ev.button() == Qt.LeftButton:
            if self._drag_bubble is not None:
                b = self._drag_bubble
                self._drag_bubble = None
                if self._bubble_moved:
                    # 拖动结束：移动了气泡
                    self.view.bubblesChanged.emit()
                elif b.item_idx >= 0:
                    # 原地点击气泡：跳到对应尺寸行（与右侧点行对称）
                    self.bubbleClicked.emit(b.item_idx)
                    self.update()
                ev.accept()
                return
            if self._rubber is not None:
                r = self._rubber
                self._rubber = None
                z = self.view.zoom or 1.0
                page = self.view.page_index + 1
                if r.width() <= 8 and r.height() <= 8:
                    # 单击：以点击点为中心生成一个小框，自动吸附附近识别项
                    # 画布坐标是“PDF 点 × 缩放”，要除回缩放才是页面坐标
                    c = r.center()
                    px = c.x() / z
                    py = c.y() / z
                    self.bubbleSelectionFinished.emit(
                        px, py, px + 0.1, py + 0.1, page)
                else:
                    self.bubbleSelectionFinished.emit(
                        r.x() / z, r.y() / z, r.right() / z, r.bottom() / z, page)
                self.update()
                ev.accept()
                return
        if ev.button() == Qt.MiddleButton:
            self._panning_middle = False
            self._panning = False
            self.setCursor(Qt.OpenHandCursor if self.pan_mode else Qt.ArrowCursor)
            self.update()
            ev.accept()
            return
        if ev.button() == Qt.LeftButton and self.pan_mode:
            self._panning = False
            self.setCursor(Qt.OpenHandCursor)
            self.update()
            ev.accept()
            return
        super().mouseReleaseEvent(ev)

    def keyPressEvent(self, ev: QKeyEvent) -> None:
        if ev.key() == Qt.Key_Space and not ev.isAutoRepeat():
            self.pan_mode = True
            self.setCursor(Qt.OpenHandCursor)
            ev.accept()
            return
        super().keyPressEvent(ev)

    def keyReleaseEvent(self, ev: QKeyEvent) -> None:
        if ev.key() == Qt.Key_Space and not ev.isAutoRepeat():
            self.pan_mode = False
            self.setCursor(Qt.ArrowCursor)
            ev.accept()
            return
        super().keyReleaseEvent(ev)

    def leaveEvent(self, ev) -> None:
        if not self._panning_middle and not self.pan_mode:
            self.setCursor(Qt.ArrowCursor)
        super().leaveEvent(ev)

    def wheelEvent(self, ev) -> None:
        # 空格（或 ctrl）按住 + 滚轮/触控板双指滑动 = 缩放
        zoom_by_space = self.pan_mode or bool(ev.modifiers() & Qt.ControlModifier)
        pd = ev.pixelDelta()
        if pd and (pd.x() or pd.y()):
            if zoom_by_space:
                factor = 1.002 ** (-pd.y())
                self.view.zoom_at(ev.position().toPoint(), factor)
            else:
                # 触控板双指滑动 = 平移
                self.view.pan_by(pd.x(), pd.y())
            ev.accept()
            return
        if ev.angleDelta().y() == 0:
            return
        # 统一方向：滚轮向上=放大，向下=缩小（取反抵消 macOS 自然滚动的影响）
        factor = 1.15 ** (-ev.angleDelta().y() / 120.0)
        self.view.zoom_at(ev.position().toPoint(), factor)
        ev.accept()

    def toggle_overlay(self, on: bool) -> None:
        self.show_overlay = on
        self.update()


class PdfView(QWidget):
    """手动偏移渲染的图纸视图：缩放/翻页/与表格联动 + 常显滚动条。"""

    pageChanged = Signal(int)
    itemClicked = Signal(int)
    bubbleClicked = Signal(int)
    bubblesChanged = Signal()
    bubbleSelectionFinished = Signal(float, float, float, float, int)

    MIN_ZOOM = 0.08
    MAX_ZOOM = 8.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.doc: fitz.Document | None = None
        self.page_index: int = 0
        self.zoom: float = 1.0
        self.offset_x: float = 0.0
        self.offset_y: float = 0.0
        self._pix_cache: dict = {}

        self.canvas = PdfCanvas(self)
        self.hbar = QScrollBar(Qt.Horizontal, self)
        self.vbar = QScrollBar(Qt.Vertical, self)
        self.hbar.setSingleStep(1)
        self.vbar.setSingleStep(1)

        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(0)
        grid.addWidget(self.canvas, 0, 0)
        grid.addWidget(self.vbar, 0, 1)
        grid.addWidget(self.hbar, 1, 0)
        grid.addWidget(QWidget(self), 1, 1)  # 右下角

        self.hbar.valueChanged.connect(self._hbar_changed)
        self.vbar.valueChanged.connect(self._vbar_changed)
        self.canvas.itemClicked.connect(self.itemClicked)
        self.canvas.bubbleClicked.connect(self.bubbleClicked)
        self.canvas.bubbleSelectionFinished.connect(self.bubbleSelectionFinished)

    # ---- 滚动条联动 ----
    def _hbar_changed(self, v: int) -> None:
        if abs(v - self.offset_x) > 0.5:
            self.offset_x = float(v)
            self.canvas.update()

    def _vbar_changed(self, v: int) -> None:
        if abs(v - self.offset_y) > 0.5:
            self.offset_y = float(v)
            self.canvas.update()

    def _sync_scrollbars(self) -> None:
        cw, ch = self.content_dim()
        vw, vh = self.canvas.width(), self.canvas.height()
        self.hbar.setRange(0, max(0, cw - vw))
        self.vbar.setRange(0, max(0, ch - vh))
        self.hbar.setPageStep(max(1, vw))
        self.vbar.setPageStep(max(1, vh))
        self.hbar.setValue(int(round(self.offset_x)))
        self.vbar.setValue(int(round(self.offset_y)))

    def _set_offset(self, ox: float, oy: float) -> None:
        cw, ch = self.content_dim()
        vw, vh = self.canvas.width(), self.canvas.height()
        self.offset_x = min(max(0.0, ox), max(0, cw - vw))
        self.offset_y = min(max(0.0, oy), max(0, ch - vh))
        self._sync_scrollbars()
        self.canvas.update()

    def pan_by(self, dx: float, dy: float) -> None:
        """平移：偏移量按拖动方向移动（拖动内容 = 偏移反向）。"""
        cw, ch = self.content_dim()
        vw, vh = self.canvas.width(), self.canvas.height()
        self.offset_x = min(max(0.0, self.offset_x - dx), max(0, cw - vw))
        self.offset_y = min(max(0.0, self.offset_y - dy), max(0, ch - vh))
        # 平移时只同步滑块数值，不重建范围，避免滚动条反馈造成抖动
        self.hbar.setValue(int(round(self.offset_x)))
        self.vbar.setValue(int(round(self.offset_y)))
        self.canvas.update()

    def content_dim(self) -> tuple[int, int]:
        pr = self.page_rect
        return int(pr.width * self.zoom), int(pr.height * self.zoom)

    # ---- 文档/页面 ----
    def set_document(self, doc: fitz.Document) -> None:
        self.doc = doc
        self.page_index = 0
        self._pix_cache.clear()
        self.zoom = 1.0
        self.offset_x = 0.0
        self.offset_y = 0.0
        if doc and doc.page_count:
            self._render()
            self.fit_width()
            self.pageChanged.emit(self.page_index)

    def set_page(self, idx: int) -> None:
        if not self.doc:
            return
        idx = max(0, min(idx, self.doc.page_count - 1))
        if idx == self.page_index:
            return
        self.page_index = idx
        self._render()
        self._set_offset(self.offset_x, 0.0)
        self.pageChanged.emit(self.page_index)

    def next_page(self) -> None:
        self.set_page(self.page_index + 1)

    def prev_page(self) -> None:
        self.set_page(self.page_index - 1)

    @property
    def page_rect(self) -> fitz.Rect:
        return self.doc[self.page_index].rect if self.doc and self.doc.page_count else fitz.Rect(0, 0, 595, 842)

    # ---- 缩放 ----
    def _render(self) -> None:
        if not self.doc or not self.doc.page_count:
            return
        key = (self.page_index, int(self.zoom * 20))
        pm = self._pix_cache.get(key)
        if pm is None:
            page = self.doc[self.page_index]
            zoom = self.zoom
            max_dim = 12000
            if page.rect.width * zoom > max_dim:
                zoom = max_dim / page.rect.width
            if page.rect.height * zoom > max_dim:
                zoom = max_dim / page.rect.height
            mat = fitz.Matrix(zoom, zoom)
            pix = page.get_pixmap(matrix=mat, alpha=False, annots=True)
            img = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format_RGB888)
            pm = QPixmap.fromImage(img.copy())
            self._pix_cache[key] = pm
            if len(self._pix_cache) > 5:
                self._pix_cache.pop(next(iter(self._pix_cache)))
        self.canvas.set_pixmap(pm)

    def zoom_at(self, pos: QPoint, factor: float) -> None:
        if not self.doc:
            return
        old = self.zoom
        new = min(self.MAX_ZOOM, max(self.MIN_ZOOM, old * factor))
        if abs(new - old) < 1e-6:
            return
        d = self.canvas.draw_offset()
        ax = pos.x() - d.x()  # 光标下的页面像素坐标
        ay = pos.y() - d.y()
        self.zoom = new
        self._render()
        self._set_offset(ax - pos.x(), ay - pos.y())

    def zoom_in(self) -> None:
        self.zoom_at(self.canvas.rect().center(), 1.2)

    def zoom_out(self) -> None:
        self.zoom_at(self.canvas.rect().center(), 1 / 1.2)

    def zoom_100(self) -> None:
        if not self.doc:
            return
        self.zoom_at(self.canvas.rect().center(), 1.0 / self.zoom)

    def fit_width(self) -> None:
        if not self.doc:
            return
        w = max(50, self.canvas.width() - 8)
        pr = self.page_rect
        self.zoom = min(self.MAX_ZOOM, max(self.MIN_ZOOM, w / pr.width))
        self._render()
        self._set_offset(self.offset_x, 0.0)

    def fit_page(self) -> None:
        if not self.doc:
            return
        vw = max(50, self.canvas.width() - 8)
        vh = max(50, self.canvas.height() - 8)
        pr = self.page_rect
        self.zoom = min(self.MAX_ZOOM, max(self.MIN_ZOOM, min(vw / pr.width, vh / pr.height)))
        self._render()
        self._set_offset(0.0, 0.0)

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        self._set_offset(self.offset_x, self.offset_y)

    # ---- 标注联动 ----
    def item_rect(self, item: DimItem) -> QRect:
        z = self.zoom
        x = item.x0 * z
        y = item.y0 * z
        w = max(4, (item.x1 - item.x0) * z)
        h = max(4, (item.y1 - item.y0) * z)
        return QRect(int(x), int(y), int(w), int(h))

    def set_items(self, items: list) -> None:
        self.canvas.set_items(items)

    def select_item(self, index: int) -> None:
        if index < 0 or index >= len(self.canvas.items):
            return
        item = self.canvas.items[index]
        self.canvas.select(index)
        self.set_page(item.page - 1)
        r = self.item_rect(item)
        self._ensure_visible(r.center().x(), r.center().y(), 80)

    def _ensure_visible(self, x: float, y: float, margin: int = 80) -> None:
        cw, ch = self.content_dim()
        vw, vh = self.canvas.width(), self.canvas.height()
        ox, oy = self.offset_x, self.offset_y
        if cw > vw:
            if x < ox + margin:
                ox = x - margin
            elif x > ox + vw - margin:
                ox = x - vw + margin
        if ch > vh:
            if y < oy + margin:
                oy = y - margin
            elif y > oy + vh - margin:
                oy = y - vh + margin
        self._set_offset(ox, oy)

    def center_on(self, px: float, py: float) -> None:
        """把页面坐标 (px, py) 放到视图中央。"""
        z = self.zoom or 1.0
        self._set_offset(px * z - self.canvas.width() / 2,
                         py * z - self.canvas.height() / 2)

    def toggle_overlay(self, on: bool) -> None:
        self.canvas.toggle_overlay(on)

    # ---- 气泡 ----
    def next_bubble_number(self) -> int:
        nums = [b.number for b in self.canvas.bubbles]
        return (max(nums) + 1) if nums else 1

    def add_bubble(self, number: int, cx: float, cy: float, item_idx: int = -1,
                   radius: float = 13.0, page: int = 1) -> None:
        self.canvas.bubbles.append(Bubble(number=number, cx=cx, cy=cy,
                                          radius=radius, item_idx=item_idx,
                                          page=page))
        self.canvas.update()
        self.bubblesChanged.emit()

    def remove_bubble(self, b: Bubble) -> None:
        if b in self.canvas.bubbles:
            self.canvas.bubbles.remove(b)
            self.canvas.update()
            self.bubblesChanged.emit()

    def clear_bubbles(self) -> None:
        self.canvas.bubbles.clear()
        self.canvas.update()
        self.bubblesChanged.emit()
