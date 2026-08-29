# -*- coding: utf-8 -*-
"""设置、导出、模板管理对话框。"""

from __future__ import annotations

import os
from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..core import excel_io
from ..core.settings import Settings


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("识别与公差设置")
        self.settings = settings
        self.setMinimumWidth(460)

        form = QFormLayout()
        self.grade = QComboBox()
        for g, n in [("f", "f（精密级）"), ("m", "m（中等级）"), ("c", "c（粗糙级）"), ("v", "v（最粗级）")]:
            self.grade.addItem(n, g)
        idx = self.grade.findData(settings.iso2768_grade)
        self.grade.setCurrentIndex(max(0, idx))
        form.addRow("ISO 2768 未注公差等级", self.grade)

        self.apply2768 = QCheckBox("对未注公差的尺寸自动赋予 ISO 2768 公差")
        self.apply2768.setChecked(settings.apply_iso2768)
        form.addRow("", self.apply2768)
        self.applyK = QCheckBox("启用 ISO 2768-2 K 级几何公差提示")
        self.applyK.setChecked(settings.apply_iso2768_k)
        form.addRow("", self.applyK)
        self.gdt_neg = QCheckBox("形位公差按负数记录（上偏差 0，下偏差 -t）")
        self.gdt_neg.setChecked(settings.gdt_tolerance_negative)
        form.addRow("", self.gdt_neg)

        self.sort_mode = QComboBox()
        self.sort_mode.addItem("按位置（从上到下，从左到右）", "position_yx")
        self.sort_mode.addItem("按位置（从左到右，从上到下）", "position_xy")
        self.sort_mode.addItem("按识别顺序", "native")
        i = self.sort_mode.findData(settings.sort_mode)
        self.sort_mode.setCurrentIndex(max(0, i))
        form.addRow("序号排序", self.sort_mode)
        self.reverse = QCheckBox("倒序")
        self.reverse.setChecked(settings.sort_reverse)
        form.addRow("", self.reverse)

        self.ocr = QCheckBox("扫描版图纸启用 OCR 识别（macOS）")
        self.ocr.setChecked(settings.ocr_enabled)
        form.addRow("", self.ocr)
        self.ocr_scale = QSpinBox()
        self.ocr_scale.setRange(1, 6)
        self.ocr_scale.setValue(int(settings.ocr_scale))
        form.addRow("OCR 渲染倍率", self.ocr_scale)

        self.preprocess = QCheckBox("OCR 前先纠偏 + 对比度增强（实验性：扫描图纸更准，整页稍慢）")
        self.preprocess.setChecked(settings.preprocess_ocr)
        form.addRow("", self.preprocess)
        self.validate = QCheckBox("识别后做几何校验，过滤误报（实验性）")
        self.validate.setChecked(settings.validate_results)
        form.addRow("", self.validate)
        self.diag_ocr = QCheckBox("扫描图：斜向尺寸线定点转正 OCR（实验性，识别任意角度标注）")
        self.diag_ocr.setChecked(settings.raster_diagonal_ocr)
        form.addRow("", self.diag_ocr)

        self.tool = QLineEdit(settings.default_tool)
        form.addRow("默认检测工具", self.tool)

        # 内置默认模板
        builtin_group = QGroupBox("内置默认模板（未选模板时使用）")
        bf = QFormLayout(builtin_group)
        self.builtin_header_row = QSpinBox()
        self.builtin_header_row.setRange(1, 20)
        self.builtin_header_row.setValue(int(settings.builtin_header_row))
        bf.addRow("表头所在行", self.builtin_header_row)
        self.builtin_kind = QCheckBox("包含“类型”列")
        self.builtin_kind.setChecked(settings.builtin_show_kind)
        bf.addRow("", self.builtin_kind)
        self.builtin_spec = QCheckBox("包含“尺寸说明”列")
        self.builtin_spec.setChecked(settings.builtin_show_spec)
        bf.addRow("", self.builtin_spec)
        self.builtin_note = QCheckBox("包含“备注”列")
        self.builtin_note.setChecked(settings.builtin_show_note)
        bf.addRow("", self.builtin_note)
        self.builtin_page = QCheckBox("包含“页码”列")
        self.builtin_page.setChecked(settings.builtin_show_page)
        bf.addRow("", self.builtin_page)
        form.addRow(builtin_group)

        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(box)

    def result_settings(self) -> Settings:
        # 用 dataclasses.replace 保留未在对话框里管理的字段
        # （列宽、行高、气泡大小、窗口尺寸等），避免打开设置后丢失。
        return replace(
            self.settings,
            iso2768_grade=self.grade.currentData(),
            apply_iso2768=self.apply2768.isChecked(),
            apply_iso2768_k=self.applyK.isChecked(),
            gdt_tolerance_negative=self.gdt_neg.isChecked(),
            sort_mode=self.sort_mode.currentData(),
            sort_reverse=self.reverse.isChecked(),
            ocr_enabled=self.ocr.isChecked(),
            ocr_scale=float(self.ocr_scale.value()),
            preprocess_ocr=self.preprocess.isChecked(),
            validate_results=self.validate.isChecked(),
            raster_diagonal_ocr=self.diag_ocr.isChecked(),
            default_tool=self.tool.text().strip(),
            builtin_header_row=self.builtin_header_row.value(),
            builtin_show_kind=self.builtin_kind.isChecked(),
            builtin_show_spec=self.builtin_spec.isChecked(),
            builtin_show_note=self.builtin_note.isChecked(),
            builtin_show_page=self.builtin_page.isChecked(),
        )


