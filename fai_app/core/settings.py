# -*- coding: utf-8 -*-
"""程序设置。"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields


@dataclass
class Settings:
    iso2768_grade: str = "m"          # f/m/c/v
    apply_iso2768: bool = True        # 未注公差按 2768
    apply_iso2768_k: bool = True      # 2768-2 K 级几何公差
    gdt_tolerance_negative: bool = True   # 形位公差按 0/-t 记录
    sort_mode: str = "position_yx"    # position_yx / position_xy / native
    sort_reverse: bool = False
    ocr_enabled: bool = True          # 扫描件启用 macOS OCR
    ocr_scale: float = 4.0
    preprocess_ocr: bool = False      # OCR 前先纠偏 + 增强（实验，默认关）
    validate_results: bool = False    # 识别后做几何校验过滤误报（实验，默认关）
    raster_diagonal_ocr: bool = False  # 扫描图斜向尺寸线定点转正 OCR（实验，默认关）
    min_font_size: float = 4.0
    max_font_size: float = 30.0
    export_parts: int = 5             # 默认导出测量列数
    default_tool: str = ""
    column_widths: dict = field(default_factory=dict)  # 表头 -> 列宽
    row_height: int = 26              # 表格行高
    bubble_size: int = 13             # 气泡默认大小（半径 pt）
    template_path: str = ""           # 选中的导出模板路径（记忆为默认模板）
    export_dir: str = ""              # 上次导出 Excel 的目录（记忆保存路径）
    builtin_header_row: int = 7       # 内置默认模板表头所在行
    builtin_show_kind: bool = False   # 内置默认模板是否含“类型”列
    builtin_show_spec: bool = False   # 内置默认模板是否含“尺寸说明”列
    builtin_show_note: bool = False   # 内置默认模板是否含“备注”列
    builtin_show_page: bool = False   # 内置默认模板是否含“页码”列
    window_w: int = 1440
    window_h: int = 900

    def save(self, path: str) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(asdict(self), f, ensure_ascii=False, indent=2)

    @classmethod
    def load(cls, path: str) -> "Settings":
        s = cls()
        if not path or not os.path.exists(path):
            return s
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            valid = {f.name for f in fields(cls)}
            for k, v in data.items():
                if k in valid:
                    setattr(s, k, v)
        except Exception:
            pass
        return s
