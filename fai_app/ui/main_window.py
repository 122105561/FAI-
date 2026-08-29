# -*- coding: utf-8 -*-
"""主窗口：左侧 PDF 查看器 + 右侧识别表格。"""

from __future__ import annotations

import json
import math
import os
from dataclasses import asdict, fields

import fitz
from PySide6.QtCore import QStandardPaths, Qt, QTimer, QThread, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QSpinBox,
    QSplitter,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core import excel_io
from ..core.extractor import Extractor
from ..core.model import Bubble, DimItem
from ..core.settings import Settings
from .dialogs import ExportDialog, SettingsDialog, TemplateDialog
from .pdf_view import PdfView
from .table_panel import DEFAULT_COLUMNS, TablePanel

# 项目数据嵌入到 PDF 的附件名与版本号
PROJECT_EMB_NAME = "fai_project.json"
PROJECT_VERSION = 1

_ITEM_FIELDS = {f.name for f in fields(DimItem)}
_BUBBLE_FIELDS = {f.name for f in fields(Bubble)}


def _item_from_dict(d: dict) -> DimItem:
    """从 JSON 字典还原 DimItem（忽略未来新增的未知字段，保证向后兼容）。"""
    return DimItem(**{k: v for k, v in d.items() if k in _ITEM_FIELDS})


def _bubble_from_dict(d: dict) -> Bubble:
    return Bubble(**{k: v for k, v in d.items() if k in _BUBBLE_FIELDS})

def template_columns(info: excel_io.TemplateInfo | None) -> list:
    """右侧表格列：始终保留默认列（含“类型”），模板的自定义列追加到末尾。"""
    if not info:
        return DEFAULT_COLUMNS
    fields = list(DEFAULT_COLUMNS)
    for _, h in info.custom_columns:
        fields.append((None, h, 12))
    return fields


class OcrWarmup(QThread):
    """后台预热 OCR 缓存，让第一个气泡点击不再等待整页识别。"""

    def __init__(self, path: str, settings: Settings, cache: dict,
                 frame_cache: dict, page_no: int):
        super().__init__()
        self.path = path
        self.settings = settings
        self.cache = cache
        self.frame_cache = frame_cache
        self.page_no = page_no

    def run(self):
        try:
            doc = fitz.open(self.path)
            if 1 <= self.page_no <= doc.page_count:
                page = doc[self.page_no - 1]
                from ..core.ocr_backend import ocr_page
                if self.page_no not in self.cache:
                    spans = ocr_page(page, self.settings.ocr_scale,
                                     preprocess=self.settings.preprocess_ocr)
                    self.cache[self.page_no] = spans
                # 预热形位公差框缓存，避免第一个气泡点击等待框扫描
                from ..core.gdt_symbol import find_frames
                find_frames(page, self.frame_cache)
            doc.close()
        except Exception:
            pass


class BubbleRecognizeWorker(QThread):
    """后台识别单个点击位置的尺寸/形位公差，避免界面卡顿。"""

    recognized = Signal(object, int)  # (DimItem | None, 表格行号)

    def __init__(self, path: str, settings: Settings, cache: dict,
                 frame_cache: dict, span_cache: dict,
                 x: float, y: float, pageno: int, row_index: int):
        super().__init__()
        self.path = path
        self.settings = settings
        self.cache = cache
        self.frame_cache = frame_cache
        self.span_cache = span_cache
        self.x, self.y, self.pageno = x, y, pageno
        self.row_index = row_index

    def run(self):
        item = None
        try:
            doc = fitz.open(self.path)
            if 1 <= self.pageno <= doc.page_count:
                from ..core.extractor import Extractor
                ex = Extractor(self.settings)
                ex._ocr_cache = self.cache  # 复用整页 OCR 预热缓存
                ex._frame_cache = self.frame_cache  # 共享形位框缓存，避免每个气泡重扫
                ex._span_cache = self.span_cache
                item = ex.recognize_at(doc[self.pageno - 1],
                                       self.x, self.y, self.pageno)
            doc.close()
        except Exception:
            item = None
        self.recognized.emit(item, self.row_index)