class ExportDialog(QDialog):
    def __init__(self, parent=None, template_path: str = ""):
        super().__init__(parent)
        self.setWindowTitle("导出 Excel 报告")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)

        # 模板
        grp = QGroupBox("模板")
        gl = QVBoxLayout(grp)
        row = QHBoxLayout()
        self.template_path = QLineEdit(template_path)
        self.template_path.setPlaceholderText("留空使用内置默认模板")
        self.btn_template = QPushButton("选择模板…")
        self.btn_clear = QPushButton("清除")
        row.addWidget(self.template_path, 1)
        row.addWidget(self.btn_template)
        row.addWidget(self.btn_clear)
        gl.addLayout(row)
        self.template_info = QLabel("")
        gl.addWidget(self.template_info)
        hint = QLabel("选中的模板会保存为默认模板，下次自动使用；留空则用内置默认模板")
        hint.setStyleSheet("color: #888; font-size: 11px;")
        gl.addWidget(hint)
        lay.addWidget(grp)

        # 输出
        row = QHBoxLayout()
        row.addWidget(QLabel("输出文件"))
        self.out_path = QLineEdit()
        self.btn_out = QPushButton("浏览…")
        row.addWidget(self.out_path, 1)
        row.addWidget(self.btn_out)
        lay.addLayout(row)

        row = QHBoxLayout()
        row.addWidget(QLabel("测量零件数"))
        self.parts = QSpinBox()
        self.parts.setRange(1, 50)
        self.parts.setValue(5)
        row.addWidget(self.parts, 0)
        row.addStretch(1)
        lay.addLayout(row)

        # 图纸信息
        grp2 = QGroupBox("图纸信息（可选）")
        f = QFormLayout(grp2)
        self.info_edits = {}
        for key in ("图纸编号", "品名", "材料", "检验数量", "版本", "量测者", "检验日期"):
            ed = QLineEdit()
            self.info_edits[key] = ed
            f.addRow(key, ed)
        lay.addWidget(grp2)

        btns = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        btns.button(QDialogButtonBox.Save).setText("导出")
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

        self.btn_template.clicked.connect(self._pick_template)
        self.btn_clear.clicked.connect(lambda: self.template_path.clear())
        self.btn_out.clicked.connect(self._pick_out)
        self.template_path.textChanged.connect(self._update_template_info)

    def _pick_template(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择 Excel 模板", "",
                                             "Excel 文件 (*.xlsx *.xlsm *.xls)")
        if path:
            self.template_path.setText(path)

    def _pick_out(self):
        from datetime import date
        default = self.out_path.text().strip() or f"Measurement  Report_{date.today():%Y%m%d}.xlsx"
        path, _ = QFileDialog.getSaveFileName(self, "保存报告", default,
                                             "Excel 文件 (*.xlsx *.xls)")
        if path:
            if not path.lower().endswith((".xlsx", ".xls")):
                path += ".xlsx"
            self.out_path.setText(path)

    def _update_template_info(self, path: str):
        info = excel_io.detect_template(path) if path else None
        if info:
            cols = "、".join(h for _, h in sorted(info.columns.values(), key=lambda x: x[0]))
            self.template_info.setText(f"已识别模板：表头在第 {info.header_row} 行，列：{cols}")
        else:
            self.template_info.setText("未识别到模板列（表头需包含 序号/规格/公差 等关键词）" if path else "")

    def values(self) -> dict:
        return {
            "template_path": self.template_path.text().strip(),
            "out_path": self.out_path.text().strip(),
            "parts": self.parts.value(),
            "drawing_info": {k: e.text().strip() for k, e in self.info_edits.items()},
        }


