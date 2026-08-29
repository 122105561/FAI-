# -*- coding: utf-8 -*-
"""右侧结果表格：识别结果、实测输入、判定、模板自定义列。"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QMenu,
    QTableWidget,
    QTableWidgetItem,
)

from ..core.model import DimItem, KIND_NAMES


DEFAULT_COLUMNS = [
    ("seq", "序号", 6),
    ("kind", "类型", 10),
    ("nominal", "公称值", 10),
    ("upper", "上偏差", 9),
    ("lower", "下偏差", 9),
    ("tool", "检测工具", 12),
    ("measured", "实测值#01", 10),
    ("measured2", "实测值#02", 10),
    ("measured3", "实测值#03", 10),
    ("measured4", "实测值#04", 10),
    ("measured5", "实测值#05", 10),
]


def _num(v) -> float | None:
    if v is None:
        return None
    try:
        return float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


class TablePanel(QTableWidget):
    rowSelected = Signal(int)
    itemsEdited = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.items: list[DimItem] = []
        self.fields: list[tuple] = DEFAULT_COLUMNS
        self.custom_fields: list[str] = []
        self.setColumnCount(len(self.fields))
        self.setHorizontalHeaderLabels([c[1] for c in self.fields])
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(26)
        self.verticalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.horizontalHeader().setStretchLastSection(False)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setStyleSheet("""
