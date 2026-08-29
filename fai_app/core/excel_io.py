# -*- coding: utf-8 -*-
"""Excel 模板与导出。"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .model import DimItem, map_header_to_field, normalize_header


@dataclass
class TemplateInfo:
    path: str
    sheet: str = ""
    header_row: int = 1
    columns: dict = field(default_factory=dict)  # field -> (col_letter, header_text)
    custom_columns: list = field(default_factory=list)  # (col_letter, header_text)
    transposed: bool = False          # 转置格式：标签竖排，每列一个特征
    field_rows: dict = field(default_factory=dict)  # field -> (row, header_text)
    data_start_col: str = "B"
    header_start_row: int = 1
    measured_row: int = 0

    @property
    def header(self) -> list:
        return [c[1] for c in sorted(self.columns.values(), key=lambda x: x[0])]


INFO_KEYS = {
    "图纸编号": ["图纸编号", "drawing number", "图号", "drawing no"],
    "品名": ["品名", "article", "零件名称", "名称", "part name"],
    "材料": ["材料", "material"],
    "检验数量": ["检验数量", "ins qty", "数量", "qty"],
    "版本": ["版本", "rev", "版次"],
    "量测者": ["量测者", "inspector", "测量者", "检验员", "检验者"],
    "检验日期": ["检验日期", "ins date", "日期", "date"],
}

DEFAULT_FIELDS = [
    ("seq", "序号"),
    ("kind", "尺寸类型"),
    ("spec", "尺寸说明"),
    ("nominal", "公称值"),
    ("upper", "上偏差"),
    ("lower", "下偏差"),
    ("upper_limit", "上限"),
    ("lower_limit", "下限"),
    ("measured", "实测值#01"),
    ("verdict", "判定"),
    ("tool", "检测工具"),
    ("note", "备注"),
    ("page", "页码"),
]


def _find_info_row(ws, max_row=6) -> dict:
    info = {}
    for row in ws.iter_rows(min_row=1, max_row=max_row):
        for cell in row:
            v = cell.value
            if v is None:
                continue
            v = str(v)
            for key, aliases in INFO_KEYS.items():
                if key in info:
                    continue
                for a in aliases:
                    if normalize_header(v).startswith(normalize_header(a)):
                        # 找右边相邻单元格
                        nxt = ws.cell(row=cell.row, column=cell.column + 1)
                        if nxt.value is not None:
                            info[key] = str(nxt.value).strip()
                        break
    return info


def detect_template(path: str) -> TemplateInfo | None:
    if not path or not os.path.exists(path):
        return None
    if path.lower().endswith(".xls"):
        return _detect_template_xls(path)
    wb = openpyxl.load_workbook(path, data_only=True)
    for ws in wb.worksheets:
        def rows():
            for row in ws.iter_rows(min_row=1, max_row=40):
                yield [(str(c.value).strip(), get_column_letter(c.column))
                       for c in row if c.value is not None and str(c.value).strip()]
        info = _detect_template_rows(rows, path, ws.title)
        if info:
            return info
    return None


def _detect_template_xls(path: str) -> TemplateInfo | None:
    try:
        import xlrd
    except Exception:
        return None
    try:
        wb = xlrd.open_workbook(path, formatting_info=True)
    except Exception:
        wb = xlrd.open_workbook(path)
    for ws in wb.sheets():
        def rows():
            for r in range(min(ws.nrows, 40)):
                yield [(str(ws.cell_value(r, c)).strip(), get_column_letter(c + 1))
                       for c in range(ws.ncols)
                       if ws.cell_value(r, c) is not None and str(ws.cell_value(r, c)).strip()]
        info = _detect_template_rows(rows, path, ws.name)
        if info:
            return info
    return None


def _expand_measured(merged: dict, rows: list, parent_row_idx: int, sub_row_idx: int) -> dict:
    """把 measured 父表头展开成 measured/measured2..5。

    适用 CMM 报告：父表头（如“样品数据”）下方一行是数字子列（1、2、3…），
    只展开到右侧下一个表头列（如“判定”）为止。
    """
    if "measured" not in merged:
        return merged
    base = _col_idx(merged["measured"][0])
    # 右侧其它字段/表头列作为扩展边界
    bound = None
    for f, (col, _) in merged.items():
        if f == "measured":
            continue
        ci = _col_idx(col)
        if ci > base and (bound is None or ci < bound):
            bound = ci
    if 0 <= parent_row_idx < len(rows):
        for h, col in rows[parent_row_idx]:
            ci = _col_idx(col)
            if ci > base and (bound is None or ci < bound):
                bound = ci
    sub = {col: h for h, col in rows[sub_row_idx]} if 0 <= sub_row_idx < len(rows) else {}
    out = dict(merged)
    nums = []
    c = base
    while len(nums) < 5:
        col = get_column_letter(c + 1)
        ci = _col_idx(col)
        if bound is not None and ci >= bound:
            break
        h = sub.get(col)
        if h is None:
            break
        if not re.fullmatch(r"\d+(?:\.\d+)?", str(h).strip()):
            break
        nums.append(col)
        c += 1
    if nums:
        del out["measured"]
        for k, col in enumerate(nums, 1):
            f = "measured" if k == 1 else f"measured{k}"
            out[f] = (col, str(k))
    return out


def _detect_template_rows(rows_iter, path: str, sheet: str) -> TemplateInfo | None:
    """从行迭代器识别表头，支持多行堆叠表头（CMM 报告样式）。"""
    rows = list(rows_iter())
    CORE = ("spec", "nominal", "upper", "lower", "measured")
    PRIMARY = ("seq", "spec", "nominal", "kind")

    def good_row(row):
        fields = [(map_header_to_field(h), h, col) for h, col in row
                  if map_header_to_field(h) is not None]
        if not fields:
            return None
        if any(len(h) > 60 for _, h, _ in fields):
            return None  # 说明性长文本，不是表头
        return fields

    # 单行表头：需含主字段（序号/规格/公称），且至少 2 个核心字段
    for i, row in enumerate(rows):
        fields = good_row(row)
        if not fields:
            continue
        if not any(f in PRIMARY for f, _, _ in fields):
            continue  # 只有公差/实测等子字段的行，交给堆叠表头处理
        if not any(f in ("upper", "lower") for f, _, _ in fields):
            continue  # 公差未拆成上/下偏差的父表头行，交给堆叠表头处理
        core = {f for f, _, _ in fields if f in CORE}
        if (len(core) >= 2 and len(fields) >= 2) or (len(fields) >= 3 and len(core) >= 1):
            cols = {f: (col, h) for f, h, col in fields}
            cols = _expand_measured(cols, rows, i, i)
            used = {c for _, (c, _) in cols.items()}
            custom = [(col, h) for h, col in row if map_header_to_field(h) is None
                      and col not in used]
            return TemplateInfo(path=path, sheet=sheet, header_row=i + 1,
                                columns=cols, custom_columns=custom)
    # 堆叠表头：每行一个字段，连续多行拼成表头
    for i, row in enumerate(rows):
        fields = good_row(row)
        if not fields:
            continue
        merged = {f: (col, h) for f, h, col in fields}
        field_rows = {f: (i + 1, h) for f, h, col in fields}
        custom = [(col, h) for h, col in row if map_header_to_field(h) is None]
        j = i + 1
        while j < len(rows):
            nxt = good_row(rows[j])
            if not nxt:
                break
            added = False
            for f, h, col in nxt:
                if f not in merged:
                    merged[f] = (col, h)
                    field_rows[f] = (j + 1, h)
                    added = True
            if not added:
                break
            j += 1
        merged_core = {f for f in merged if f in CORE}
        if len(merged) >= 2 and len(merged_core) >= 2:
            merged = _expand_measured(merged, rows, i, j - 1)
            cols_used = {c for f, (c, h) in merged.items()}
            if len(cols_used) == 1:
                # 转置格式：标签在同一列，数据在后续列
                c0 = next(iter(cols_used))
                # 表头起点：优先“序号”行，否则第一个核心字段行
                if "seq" in field_rows:
                    header_start = field_rows["seq"][0]
                else:
                    header_start = min(field_rows[f][0]
                                       for f in field_rows if f in CORE)
                # 数据起始列：从规格/公差行找第一个数据单元格
                probe = ("spec", "upper", "lower", "measured", "nominal")
                prow = None
                for f in probe:
                    if f in field_rows:
                        prow = field_rows[f][0]
                        break
                data_start = None
                if prow is not None:
                    for h, col in rows[prow - 1]:
                        if col != c0 and map_header_to_field(h) is None and h.strip():
                            data_start = col
                            break
                if data_start is None:
                    data_start = get_column_letter(_col_idx(c0) + 2)
                # 实测行：表头块之后第一个在数据列有内容的行
                measured_row = 0
                for rr in range(j, len(rows)):
                    if any(col == data_start and h.strip() for h, col in rows[rr]):
                        measured_row = rr + 1
                        break
                return TemplateInfo(
                    path=path, sheet=sheet, header_row=i + 1, columns=merged,
                    custom_columns=custom, transposed=True,
                    field_rows=field_rows, data_start_col=data_start,
                    header_start_row=header_start, measured_row=measured_row,
                )
            # 自定义列：表头块内未映射为字段、且未被字段占用的列（父表头如“公差”不算）
            # 纯数字（样品/判定序号 1、2、3…）也不是真实表头，跳过
            custom = []
            seen_cols = set()
            for r_i in range(i, j):
                for h, col in rows[r_i]:
                    if col in seen_cols or col in cols_used:
                        continue
                    if re.fullmatch(r"\d+(?:\.\d+)?", str(h).strip()):
                        continue
                    if map_header_to_field(h) is None:
                        custom.append((col, h))
                        seen_cols.add(col)
            return TemplateInfo(path=path, sheet=sheet, header_row=j,
                                columns=merged, custom_columns=custom)
    return None


def _fmt(v) -> float | str | None:
    if isinstance(v, float):
        return round(v, 6)
    return v


def _measured_value(v):
    if v is None or v == "":
        return None
    try:
        return float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return v


def _nominal_display(item) -> float | str | None:
    """公称值：导出为数值，便于 Excel 计算/判定公式；螺纹/倒角为完整字符（文本）。"""
    if getattr(item, "kind", "") in ("thread", "chamfer") and getattr(item, "spec", ""):
        return item.spec
    return _fmt(item.nominal)


def _upper_display(item) -> float | None:
    return _fmt(item.upper)


def _lower_display(item) -> float | None:
    return _fmt(item.lower)


def _judge_formula_cells(info: TemplateInfo, n_items: int) -> list:
    """返回 [(row, col, formula)]：给“判定”列写入 Acc/Rej 判断公式（不带开头的 =）。

    模板的判定列通常带公式（实测在公差内 Acc、超差 Rej）；.xls 复制时会丢失原公式，
    这里按标准逻辑重建，保证导出后判定仍然可用。
    """
    if "verdict" not in info.columns:
        return []
    nominal = info.columns.get("nominal")
    upper = info.columns.get("upper")
    lower = info.columns.get("lower")
    if not (nominal and upper and lower):
        return []
    measured_fields = ("measured", "measured2", "measured3", "measured4", "measured5")
    measured_cols = [info.columns[f][0] for f in measured_fields if f in info.columns]
    if not measured_cols:
        return []
    verdict_col = info.columns["verdict"][0]
    offset = _col_idx(verdict_col) - _col_idx(measured_cols[0])
    if offset <= 0:
        return []
    nc, uc, lc = nominal[0], upper[0], lower[0]
    hr = info.header_row
    cells = []
    for i, mcol in enumerate(measured_cols):
        jcol = get_column_letter(_col_idx(mcol) + offset + 1)
        for r in range(hr + 1, hr + 1 + n_items):
            # 与原模板一致：实测为 0 视为空；超出上偏差显示正超差值，
            # 低于下偏差显示负超差值，公差内显示 ok
            f = (f'IF({mcol}{r}=0,"",'
                 f'IF(({mcol}{r}-({nc}{r}+{uc}{r}))>0,({mcol}{r}-({nc}{r}+{uc}{r})),'
                 f'IF(({mcol}{r}-({nc}{r}+{lc}{r}))<0,({mcol}{r}-({nc}{r}+{lc}{r})),"ok")))')
            cells.append((r, jcol, f))
    return cells


def _limit(item: DimItem, upper: bool) -> float | None:
    if item.nominal is None:
        return None
    if upper:
        dev = item.upper if item.upper is not None else 0.0
        return round(item.nominal + dev, 6)
    dev = item.lower if item.lower is not None else 0.0
    return round(item.nominal + dev, 6)


def _thin():
    return Side(style="thin", color="999999")


def _default_headers(parts: int, settings) -> list:
    """内置默认模板的列（顺序固定，可选列由设置控制）。"""
    headers = [("seq", "序号")]
    if getattr(settings, "builtin_show_kind", False):
        headers.append(("kind", "类型"))
    if getattr(settings, "builtin_show_spec", False):
        headers.append(("spec", "尺寸说明"))
    headers += [
        ("nominal", "公称值"),
        ("upper", "上偏差"),
        ("lower", "下偏差"),
        ("tool", "检测工具"),
    ]
    for i in range(1, parts + 1):
        f = "measured" if i == 1 else f"measured{i}"
        headers.append((f, f"实测值#{i:02d}"))
    if getattr(settings, "builtin_show_note", False):
        headers.append(("note", "备注"))
    if getattr(settings, "builtin_show_page", False):
        headers.append(("page", "页码"))
    return headers


_FIELD_WIDTHS = {
    "seq": 6, "kind": 10, "spec": 14, "nominal": 10, "upper": 9, "lower": 9,
    "tool": 12, "measured": 11, "measured2": 11, "measured3": 11,
    "measured4": 11, "measured5": 11, "note": 14, "page": 6,
}


def _write_default(wb, items: list, drawing_info: dict, parts: int, settings) -> None:
    ws = wb.active
    ws.title = "全尺寸检验"
    headers = _default_headers(parts, settings)
    ncol = len(headers)
    hr = int(getattr(settings, "builtin_header_row", 7) or 7)

    # 标题（第 1 行）
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=ncol)
    c = ws.cell(1, 1, "FAI 全尺寸检验报告  First Article Inspection Report")
    c.font = Font(bold=True, size=14)
    c.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 24

    # 图纸信息（第 2~3 行）
    info = [
        ("图纸编号", drawing_info.get("图纸编号", "")),
        ("品名", drawing_info.get("品名", "")),
        ("材料", drawing_info.get("材料", "")),
        ("检验数量", drawing_info.get("检验数量", "")),
        ("版本", drawing_info.get("版本", "")),
        ("量测者", drawing_info.get("量测者", "")),
        ("检验日期", drawing_info.get("检验日期", "")),
    ]
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=ncol)
    ws.cell(2, 1, "    ".join(f"{k}: {v}" for k, v in info[:4])).alignment = \
        Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[2].height = 18
    ws.merge_cells(start_row=3, start_column=1, end_row=3, end_column=ncol)
    ws.cell(3, 1, "    ".join(f"{k}: {v}" for k, v in info[4:])).alignment = \
        Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[3].height = 18

    # 表头
    for ci, (f, h) in enumerate(headers, 1):
        c = ws.cell(hr, ci, h)
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="DDEBF7")
        c.border = Border(bottom=_thin(), top=_thin(), left=_thin(), right=_thin())
        c.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[hr].height = 20

    fill_ok = PatternFill("solid", fgColor="E2EFDA")
    fill_ng = PatternFill("solid", fgColor="FCE4E4")
    nom_col = next((ci for ci, (f, _) in enumerate(headers, 1) if f == "nominal"), None)
    for r, item in enumerate(items, hr + 1):
        values = {
            "seq": item.seq, "kind": _kind_label(item), "spec": item.spec,
            "nominal": _nominal_display(item), "upper": _upper_display(item), "lower": _lower_display(item),
            "measured": _measured_value(item.measured),
            "measured2": _measured_value(item.measured2),
            "measured3": _measured_value(item.measured3),
            "measured4": _measured_value(item.measured4),
            "measured5": _measured_value(item.measured5),
            "tool": item.tool, "note": item.note, "page": item.page,
        }
        for ci, (f, _) in enumerate(headers, 1):
            c = ws.cell(r, ci, values.get(f))
            c.border = Border(top=_thin(), bottom=_thin(), left=_thin(), right=_thin())
            c.alignment = Alignment(horizontal="center", vertical="center")
            if f in ("nominal", "upper", "lower"):
                c.number_format = "0.000"
            if isinstance(f, str) and f.startswith("measured") and values.get(f) is not None:
                try:
                    v = float(values[f])
                    lo = item.lower if item.lower is not None else 0.0
                    hi = item.upper if item.upper is not None else 0.0
                    if item.nominal is not None and lo <= v - item.nominal <= hi:
                        c.fill = fill_ok
                    else:
                        c.fill = fill_ng
                except (TypeError, ValueError):
                    pass
        if item.kind in ("thread", "chamfer") and item.spec and nom_col:
            ws.merge_cells(start_row=r, start_column=nom_col, end_row=r, end_column=nom_col + 2)
        ws.row_dimensions[r].height = 22

    for ci, (f, _) in enumerate(headers, 1):
        ws.column_dimensions[get_column_letter(ci)].width = _FIELD_WIDTHS.get(f, 10)
    ws.freeze_panes = ws.cell(hr + 1, 1)


KIND_TEXT = {
    "linear": "线性尺寸", "diameter": "直径", "radius": "半径", "thread": "螺纹",
    "angle": "角度", "chamfer": "倒角", "fit": "配合", "gdt": "形位公差",
    "basic": "基准尺寸", "roughness": "粗糙度", "datum": "基准", "other": "其他",
}


def _kind_label(item) -> str:
    base = KIND_TEXT.get(getattr(item, "kind", ""), getattr(item, "kind", ""))
    if getattr(item, "kind", "") == "gdt" and getattr(item, "gdt_symbol", ""):
        base = item.gdt_symbol
    if getattr(item, "note", "") == "参考尺寸":
        base = "参考尺寸"
    unit = getattr(item, "unit", "") or ""
    return f"{base}({unit})" if unit else base


def _coerce_value_fmt(field: str, val):
    """返回 (value, fmt)。fmt 为要设置的数字格式，None 表示保持模板原格式。

    - 纯数字字符串（如工具列 "1"）转成数值，避免“数字以文本形式存储”绿三角
    - 上/下偏差用 0.000 保留 3 位小数（避免模板 0_ 整数格式把 0.3 显示成 0）
    - 工具列数值按 General 显示（"1" 显示为 1）
    """
    if isinstance(val, str):
        s = val.strip()
        if s == "":
            return val, "@"
        try:
            val = float(s)
        except (ValueError, TypeError):
            return val, "@"
    if field in ("upper", "lower"):
        return val, "0.000"
    if field == "tool":
        return val, "General"
    return val, None


def _final_out_path(out_path: str, info: TemplateInfo, ext: str) -> str:
    """确定导出文件路径：优先用户指定的 out_path（统一扩展名），否则默认 FAI导出_模板名。"""
    if not out_path:
        return os.path.join(os.path.dirname(info.path) or ".",
                            "FAI导出_" + os.path.basename(info.path))
    if out_path.lower().endswith((".xlsx", ".xls", ".xlsm")):
        return os.path.splitext(out_path)[0] + ext
    return out_path + ext


# 导出到模板时只写这些测量字段，避免覆盖模板里的判定/备注/页码等其它列
WRITE_FIELDS = {
    "seq", "spec", "nominal", "upper", "lower", "tool",
    "measured", "measured2", "measured3", "measured4", "measured5",
}


def _write_into_template(info: TemplateInfo, items: list, drawing_info: dict,
                         out_path: str | None = None) -> str:
    wb = openpyxl.load_workbook(info.path)
    ws = wb[info.sheet] if info.sheet in wb.sheetnames else wb.active
    hr = info.header_row
    # 图纸信息
    for key, val in drawing_info.items():
        if not val:
            continue
        for row in ws.iter_rows(min_row=1, max_row=hr - 1):
            for cell in row:
                if cell.value is None:
                    continue
                if normalize_header(str(cell.value)).startswith(normalize_header(key)):
                    nxt = ws.cell(row=cell.row, column=cell.column + 1)
                    nxt.value = val
    if info.transposed:
        for row, col, val in _transposed_cell_rows(info, items):
            ws[f"{col}{row}"] = val
        out = _final_out_path(out_path, info, ".xlsx")
        wb.save(out)
        return out
    # 数据：只写值，不覆盖模板原有单元格格式（边框/字体/数字格式等）
    field_col = {f: c for f, (c, _) in info.columns.items()}
    custom_col = {h: c for c, h in info.custom_columns}
    for i, item in enumerate(items):
        r = hr + 1 + i
        vals = {
            "seq": item.seq, "kind": _kind_label(item), "spec": item.spec,
            "nominal": _nominal_display(item), "upper": _upper_display(item), "lower": _lower_display(item),
            "measured": _measured_value(item.measured),
            "measured2": _measured_value(item.measured2),
            "measured3": _measured_value(item.measured3),
            "measured4": _measured_value(item.measured4),
            "measured5": _measured_value(item.measured5),
            "tool": item.tool,
            "note": item.note, "page": item.page,
            "gdt": item.gdt_symbol, "datums": item.datums,
        }
        for f, col in field_col.items():
            if f not in WRITE_FIELDS:
                continue
            cell = ws[f"{col}{r}"]
            val, fmt = _coerce_value_fmt(f, vals.get(f))
            cell.value = val
            if fmt:
                cell.number_format = fmt
        for h, col in custom_col.items():
            cell = ws[f"{col}{r}"]
            cell.value = item.custom.get(h, "")
            cell.number_format = "@"
    # 重建判定列公式（.xls 复制会丢原公式）
    for r, col, f in _judge_formula_cells(info, len(items)):
        ws[f"{col}{r}"].value = "=" + f
    out = _final_out_path(out_path, info, ".xlsx")
    wb.save(out)
    return out


def _col_idx(col: str) -> int:
    n = 0
    for ch in col:
        n = n * 26 + (ord(ch.upper()) - ord("A") + 1)
    return n - 1


def _transposed_cell_rows(info: TemplateInfo, items: list) -> list:
    """转置模板：每个特征一列，按字段所在行写入。"""
    row_map = dict(info.field_rows)
    row_map = {f: (r, h) for f, (r, h) in row_map.items()
               if r >= info.header_start_row}
    max_row = max((r for r, _ in row_map.values()), default=1)
    measured_row = info.measured_row
    if measured_row <= 0:
        measured_row = row_map.get("measured", (None, None))[0]
    if measured_row is None:
        measured_row = max_row + 1
    start = _col_idx(info.data_start_col)
    out = []
    for k, item in enumerate(items):
        col = get_column_letter(start + k + 1)
        vals = {
            "seq": item.seq, "spec": item.spec, "nominal": _nominal_display(item),
            "upper": _upper_display(item), "lower": _lower_display(item),
            "measured": _measured_value(item.measured), "tool": item.tool,
            "note": item.note, "page": item.page, "verdict": item.verdict,
            "gdt": item.gdt_symbol, "datums": item.datums,
        }
        for f, (row, _h) in row_map.items():
            out.append((row, col, vals.get(f)))
        out.append((measured_row, col, vals["measured"]))
    return out


def _xlwt_style(rb, xf_index):
    """把 xlrd 单元格格式映射为 xlwt 样式，用于 .xls 写值时保留原格式。"""
    import xlwt
    st = xlwt.XFStyle()
    xf = rb.xf_list[xf_index]
    font = rb.font_list[xf.font_index]
    f = xlwt.Font()
    f.bold = bool(font.bold)
    f.italic = bool(font.italic)
    f.height = font.height
    f.colour_index = font.colour_index
    f.name = font.name
    if getattr(font, "underline_type", 0):
        f.underline = True
    if getattr(font, "struck_out", 0):
        f.struck_out = True
    st.font = f

    fmt = rb.format_map.get(xf.format_key)
    if fmt is not None and getattr(fmt, "format_str", ""):
        st.num_format_str = fmt.format_str

    al = xf.alignment
    if al is not None:
        a = xlwt.Alignment()
        a.horz = al.hor_align
        a.vert = al.vert_align
        a.wrap = int(getattr(al, "text_wrapped", 0))
        st.alignment = a

    bd = xf.border
    if bd is not None:
        b = xlwt.Borders()
        b.top = bd.top_line_style
        b.bottom = bd.bottom_line_style
        b.left = bd.left_line_style
        b.right = bd.right_line_style
        b.top_colour = bd.top_colour_index
        b.bottom_colour = bd.bottom_colour_index
        b.left_colour = bd.left_colour_index
        b.right_colour = bd.right_colour_index
        st.borders = b

    bg = xf.background
    if bg is not None and getattr(bg, "fill_pattern", 0):
        p = xlwt.Pattern()
        p.pattern = bg.fill_pattern
        p.pattern_fore_colour = bg.pattern_colour_index
        p.pattern_back_colour = bg.background_colour_index
        st.pattern = p

    return st


def _write_into_template_xls(info: TemplateInfo, items: list, drawing_info: dict,
                             out_path: str | None = None) -> str:
    import xlrd
    from xlutils.copy import copy as xl_copy

    rb = xlrd.open_workbook(info.path, formatting_info=True)
    wb = xl_copy(rb)
    sheet_idx = 0
    try:
        sheet_idx = rb.sheet_names().index(info.sheet)
    except ValueError:
        sheet_idx = 0
    ws = wb.get_sheet(sheet_idx)
    hr = info.header_row - 1  # xlwt 0-based
    # 图纸信息通过原文件定位后写入
    rbws = None
    for sh in rb.sheets():
        if sh.name == info.sheet:
            rbws = sh
            break
    if rbws is not None:
        for key, val in drawing_info.items():
            if not val:
                continue
            for r in range(min(rbws.nrows, hr)):
                for c in range(rbws.ncols):
                    v = rbws.cell_value(r, c)
                    if v is None or str(v).strip() == "":
                        continue
                    if normalize_header(str(v)).startswith(normalize_header(key)):
                        xf = rbws.cell_xf_index(r, c + 1)
                        ws.write(r, c + 1, val, _xlwt_style(rb, xf))
                        break
    if info.transposed:
        for row, col, val in _transposed_cell_rows(info, items):
            ci = _col_idx(col)
            xf = rbws.cell_xf_index(row - 1, ci) if rbws is not None else 0
            ws.write(row - 1, ci, val, _xlwt_style(rb, xf))
        out = _final_out_path(out_path, info, ".xls")
        wb.save(out)
        return out
    field_col = {f: c for f, (c, _) in info.columns.items()}
    custom_col = {h: c for c, h in info.custom_columns}
    for i, item in enumerate(items):
        r = hr + 1 + i
        vals = {
            "seq": item.seq, "kind": _kind_label(item), "spec": item.spec,
            "nominal": _nominal_display(item), "upper": _upper_display(item), "lower": _lower_display(item),
            "measured": _measured_value(item.measured),
            "measured2": _measured_value(item.measured2),
            "measured3": _measured_value(item.measured3),
            "measured4": _measured_value(item.measured4),
            "measured5": _measured_value(item.measured5),
            "tool": item.tool,
            "note": item.note, "page": item.page,
            "gdt": item.gdt_symbol, "datums": item.datums,
        }
        for f, col in field_col.items():
            if f not in WRITE_FIELDS:
                continue
            ci = _col_idx(col)
            xf = rbws.cell_xf_index(r, ci) if rbws is not None else 0
            st = _xlwt_style(rb, xf)
            val, fmt = _coerce_value_fmt(f, vals.get(f))
            if fmt:
                st.num_format_str = fmt
            ws.write(r, ci, val, st)
        for h, col in custom_col.items():
            ci = _col_idx(col)
            xf = rbws.cell_xf_index(r, ci) if rbws is not None else 0
            st = _xlwt_style(rb, xf)
            st.num_format_str = "@"
            ws.write(r, ci, item.custom.get(h, ""), st)
    # 重建判定列公式（.xls 复制会丢原公式）
    import xlwt as _xlwt
    for r, col, f in _judge_formula_cells(info, len(items)):
        rr = r - 1  # xlwt/xlrd 行号从 0 开始，公式生成用的是 1 基行号
        xf = rbws.cell_xf_index(rr, _col_idx(col)) if rbws is not None else 0
        ws.write(rr, _col_idx(col), _xlwt.Formula(f), _xlwt_style(rb, xf))
    out = _final_out_path(out_path, info, ".xls")
    wb.save(out)
    return out


def _write_default_xls(wb, items: list, drawing_info: dict, parts: int, settings) -> None:
    import xlwt

    ws = wb.add_sheet("全尺寸检验")
    bold = xlwt.easyxf("font: bold on")
    title_style = xlwt.easyxf("font: bold on, height 280; align: horiz center, vert center")
    header_style = xlwt.easyxf(
        "font: bold on; pattern: pattern solid, fore_colour light_yellow;"
        "borders: left thin, right thin, top thin, bottom thin; align: horiz center, vert center")
    thin = xlwt.easyxf("borders: left thin, right thin, top thin, bottom thin;"
                       "align: horiz center, vert center")
    numfmt = xlwt.easyxf("borders: left thin, right thin, top thin, bottom thin;"
                         "align: horiz center, vert center",
                         num_format_str="0.000")
    fill_ok = xlwt.easyxf("pattern: pattern solid, fore_colour light_green")
    fill_ng = xlwt.easyxf("pattern: pattern solid, fore_colour rose")

    headers = _default_headers(parts, settings)
    ncol = len(headers)
    hr0 = int(getattr(settings, "builtin_header_row", 7) or 7) - 1  # 0 基表头行
    nom_idx = next((ci for ci, (f, _) in enumerate(headers) if f == "nominal"), None)

    ws.write_merge(0, 0, 0, ncol - 1,
                   "FAI 全尺寸检验报告  First Article Inspection Report", title_style)
    info1 = "    ".join(f"{k}: {drawing_info.get(k, '')}" for k in
                        ("图纸编号", "品名", "材料", "检验数量"))
    info2 = "    ".join(f"{k}: {drawing_info.get(k, '')}" for k in
                        ("版本", "量测者", "检验日期"))
    ws.write_merge(1, 1, 0, ncol - 1, info1, bold)
    ws.write_merge(2, 2, 0, ncol - 1, info2, bold)
    for ci, (f, h) in enumerate(headers):
        ws.write(hr0, ci, h, header_style)
    for r, item in enumerate(items):
        row = hr0 + 1 + r
        values = {
            "seq": item.seq, "kind": _kind_label(item), "spec": item.spec,
            "nominal": _nominal_display(item), "upper": _upper_display(item), "lower": _lower_display(item),
            "measured": _measured_value(item.measured),
            "measured2": _measured_value(item.measured2),
            "measured3": _measured_value(item.measured3),
            "measured4": _measured_value(item.measured4),
            "measured5": _measured_value(item.measured5),
            "tool": item.tool, "note": item.note, "page": item.page,
        }
        for ci, (f, _) in enumerate(headers):
            if item.kind in ("thread", "chamfer") and nom_idx is not None and nom_idx <= ci <= nom_idx + 2:
                continue
            st = numfmt if f in ("nominal", "upper", "lower") else thin
            if isinstance(f, str) and f.startswith("measured") and values.get(f) is not None:
                try:
                    v = float(values[f])
                    lo = item.lower if item.lower is not None else 0.0
                    hi = item.upper if item.upper is not None else 0.0
                    st = fill_ok if (item.nominal is not None and lo <= v - item.nominal <= hi) else fill_ng
                except (TypeError, ValueError):
                    pass
            ws.write(row, ci, values.get(f), st)
        if item.kind in ("thread", "chamfer") and item.spec and nom_idx is not None:
            ws.write_merge(row, row, nom_idx, nom_idx + 2, item.spec, numfmt)
        ws.row(row).height_mismatch = True
        ws.row(row).height = 440  # 22pt，统一行高
    for ci, (f, _) in enumerate(headers):
        ws.col(ci).width = _FIELD_WIDTHS.get(f, 10) * 256
    ws.panes_frozen = True
    ws.horz_split_pos = hr0 + 1


def export_items(items: list, out_path: str, drawing_info: dict | None = None,
                 template_path: str | None = None, parts: int = 1, settings=None) -> str:
    """导出；有模板则按模板，否则生成默认报告。返回输出路径。"""
    drawing_info = drawing_info or {}
    items = sorted(items, key=lambda x: x.seq)
    if template_path and os.path.exists(template_path):
        info = detect_template(template_path)
        if info:
            if template_path.lower().endswith(".xls"):
                return _write_into_template_xls(info, items, drawing_info, out_path)
            return _write_into_template(info, items, drawing_info, out_path)
    if out_path.lower().endswith(".xls"):
        import xlwt
        wb = xlwt.Workbook()
        _write_default_xls(wb, items, drawing_info, max(1, int(parts)), settings)
        wb.save(out_path)
        return out_path
    wb = openpyxl.Workbook()
    _write_default(wb, items, drawing_info, max(1, int(parts)), settings)
    wb.save(out_path)
    return out_path


def generate_default_template(path: str, parts: int = 1) -> str:
    if path.lower().endswith(".xls"):
        import xlwt
        wb = xlwt.Workbook()
        _write_default_xls(wb, [], {}, parts, None)
        wb.save(path)
        return path
    wb = openpyxl.Workbook()
    _write_default(wb, [], {}, parts, None)
    wb.save(path)
    return path


def open_xlsx(path: str):
    """返回 workbook 与第一个 sheet（供导出对话框预览模板用）。"""
    return openpyxl.load_workbook(path)