class TemplateDialog(QDialog):
    def __init__(self, parent=None, template_path: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Excel 模板管理")
        self.setMinimumSize(560, 380)
        self.template_path = template_path
        lay = QVBoxLayout(self)

        row = QHBoxLayout()
        self.path_label = QLabel()
        self.btn_import = QPushButton("导入模板…")
        self.btn_default = QPushButton("使用内置模板")
        self.btn_save = QPushButton("生成默认模板…")
        row.addWidget(self.path_label, 1)
        row.addWidget(self.btn_import)
        row.addWidget(self.btn_default)
        row.addWidget(self.btn_save)
        lay.addLayout(row)

        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["模板列", "对应字段"])
        self.table.horizontalHeader().setStretchLastSection(True)
        lay.addWidget(self.table)

        hint = QLabel("模板要求：Excel 首部有一行包含“序号 / 规格 / 公称 / 上偏差 / 下偏差 / 实测 / 判定”等关键词的表头。"
                      "未识别的列会作为自定义列出现在右侧表格中。")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        btns = QDialogButtonBox(QDialogButtonBox.Close)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

        self.btn_import.clicked.connect(self._import)
        self.btn_default.clicked.connect(self._use_default)
        self.btn_save.clicked.connect(self._save_default)
        self._refresh()

    def _refresh(self):
        if self.template_path and os.path.exists(self.template_path):
            self.path_label.setText(f"默认模板：{os.path.basename(self.template_path)}")
        else:
            self.path_label.setText("默认模板：内置模板（可在“设置”里改内置模板的列/表头行）")
        info = excel_io.detect_template(self.template_path) if self.template_path and os.path.exists(self.template_path) else None
        self.table.setRowCount(0)
        if not info:
            return
        names = {"seq": "序号", "kind": "尺寸类型", "spec": "尺寸说明", "nominal": "公称值",
                 "upper": "上偏差", "lower": "下偏差", "measured": "实测值", "verdict": "判定",
                 "tool": "检测工具", "note": "备注", "page": "页码", "gdt": "形位公差", "datums": "基准"}
        rows = [(h, names.get(f, f)) for f, (_, h) in info.columns.items()]
        rows += [(h, "自定义列") for _, h in info.custom_columns]
        self.table.setRowCount(len(rows))
        for i, (col, field) in enumerate(rows):
            self.table.setItem(i, 0, QTableWidgetItem(col))
            self.table.setItem(i, 1, QTableWidgetItem(field))

    def _import(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择模板", "",
                                             "Excel 文件 (*.xlsx *.xlsm *.xls)")
        if not path:
            return
        info = excel_io.detect_template(path)
        if not info:
            QMessageBox.warning(self, "模板识别", "未在该文件中找到可识别的表头行。\n"
                                "请确认表头包含“序号/规格/公称值/上偏差/下偏差/实测值/判定”等关键词。")
            return
        self.template_path = path
        self._refresh()
        QMessageBox.information(self, "模板", f"已识别模板：{os.path.basename(path)}\n表头行：{info.header_row}")

    def _use_default(self):
        self.template_path = ""
        self._refresh()

    def _save_default(self):
        path, _ = QFileDialog.getSaveFileName(self, "保存默认模板", "FAI默认模板.xlsx",
                                             "Excel 文件 (*.xlsx *.xls)")
        if path:
            if not path.lower().endswith((".xlsx", ".xls")):
                path += ".xlsx"
            excel_io.generate_default_template(path, parts=1)
            QMessageBox.information(self, "模板", f"默认模板已保存：\n{path}")

    def current_template(self) -> str:
        return self.template_path