QTableWidget {
    border: 1px solid #b0b0b0;
    gridline-color: #c8c8c8;
}
QHeaderView::section {
    background-color: #ddebf7;
    border: 1px solid #b0b0b0;
    padding: 3px;
    font-weight: bold;
}
""")
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.SelectedClicked
                             | QAbstractItemView.AnyKeyPressed
                             | QAbstractItemView.EditKeyPressed
                             | QAbstractItemView.DoubleClicked)
        self.cellChanged.connect(self._on_cell_changed)
        self.itemSelectionChanged.connect(self._on_selection)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._context_menu)
        self._filling = False

    # ---- 列配置 ----
    def set_columns(self, fields: list, custom: list | None = None) -> None:
        self.fields = fields or DEFAULT_COLUMNS
        self.custom_fields = custom or []
        self.setColumnCount(len(self.fields))
        self.setHorizontalHeaderLabels([c[1] for c in self.fields])
        widths = {c[0]: c[2] for c in DEFAULT_COLUMNS}
        for i, (f, h, _) in enumerate(self.fields):
            self.horizontalHeader().setSectionResizeMode(i, QHeaderView.Interactive)
            if f in widths:
                self.setColumnWidth(i, widths[f] * 9)
            else:
                self.setColumnWidth(i, 110)

    def apply_view_state(self, widths: dict, row_height: int = 26) -> None:
        """恢复记忆的列宽与行高。"""
        self.verticalHeader().setDefaultSectionSize(max(18, row_height))
        for i in range(self.columnCount()):
            it = self.horizontalHeaderItem(i)
            if it and it.text() in widths:
                self.setColumnWidth(i, widths[it.text()])
        for r in range(self.rowCount()):
            self.setRowHeight(r, max(18, row_height))

    def collect_view_state(self) -> tuple:
        widths = {}
        for i in range(self.columnCount()):
            it = self.horizontalHeaderItem(i)
            if it:
                widths[it.text()] = self.columnWidth(i)
        return widths, self.verticalHeader().defaultSectionSize()

    # ---- 数据 ----
    def set_items(self, items: list) -> None:
        self.blockSignals(True)
        self.items = items
        self.setRowCount(len(items))
        for r, item in enumerate(items):
            self._fill_row(r, item)
        self.blockSignals(False)

    def update_seqs(self, items: list) -> None:
        """只刷新序号列（气泡操作时避免整表重建，提升流畅度）。"""
        self.items = items
        if self.rowCount() != len(items):
            self.set_items(items)  # 行数变化时整表重建（含新气泡行）
            return
        ci = self._col_index("seq")
        if ci < 0:
            return
        self.blockSignals(True)
        for r, item in enumerate(items):
            if r >= self.rowCount():
                break
            it = self.item(r, ci)
            if it is None:
                continue
            it.setText(str(item.seq))
        self.blockSignals(False)

    def refresh_row(self, r: int, item: DimItem) -> None:
        """刷新单行内容（异步识别完成后更新表格行）。"""
        if not (0 <= r < self.rowCount()):
            return
        self.items[r] = item
        for ci in range(self.columnCount()):
            if self.columnSpan(r, ci) > 1 or self.rowSpan(r, ci) > 1:
                self.setSpan(r, ci, 1, 1)
        self._fill_row(r, item)

    def _fill_row(self, r: int, item: DimItem) -> None:
        nom_ci = self._col_index("nominal")
        if nom_ci >= 0 and (self.rowSpan(r, nom_ci) > 1 or self.columnSpan(r, nom_ci) > 1):
            self.setSpan(r, nom_ci, 1, 1)
        kind_label = KIND_NAMES.get(item.kind, item.kind)
        if item.kind == "gdt" and item.gdt_symbol:
            kind_label = item.gdt_symbol
        elif getattr(item, "note", "") == "参考尺寸":
            kind_label = "参考尺寸"
        if getattr(item, "unit", ""):
            kind_label += f"({item.unit})"
        values = {
            "seq": item.seq, "kind": kind_label,
            "nominal": item.spec if item.kind in ("thread", "chamfer") and item.spec else item.nominal,
            "upper": item.upper_text or item.upper,
            "lower": item.lower_text or item.lower, "measured": item.measured,
            "measured2": item.measured2, "measured3": item.measured3,
            "measured4": item.measured4, "measured5": item.measured5,
            "tool": item.tool, "note": item.note, "page": item.page,
            "gdt": item.gdt_symbol, "datums": item.datums,
        }
        if item.nominal_text:
            values["nominal"] = item.nominal_text
        self._filling = True
        try:
            for ci, (f, h, _) in enumerate(self.fields):
                if f is None:
                    val = item.custom.get(h, "")
                    it = QTableWidgetItem(str(val) if val is not None else "")
                else:
                    val = values.get(f)
                    it = QTableWidgetItem("" if val is None else str(val))
                it.setTextAlignment(Qt.AlignCenter)
                it.setData(Qt.UserRole, f)
                self.setItem(r, ci, it)
            self._color_measured_cells(r, item)
            if item.kind in ("thread", "chamfer") and item.spec and nom_ci >= 0:
                self.setSpan(r, nom_ci, 1, 3)  # 公称值+上偏差+下偏差 合并居中
        finally:
            self._filling = False

    def _color_measured_cells(self, r: int, item: DimItem) -> None:
        """实测值单元格按公差自动着色（绿=合格，红=超差），其余单元格白色。"""
        for f in ("measured", "measured2", "measured3", "measured4", "measured5"):
            ci = self._col_index(f)
            if ci < 0:
                continue
            it = self.item(r, ci)
            if not it:
                continue
            val = getattr(item, f)
            c = QColor(Qt.white)
            try:
                v = float(str(val).replace(",", "").strip())
            except (TypeError, ValueError):
                v = None
            if v is not None and item.nominal is not None:
                lo = item.lower if item.lower is not None else 0.0
                hi = item.upper if item.upper is not None else 0.0
                if lo - 1e-9 <= v - item.nominal <= hi + 1e-9:
                    c = QColor("#e8f5e9")
                else:
                    c = QColor("#ffebee")
            it.setBackground(c)
        for ci in range(self.columnCount()):
            f = self.fields[ci][0] if ci < len(self.fields) else None
            if f is None or (isinstance(f, str) and f.startswith("measured")):
                continue
            it = self.item(r, ci)
            if it:
                it.setBackground(QColor(Qt.white))
    def _col_index(self, field: str) -> int:
        for i, (f, _, _) in enumerate(self.fields):
            if f == field:
                return i
        return -1

    def get_items(self) -> list:
        for r in range(self.rowCount()):
            if r < len(self.items):
                self._read_row(r, self.items[r])
        return self.items

    def _read_row(self, r: int, item: DimItem) -> None:
        for ci in range(self.columnCount()):
            it = self.item(r, ci)
            if not it:
                continue
            f = it.data(Qt.UserRole)
            v = it.text().strip()
            if f is None:
                header = self.fields[ci][1]
                item.custom[header] = v
                continue
            if f == "nominal" and item.kind in ("thread", "chamfer"):
                # 螺纹/倒角：公称值列显示完整字符；编辑时更新 spec 并重新解析公称值
                item.spec = v
                item.nominal_text = ""
                try:
                    from ..core.parser import parse_dimension_text
                    item.nominal = parse_dimension_text(v).get("nominal")
                except Exception:
                    item.nominal = None
                continue
            if f in ("nominal", "upper", "lower"):
                setattr(item, f, _num(v))
                # 手动修改后同步“原样文字”，否则 _fill_row 会用旧文字把修改覆盖回去
                setattr(item, f + "_text", v)
            elif f == "seq":
                try:
                    item.seq = int(v)
                except ValueError:
                    pass
            elif f == "page":
                try:
                    item.page = int(v)
                except ValueError:
                    pass
            elif f == "kind":
                k2 = v.split("(")[0] if "(" in v else v
                if k2 == "参考尺寸":
                    item.note = "参考尺寸"
                    item.kind = "linear"
                elif k2 in KIND_REV:
                    item.kind = KIND_REV[k2]
                elif k2 in ("位置度", "同轴度", "圆度", "圆柱度", "垂直度", "倾斜度",
                            "平行度", "平面度", "线轮廓度", "面轮廓度", "圆跳动", "全跳动",
                            "同心度", "直线度"):
                    item.kind = "gdt"
                    item.gdt_symbol = k2
                else:
                    item.kind = k2
            elif f == "spec":
                item.spec = v
            elif f == "measured":
                item.measured = v
            elif f in ("measured2", "measured3", "measured4", "measured5"):
                setattr(item, f, v)
            elif f == "tool":
                item.tool = v
            elif f == "note":
                item.note = v

    # ---- 编辑联动 ----
    def _on_cell_changed(self, r: int, c: int) -> None:
        if self._filling:
            return
        if r >= len(self.items):
            return
        item = self.items[r]
        self._read_row(r, item)
        item.verdict = ""
        self._fill_row(r, item)
        self.itemsEdited.emit()

    def _on_selection(self) -> None:
        rows = sorted({i.row() for i in self.selectedIndexes()})
        if rows:
            self.rowSelected.emit(rows[0])

    # ---- 右键菜单 ----
    def _context_menu(self, pos) -> None:
        menu = QMenu(self)
        a_add = menu.addAction("插入空行")
        a_dup = menu.addAction("复制选中行")
        a_del = menu.addAction("删除选中行")
        a_up = menu.addAction("上移")
        a_down = menu.addAction("下移")
        menu.addSeparator()
        a_renum = menu.addAction("重新编号")
        menu.addSeparator()
        a_clear = menu.addAction("清空实测值")
        act = menu.exec_(self.viewport().mapToGlobal(pos))
        if act == a_add:
            self._insert_row()
        elif act == a_dup:
            self._duplicate_rows()
        elif act == a_del:
            self._delete_rows()
        elif act == a_up:
            self._move(-1)
        elif act == a_down:
            self._move(1)
        elif act == a_renum:
            self._renumber()
        elif act == a_clear:
            self._clear_measured()

    def _insert_row(self) -> None:
        rows = sorted({i.row() for i in self.selectedIndexes()})
        at = rows[0] if rows else self.rowCount()
        item = DimItem(seq=0, page=self.items[at].page if self.items else 1, source="manual")
        self.items.insert(at, item)
        self.set_items(self.items)
        self.selectRow(at)
        self.itemsEdited.emit()

    def _duplicate_rows(self) -> None:
        rows = sorted({i.row() for i in self.selectedIndexes()})
        if not rows:
            return
        new_items = [self.items[r].copy() for r in rows]
        for it in new_items:
            it.source = "manual"
        at = rows[-1] + 1
        for i, it in enumerate(new_items):
            self.items.insert(at + i, it)
        self.set_items(self.items)
        self.itemsEdited.emit()

    def _delete_rows(self) -> None:
        rows = sorted({i.row() for i in self.selectedIndexes()}, reverse=True)
        for r in rows:
            if 0 <= r < len(self.items):
                del self.items[r]
        self.set_items(self.items)
        self._renumber()
        self.itemsEdited.emit()

    def _move(self, delta: int) -> None:
        rows = sorted({i.row() for i in self.selectedIndexes()})
        if not rows:
            return
        new_rows = [r + delta for r in rows]
        if min(new_rows) < 0 or max(new_rows) >= self.rowCount():
            return
        for r, nr in zip(rows, new_rows):
            self.items[r], self.items[nr] = self.items[nr], self.items[r]
        self.set_items(self.items)
        self.clearSelection()
        for nr in new_rows:
            self.selectRow(nr)
        self._renumber()
        self.itemsEdited.emit()

    def _renumber(self) -> None:
        for i, it in enumerate(self.items, 1):
            it.seq = i
        self.set_items(self.items)
        self.itemsEdited.emit()

    def _clear_measured(self) -> None:
        rows = sorted({i.row() for i in self.selectedIndexes()}) or list(range(self.rowCount()))
        for r in rows:
            if 0 <= r < len(self.items):
                self.items[r].measured = ""
                self.items[r].verdict = ""
        self.set_items(self.items)
        self.itemsEdited.emit()


KIND_REV = {v: k for k, v in KIND_NAMES.items()}