class MainWindow(QMainWindow):
    def __init__(self, settings: Settings, config_path: str):
        super().__init__()
        self.settings = settings
        self.config_path = config_path
        self.doc: fitz.Document | None = None
        self.doc_path: str = ""
        self.items: list[DimItem] = []
        self.template_path: str = settings.template_path
        self.template_info: excel_io.TemplateInfo | None = (
            excel_io.detect_template(settings.template_path)
            if settings.template_path and os.path.exists(settings.template_path) else None
        )
        self._extractor = Extractor(self.settings)
        self._batching: bool = False
        self._warm_threads: list = []

        self.setWindowTitle("FAI 全尺寸检验标注提取工具")
        self.resize(int(settings.window_w), int(settings.window_h))
        self.setAcceptDrops(True)

        self.pdf = PdfView()
        self.table = TablePanel()
        if self.template_info:
            self.table.set_columns(template_columns(self.template_info))
        self.table.apply_view_state(self.settings.column_widths, self.settings.row_height)
        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(self.pdf)
        splitter.addWidget(self.table)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([900, 520])
        splitter.setHandleWidth(10)
        # 分界处增加“展开图纸”按钮
        handle = splitter.handle(1)
        hlay = QVBoxLayout(handle)
        hlay.setContentsMargins(0, 0, 0, 0)
        self.expand_btn = QToolButton(handle)
        self.expand_btn.setArrowType(Qt.LeftArrow)
        self.expand_btn.setToolTip("展开/收起右侧表格")
        hlay.addWidget(self.expand_btn)
        self.expand_btn.clicked.connect(self._toggle_right_panel)
        self.setCentralWidget(splitter)

        self._build_toolbar()
        self._build_statusbar()
        self._connect()

    # ---------------------------------------------------------------- 界面
    def _build_toolbar(self):
        tb = QToolBar("主工具栏")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.addToolBar(tb)
        f = tb.font()
        f.setPointSizeF(max(f.pointSizeF(), 13.5))
        tb.setFont(f)

        self.act_open = QAction("打开 PDF", self)
        self.act_open.setShortcut(QKeySequence.Open)
        self.act_open.triggered.connect(self.open_pdf_dialog)
        tb.addAction(self.act_open)

        self.act_prev = QAction("上一页", self)
        self.act_prev.triggered.connect(self.pdf.prev_page)
        tb.addAction(self.act_prev)
        self.page_spin = QSpinBox()
        self.page_spin.setRange(1, 1)
        self.page_spin.setPrefix("第 ")
        self.page_spin.setSuffix(" 页")
        self.page_spin.setFixedWidth(110)
        tb.addWidget(self.page_spin)
        self.act_next = QAction("下一页", self)
        self.act_next.triggered.connect(self.pdf.next_page)
        tb.addAction(self.act_next)
        tb.addSeparator()

        self.act_fit_w = QAction("适应宽度", self)
        self.act_fit_w.triggered.connect(self.pdf.fit_width)
        tb.addAction(self.act_fit_w)
        self.act_fit_p = QAction("适应页面", self)
        self.act_fit_p.triggered.connect(self.pdf.fit_page)
        tb.addAction(self.act_fit_p)
        self.act_100 = QAction("100%", self)
        self.act_100.triggered.connect(self.pdf.zoom_100)
        tb.addAction(self.act_100)
        self.act_zin = QAction("放大", self)
        self.act_zin.setShortcut("Ctrl++")
        self.act_zin.triggered.connect(self.pdf.zoom_in)
        tb.addAction(self.act_zin)
        self.act_zout = QAction("缩小", self)
        self.act_zout.setShortcut("Ctrl+-")
        self.act_zout.triggered.connect(self.pdf.zoom_out)
        tb.addAction(self.act_zout)
        tb.addSeparator()

        self.act_overlay = QAction("显示标注", self)
        self.act_overlay.setCheckable(True)
        self.act_overlay.setChecked(True)
        self.act_overlay.toggled.connect(self.pdf.toggle_overlay)
        tb.addAction(self.act_overlay)
        tb.addSeparator()

        self.act_expand = QAction("展开图纸", self)
        self.act_expand.setCheckable(True)
        self.act_expand.setChecked(True)
        self.act_expand.triggered.connect(self._toggle_right_panel)
        tb.addAction(self.act_expand)
        tb.addSeparator()

        self.act_bubble = QAction("气泡标注", self)
        self.act_bubble.setCheckable(True)
        self.act_bubble.toggled.connect(self._on_bubble_mode_toggled)
        tb.addAction(self.act_bubble)
        self.act_clear_bubbles = QAction("清除气泡", self)
        self.act_clear_bubbles.triggered.connect(self._clear_bubbles)
        tb.addAction(self.act_clear_bubbles)
        tb.addSeparator()
        tb.addWidget(QLabel("气泡大小"))
        self.bubble_size_spin = QSpinBox()
        self.bubble_size_spin.setRange(4, 30)
        self.bubble_size_spin.setSuffix(" pt")
        self.bubble_size_spin.setValue(self.settings.bubble_size)
        tb.addWidget(self.bubble_size_spin)
        tb.addSeparator()
        tb.addSeparator()

        self.act_template = QAction("模板管理", self)
        self.act_template.triggered.connect(self.manage_template)
        tb.addAction(self.act_template)
        self.act_settings = QAction("设置", self)
        self.act_settings.triggered.connect(self.open_settings)
        tb.addAction(self.act_settings)
        tb.addSeparator()

        self.act_export = QAction("导出 Excel", self)
        self.act_export.setShortcut("Ctrl+E")
        self.act_export.triggered.connect(self.export_excel)
        tb.addAction(self.act_export)
        tb.addSeparator()

        self.act_save_project = QAction("保存项目", self)
        self.act_save_project.setShortcut(QKeySequence.Save)
        self.act_save_project.triggered.connect(self.save_project)
        tb.addAction(self.act_save_project)
        self.act_export_pdf = QAction("导出标注 PDF…", self)
        self.act_export_pdf.setShortcut(QKeySequence.SaveAs)
        self.act_export_pdf.triggered.connect(self.export_annotated_pdf)
        tb.addAction(self.act_export_pdf)

        self.act_add = QAction("添加行", self)
        self.act_add.triggered.connect(lambda: self.table._insert_row())
        self.act_del = QAction("删除行", self)
        self.act_del.triggered.connect(self.table._delete_rows)

    def _build_statusbar(self):
        self.sb_file = QLabel("请拖入 PDF 或点击“打开 PDF”")
        self.sb_count = QLabel("")
        self.sb_zoom = QLabel("")
        self.statusBar().addWidget(self.sb_file, 1)
        self.statusBar().addWidget(self.sb_count)
        self.statusBar().addWidget(self.sb_zoom)

    def _connect(self):
        self.page_spin.valueChanged.connect(lambda v: self.pdf.set_page(v - 1))
        self.pdf.pageChanged.connect(lambda i: self.page_spin.setValue(i + 1))
        self.pdf.itemClicked.connect(self._on_canvas_click)
        self.pdf.bubbleClicked.connect(self._on_bubble_clicked)
        self.table.rowSelected.connect(self._on_table_row_selected)
        self.table.itemsEdited.connect(self._on_items_edited)
        self.pdf.bubblesChanged.connect(self._on_bubbles_changed)
        self.pdf.bubbleSelectionFinished.connect(self._on_bubble_rect)
        self.bubble_size_spin.valueChanged.connect(self._on_bubble_size_changed)
        self.table.horizontalHeader().sectionResized.connect(self._on_col_resized)
        self.table.verticalHeader().sectionResized.connect(self._on_row_resized)
        self.pdf.pageChanged.connect(self._on_page_changed_warmup)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.timeout.connect(lambda: self.settings.save(self.config_path))

    # ---------------------------------------------------------------- PDF 打开
    def open_pdf_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, "打开图纸 PDF", "", "PDF 文件 (*.pdf)")
        if path:
            self.load_pdf(path)

    def load_pdf(self, path: str):
        try:
            doc = fitz.open(path)
        except Exception as e:
            QMessageBox.critical(self, "打开失败", f"无法打开 PDF：\n{e}")
            return
        if self.doc:
            self.doc.close()
        self.doc = doc
        self.doc_path = path
        self.pdf.set_document(doc)
        self.page_spin.setRange(1, doc.page_count)
        self.sb_file.setText(os.path.basename(path))
        self.setWindowTitle(f"FAI 全尺寸检验标注提取工具 - {os.path.basename(path)}")
        # 先清空旧气泡（此时 items 为空，避免 clear_bubbles 触发重排误删气泡行）
        self.items = []
        self._extractor = Extractor(self.settings)
        self._warm_ocr(1)
        self.pdf.clear_bubbles()
        restored_items, restored_bubbles = self._restore_project(doc)
        self.items = restored_items
        self.table.set_items(self.items)
        self.pdf.set_items(self.items)
        for b in restored_bubbles:
            self.pdf.canvas.bubbles.append(b)
        self.pdf.canvas.update()
        self.act_bubble.setChecked(True)
        if restored_bubbles:
            self.sb_count.setText(f"已恢复 {len(restored_bubbles)} 个气泡 / {len(self.items)} 项")
            self.statusBar().showMessage("已恢复上次保存的标注，可继续编辑", 6000)
        else:
            self.sb_count.setText("气泡标注模式")
            self.statusBar().showMessage("已加载图纸：在图上单击或框选要检验的尺寸，程序会自动识别该位置并填入右侧表格", 5000)

    def _restore_project(self, doc) -> tuple[list, list]:
        """从 PDF 内嵌附件恢复上次保存的标注项目，返回 (items, bubbles)。"""
        try:
            names = doc.embfile_names()
        except Exception:
            return [], []
        if PROJECT_EMB_NAME not in names:
            return [], []
        try:
            raw = doc.embfile_get(PROJECT_EMB_NAME)
            data = json.loads(raw.decode("utf-8"))
            items = [_item_from_dict(d) for d in data.get("items", [])]
            bubbles = [_bubble_from_dict(d) for d in data.get("bubbles", [])]
            return items, bubbles
        except Exception:
            return [], []

    def closeEvent(self, ev):
        for t in self._warm_threads:
            if t.isRunning():
                t.wait(2000)
        self.settings.window_w = self.width()
        self.settings.window_h = self.height()
        self.settings.save(self.config_path)
        super().closeEvent(ev)

    # ---------------------------------------------------------------- 联动
    def _on_canvas_click(self, index: int):
        if 0 <= index < len(self.items):
            self.table.selectRow(index)
            self.table.scrollToItem(self.table.item(index, 0))

    def _on_bubble_clicked(self, index: int):
        """点击气泡：跳到右侧对应尺寸行，并绿色高亮该气泡（与右侧点行对称）。"""
        if not (0 <= index < len(self.items)):
            return
        self.table.selectRow(index)
        self.table.scrollToItem(self.table.item(index, 0))
        self._on_table_row_selected(index)

    def _on_table_row_selected(self, index: int):
        """右侧选中行 -> 左图跳到对应气泡，绿色高亮并居中显示。"""
        if not (0 <= index < len(self.items)):
            return
        it = self.items[index]
        self.pdf.set_page(it.page - 1)
        bub = next((b for b in self.pdf.canvas.bubbles if b.item_idx == index), None)
        if bub is None:
            bub = next((b for b in self.pdf.canvas.bubbles if b.number == it.seq), None)
        self.pdf.canvas.highlight_bubble = bub
        if bub is not None:
            self.pdf.center_on(bub.cx, bub.cy)
        else:
            self.pdf.select_item(index)
        self.pdf.canvas.update()

    def _on_items_edited(self):
        self._sync_bubble_indices()
        self.pdf.canvas.update()
        self.sb_count.setText(f"识别到 {len(self.items)} 项")

    # ---------------------------------------------------------------- 气泡
    def _on_bubble_rect(self, x0: float, y0: float, x1: float, y1: float, page: int):
        rect = fitz.Rect(x0, y0, x1, y1)
        if not self.doc or not (1 <= page <= self.doc.page_count):
            return
        pdf_page = self.doc[page - 1]
        ext = self._extractor
        self._batching = True
        try:
            if rect.width <= 2 and rect.height <= 2:
                # 单击：识别点附近的尺寸
                cx, cy = (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2
                if self.doc_path:
                    # 先立即生成气泡占位，识别放到后台线程，点击不卡顿
                    self._add_bubble_row(None, cx, cy, page)
                    self._start_recognize(cx, cy, page, len(self.items) - 1)
                else:
                    item = ext.recognize_at(pdf_page, cx, cy, page)
                    self._add_bubble_row(item, cx, cy, page)
            else:
                items = ext.recognize_rect(pdf_page, rect, page)
                if items:
                    start = self.pdf.next_bubble_number()
                    k = 0
                    for it in items:
                        dup = any(abs(o.x0 - it.x0) < 12 and abs(o.y0 - it.y0) < 12
                                  and o.spec == it.spec for o in self.items)
                        if dup:
                            continue
                        it.seq = start + k
                        self.items.append(it)
                        r = self._bubble_radius(page)
                        cx = (it.x0 + it.x1) / 2
                        cy = (it.y0 + it.y1) / 2
                        # 气泡偏移到标注上方，避免挡住数字；靠页顶则放到下方
                        oy = cy - r * 1.8
                        if oy - r < 0:
                            oy = cy + r * 1.8
                        self.pdf.add_bubble(start + k, cx, oy,
                                            len(self.items) - 1,
                                            radius=r, page=page)
                        k += 1
                    if k == 0:
                        cx, cy = (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2
                        self._add_bubble_row(None, cx, cy, page)
                else:
                    cx, cy = (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2
                    self._add_bubble_row(None, cx, cy, page)
        finally:
            self._batching = False
        self._refresh_bubble_table()

    def _start_recognize(self, x: float, y: float, page: int, row: int):
        t = BubbleRecognizeWorker(self.doc_path, self.settings,
                                  self._extractor._ocr_cache,
                                  self._extractor._frame_cache,
                                  self._extractor._span_cache,
                                  x, y, page, row)
        self._warm_threads.append(t)
        t.recognized.connect(self._on_recognized)
        t.finished.connect(lambda: self._warm_threads.remove(t)
                           if t in self._warm_threads else None)
        t.start()

    def _on_recognized(self, item, row: int):
        """后台识别完成：把结果填回占位行。"""
        if item is None or not (0 <= row < len(self.items)):
            return
        cur = self.items[row]
        for f in ("kind", "spec", "nominal", "upper", "lower", "gdt_symbol",
                  "datums", "modifier", "note", "x0", "y0", "x1", "y1"):
            setattr(cur, f, getattr(item, f))
        self.table.refresh_row(row, cur)
        self.pdf.canvas.update()
        self.sb_count.setText(
            f"已标注 {len(self.pdf.canvas.bubbles)} 个气泡 / {len(self.items)} 项")

    def _refresh_bubble_table(self):
        """气泡添加后只同步表格行，不做重新排序/重编号。"""
        self.pdf.canvas.items = self.items  # 让画布拿到最新识别项（高亮/引线依赖它）
        self.table.update_seqs(self.items)
        self.pdf.canvas.update()
        self.sb_count.setText(f"已标注 {len(self.pdf.canvas.bubbles)} 个气泡 / {len(self.items)} 项")

    def _on_bubbles_changed(self):
        if self._batching:
            return
        self._renumber_bubbles()

    def _add_bubble_row(self, item, cx: float, cy: float, page: int):
        num = self.pdf.next_bubble_number()
        if item is None:
            item = DimItem(seq=num, page=page, kind="other", spec="", source="bubble",
                           x0=cx - 12, y0=cy - 12, x1=cx + 12, y1=cy + 12)
        else:
            item.seq = num
        self.items.append(item)
        self.pdf.add_bubble(num, cx, cy, len(self.items) - 1,
                            radius=self._bubble_radius(page), page=page)

    def _bubble_radius(self, page_no: int) -> float:
        """气泡统一大小：使用默认设置值。"""
        return float(self.settings.bubble_size)

    def _on_bubble_size_changed(self, value: int):
        self.settings.bubble_size = value
        for b in self.pdf.canvas.bubbles:
            b.radius = float(value)
        self.pdf.canvas.update()
        self._save_timer.start(800)

    # ---------------------------------------------------------------- 列宽/行高记忆
    def _on_col_resized(self, logical: int, old: int, new: int):
        it = self.table.horizontalHeaderItem(logical)
        if it:
            self.settings.column_widths[it.text()] = new
            self._save_timer.start(800)

    def _on_row_resized(self, row: int, old: int, new: int):
        self.settings.row_height = max(18, new)
        self.table.verticalHeader().setDefaultSectionSize(self.settings.row_height)
        for r in range(self.table.rowCount()):
            self.table.setRowHeight(r, self.settings.row_height)
        self._save_timer.start(800)

    def _on_page_changed_warmup(self, idx: int):
        self._warm_ocr(idx + 1)

    def _warm_ocr(self, page_no: int):
        ocr_ready = page_no in self._extractor._ocr_cache
        frame_ready = ("frames", page_no - 1) in self._extractor._frame_cache
        if not self.doc_path or (ocr_ready and frame_ready):
            return
        t = OcrWarmup(self.doc_path, self.settings,
                      self._extractor._ocr_cache,
                      self._extractor._frame_cache, page_no)
        self._warm_threads.append(t)
        t.finished.connect(lambda: self._warm_threads.remove(t)
                           if t in self._warm_threads else None)
        t.start()

    def _renumber_bubbles(self):
        # 按创建顺序重编号（不按图纸位置重排）
        bubbles = list(self.pdf.canvas.bubbles)
        # 1) 删除已经失去气泡的行（按行身份）
        alive_idx = {b.item_idx for b in bubbles if b.item_idx >= 0}
        keep = [it for i, it in enumerate(self.items)
                if not (it.source == "bubble" and i not in alive_idx)]
        self.items = keep
        # 2) 重编号气泡，并把气泡行序号映射到新编号
        old_to_new = {b.number: new for new, b in enumerate(bubbles, 1)}
        for b, new in zip(bubbles, old_to_new.values()):
            b.number = new
        for it in keep:
            if it.source == "bubble" and it.seq in old_to_new:
                it.seq = old_to_new[it.seq]
        # 3) 手动添加的行排在气泡编号之后
        bubbled = {b.number for b in bubbles}
        next_num = len(bubbles) + 1
        for it in sorted(keep, key=lambda x: (x.page, x.y0, x.x0)):
            if it.source == "bubble":
                continue
            it.seq = next_num
            next_num += 1
        # 4) 按序号重建气泡与行的关联
        seq_to_idx = {it.seq: i for i, it in enumerate(keep)}
        for b in bubbles:
            b.item_idx = seq_to_idx.get(b.number, -1)
        self.table.update_seqs(keep)
        self.pdf.canvas.items = keep  # 同步画布识别项
        self.pdf.canvas.update()
        self.sb_count.setText(f"已标注 {len(bubbles)} 个气泡 / {len(keep)} 项")

    def _sync_bubble_indices(self):
        """行删除后校正气泡与识别项的关联（按序号重定位）。"""
        for b in self.pdf.canvas.bubbles:
            if 0 <= b.item_idx < len(self.items) and self.items[b.item_idx].seq == b.number:
                continue
            b.item_idx = -1
            for i, it in enumerate(self.items):
                if it.seq == b.number:
                    b.item_idx = i
                    break

    def _clear_bubbles(self):
        self.pdf.clear_bubbles()

    def _on_bubble_mode_toggled(self, on: bool):
        """气泡标注按钮切换：切换模式并给出明确反馈。"""
        self.pdf.canvas.toggle_bubble_mode(on)
        if on:
            self.statusBar().showMessage(
                "气泡标注模式：单击/框选图纸上的尺寸自动生成气泡并识别；右键删除气泡", 0)
        else:
            self.statusBar().showMessage("已退出气泡标注模式（再点“气泡标注”重新进入）", 4000)

    def _toggle_right_panel(self):
        if self.table.isVisible():
            self.table.hide()
            self.expand_btn.setArrowType(Qt.RightArrow)
            self.expand_btn.setToolTip("展开右侧表格")
            self.act_expand.setChecked(False)
        else:
            self.table.show()
            self.expand_btn.setArrowType(Qt.LeftArrow)
            self.expand_btn.setToolTip("收起右侧表格")
            self.act_expand.setChecked(True)

    # ---------------------------------------------------------------- 模板/设置
    def manage_template(self):
        dlg = TemplateDialog(self, self.template_path)
        dlg.exec()
        new_path = dlg.current_template()
        if new_path != self.template_path:
            self.template_path = new_path
            self.settings.template_path = new_path
            self.template_info = excel_io.detect_template(new_path) if new_path else None
            self.table.set_columns(template_columns(self.template_info))
            self.table.apply_view_state(self.settings.column_widths, self.settings.row_height)
            self.table.set_items(self.items)
            self.settings.save(self.config_path)
            self.statusBar().showMessage("模板已更新" if new_path else "已使用默认模板", 3000)

    def open_settings(self):
        dlg = SettingsDialog(self.settings, self)
        if dlg.exec():
            self.settings = dlg.result_settings()
            self._extractor = Extractor(self.settings)
            self.settings.save(self.config_path)
            self.statusBar().showMessage("设置已保存，重新识别后生效", 3000)

    # ---------------------------------------------------------------- 导出
    def export_excel(self):
        if not self.items:
            QMessageBox.warning(self, "导出", "当前没有可导出的数据。")
            return
        dlg = ExportDialog(self, self.template_path)
        from datetime import date
        default_name = f"Measurement  Report_{date.today():%Y%m%d}.xlsx"
        if self.settings.export_dir:
            default_name = os.path.join(self.settings.export_dir, default_name)
        dlg.out_path.setText(default_name)
        if not dlg.exec():
            return
        vals = dlg.values()
        out_path = vals["out_path"]
        if not out_path:
            QMessageBox.warning(self, "导出", "请选择输出文件路径。")
            return
        if not out_path.lower().endswith((".xlsx", ".xls")):
            out_path += ".xlsx"
        # 记住本次选择的模板作为默认模板
        if vals["template_path"] != self.template_path:
            self.template_path = vals["template_path"]
            self.settings.template_path = vals["template_path"]
            self.template_info = excel_io.detect_template(vals["template_path"]) if vals["template_path"] else None
            self.table.set_columns(template_columns(self.template_info))
            self.table.apply_view_state(self.settings.column_widths, self.settings.row_height)
            self.table.set_items(self.items)
            self.settings.save(self.config_path)
        items = self.table.get_items()
        try:
            saved = excel_io.export_items(
                items, out_path,
                drawing_info=vals["drawing_info"],
                template_path=vals["template_path"],
                parts=vals["parts"],
                settings=self.settings,
            )
        except Exception as e:
            QMessageBox.critical(self, "导出失败", str(e))
            return
        # 记住导出目录，下次默认定位到该目录
        d = os.path.dirname(os.path.abspath(saved))
        if d and d != self.settings.export_dir:
            self.settings.export_dir = d
            self.settings.save(self.config_path)
        ret = QMessageBox.question(self, "导出成功", f"已导出到：\n{saved}\n\n是否打开所在文件夹？")
        if ret == QMessageBox.Yes:
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(saved) or "."))

    def _project_payload(self) -> dict:
        return {
            "version": PROJECT_VERSION,
            "items": [asdict(it) for it in self.items],
            "bubbles": [asdict(b) for b in self.pdf.canvas.bubbles],
        }

    def save_project(self):
        """保存项目：把标注数据嵌入 PDF，重新打开即可继续编辑（不画静态气泡）。"""
        if not self.doc_path:
            QMessageBox.warning(self, "保存项目", "请先打开图纸 PDF")
            return
        path = os.path.splitext(self.doc_path)[0] + "_标注.pdf"
        try:
            doc = fitz.open(self.doc_path)
            doc.embfile_add(PROJECT_EMB_NAME,
                            json.dumps(self._project_payload(), ensure_ascii=False).encode("utf-8"),
                            filename=PROJECT_EMB_NAME)
            doc.save(path, garbage=3, deflate=True)
            doc.close()
        except Exception as e:
            QMessageBox.critical(self, "保存项目失败", str(e))
            return
        self.statusBar().showMessage(f"已保存项目：{path}", 5000)
        QMessageBox.information(self, "保存项目",
                                f"已保存到：\n{path}\n\n重新打开此 PDF 即可继续编辑。")

    def export_annotated_pdf(self):
        """导出标注 PDF：把气泡画到图纸上（分享用，静态气泡）。"""
        if not self.doc_path:
            QMessageBox.warning(self, "导出标注 PDF", "请先打开图纸 PDF")
            return
        if not self.pdf.canvas.bubbles:
            ret = QMessageBox.question(self, "导出标注 PDF", "图纸上还没有气泡，仍然导出？")
            if ret != QMessageBox.Yes:
                return
        default = os.path.splitext(self.doc_path)[0] + "_标注.pdf"
        path, _ = QFileDialog.getSaveFileName(self, "导出标注 PDF", default,
                                              "PDF 文件 (*.pdf)")
        if not path:
            return
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        try:
            doc = fitz.open(self.doc_path)
            for b in self.pdf.canvas.bubbles:
                if not (1 <= b.page <= doc.page_count):
                    continue
                pg = doc[b.page - 1]
                pg.draw_circle(fitz.Point(b.cx, b.cy), b.radius,
                               color=(0.84, 0.19, 0.19), width=1.2, fill=(1, 1, 1))
                txt = str(b.number)
                fs = b.radius * 1.35
                tw = fitz.get_text_length(txt, fontname="helv", fontsize=fs)
                pg.insert_text(fitz.Point(b.cx - tw / 2, b.cy + fs * 0.36),
                               txt, fontsize=fs, fontname="helv",
                               color=(0.78, 0.2, 0.16))
                # 箭头：90°尖角、两边与外圆相切、底边为圆弧贴合圆圈（无引线）
                if 0 <= b.item_idx < len(self.items):
                    it = self.items[b.item_idx]
                    if it.page == b.page:
                        tx, ty = (it.x0 + it.x1) / 2, (it.y0 + it.y1) / 2
                        dx, dy = tx - b.cx, ty - b.cy
                        L = math.hypot(dx, dy)
                        if L > 0.5:
                            ux, uy = dx / L, dy / L
                            c45 = math.cos(math.radians(45.0))
                            s45 = math.sin(math.radians(45.0))
                            d = b.radius * math.sqrt(2.0)
                            tipx = b.cx + ux * d
                            tipy = b.cy + uy * d
                            t1x = b.cx + b.radius * (c45 * ux - s45 * uy)
                            t1y = b.cy + b.radius * (s45 * ux + c45 * uy)
                            t2x = b.cx + b.radius * (c45 * ux + s45 * uy)
                            t2y = b.cy + b.radius * (-s45 * ux + c45 * uy)
                            pts = [fitz.Point(tipx, tipy), fitz.Point(t1x, t1y)]
                            n = 10
                            for i in range(1, n):
                                phi = 45.0 - 90.0 * i / n
                                a = math.radians(phi)
                                pts.append(fitz.Point(
                                    b.cx + b.radius * (math.cos(a) * ux - math.sin(a) * uy),
                                    b.cy + b.radius * (math.sin(a) * ux + math.cos(a) * uy)))
                            pts.append(fitz.Point(t2x, t2y))
                            pg.draw_polyline(pts,
                                             color=(0.84, 0.19, 0.19),
                                             fill=(0.84, 0.19, 0.19), width=0.5)
            doc.save(path, garbage=3, deflate=True)
            doc.close()
        except Exception as e:
            QMessageBox.critical(self, "导出失败", str(e))
            return
        self.statusBar().showMessage(f"已导出：{path}", 5000)
        ret = QMessageBox.question(self, "导出成功", f"已导出到：\n{path}\n\n是否打开所在文件夹？")
        if ret == QMessageBox.Yes:
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path) or "."))

    # ---------------------------------------------------------------- 拖拽
    def dragEnterEvent(self, ev):
        urls = ev.mimeData().urls()
        if urls and urls[0].toLocalFile().lower().endswith(".pdf"):
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        urls = ev.mimeData().urls()
        for u in urls:
            path = u.toLocalFile()
            if path.lower().endswith(".pdf"):
                self.load_pdf(path)
                break

    def keyPressEvent(self, ev):
        if ev.key() == Qt.Key_Space:
            self.pdf.canvas.pan_mode = True
            self.pdf.canvas.setCursor(Qt.OpenHandCursor)
            ev.accept()
            return
        super().keyPressEvent(ev)

    def keyReleaseEvent(self, ev):
        if ev.key() == Qt.Key_Space:
            self.pdf.canvas.pan_mode = False
            self.pdf.canvas.setCursor(Qt.ArrowCursor)
            ev.accept()
            return
        super().keyReleaseEvent(ev)
