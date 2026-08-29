# -*- coding: utf-8 -*-
"""数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict


KIND_NAMES = {
    "linear": "线性尺寸",
    "diameter": "直径",
    "radius": "半径",
    "thread": "螺纹",
    "angle": "角度",
    "chamfer": "倒角",
    "fit": "配合公差",
    "gdt": "形位公差",
    "basic": "基准尺寸",
    "roughness": "粗糙度",
    "datum": "基准",
    "other": "其他",
}


@dataclass
class DimItem:
    seq: int = 0
    page: int = 1
    kind: str = "other"
    unit: str = ""                 # 单位（如 "英寸"）
    spec: str = ""                 # 识别到的原始标注文本
    nominal: float | None = None   # 公称值
    upper: float | None = None     # 上偏差
    lower: float | None = None     # 下偏差
    nominal_text: str = ""         # 公称值原样文字（保留图纸小数位，如 "8.410"）
    upper_text: str = ""           # 上偏差原样文字（如 "0.000"）
    lower_text: str = ""           # 下偏差原样文字（如 "-0.030"）
    measured: str = ""             # 实测值
    measured2: str = ""
    measured3: str = ""
    measured4: str = ""
    measured5: str = ""
    verdict: str = ""              # OK / NG / 空
    tool: str = ""                 # 检测工具
    note: str = ""
    gdt_symbol: str = ""           # 形位公差项目（如 位置度）
    datums: str = ""               # 基准，如 "A,B"
    modifier: str = ""             # 最大实体等
    x0: float = 0.0
    y0: float = 0.0
    x1: float = 0.0
    y1: float = 0.0
    source: str = ""               # cluster/text/gdt/datum/manual
    iso2768: bool = False          # 是否按 2768 自动赋予公差
    custom: dict = field(default_factory=dict)  # 模板自定义列

    def to_row(self) -> list:
        kind = KIND_NAMES.get(self.kind, self.kind)
        if self.unit:
            kind += f"({self.unit})"
        return [
            self.seq, self.page, kind, self.spec,
            self.nominal, self.upper, self.lower, self.measured, self.verdict,
            self.tool, self.note, self.gdt_symbol, self.datums,
        ]

    def copy(self) -> "DimItem":
        return DimItem(**{**asdict(self), "custom": dict(self.custom)})


@dataclass
class Bubble:
    """图纸上的气泡序号：圆圈内数字，位置用页面坐标。"""
    number: int
    cx: float
    cy: float
    radius: float = 13.0
    item_idx: int = -1   # 关联的识别项索引
    page: int = 1        # 所在页码


# 模板列 -> 字段 别名（用于导入模板时自动映射表头）
FIELD_ALIASES = {
    "seq": ["序号", "项目", "item", "no", "编号", "检测项"],
    "kind": ["类型", "种类", "type", "分类"],
    "spec": ["尺寸", "标注", "说明", "描述", "尺寸说明", "特征", "特征名称"],
    "nominal": ["公称", "标准值", "标称", "nominal", "basic", "基本尺寸", "理论值",
                "规格", "規格", "specification"],
    "upper": ["上偏差", "上公差", "+tol", "upper", "上差", "+偏差"],
    "lower": ["下偏差", "下公差", "-tol", "lower", "下差", "-偏差"],
    "measured": ["实测", "实测值", "测量", "measured", "actual", "实际值", "读值",
                 "样品数据", "sampledata"],
    "verdict": ["判定", "结果", "result", "判定结果", "ok/ng", "合格", "判定值"],
    "tool": ["检测工具", "工具", "仪器", "tool", "设备", "检测方法", "量具"],
    "note": ["备注", "note", "comment", "说明备注"],
    "page": ["页码", "页", "page", "图纸页"],
    "gdt": ["形位公差", "几何公差", "gdt", "公差项目"],
    "datums": ["基准", "datum", "基准要素"],
}


def normalize_header(text: str) -> str:
    return (text or "").strip().lower().replace(" ", "").replace("\n", "").replace("\r", "").replace("（", "(").replace("）", ")")


def map_header_to_field(header: str) -> str | None:
    n = normalize_header(header)
    if not n:
        return None
    # 标题栏/图纸信息标签不是数据表头，避免误映射：
    # 如“图纸编号”被“编号”误判成序号、“全尺寸检验报告”被“尺寸”误判成规格。
    for a in ("图纸编号", "图号", "drawingnumber", "报告", "report", "品名", "材料",
              "检验数量", "量测者", "检验日期", "版本"):
        if normalize_header(a) in n:
            return None
    if ":" in n:
        return None
    # 实测值#01..#05 -> measured / measured2..5
    import re as _re
    m = _re.match(r"^.*实测.*#\s*0?(\d+).*$", n)
    if m:
        idx = int(m.group(1))
        if idx == 1:
            return "measured"
        if 2 <= idx <= 5:
            return f"measured{idx}"
    for field, aliases in FIELD_ALIASES.items():
        for a in aliases:
            an = normalize_header(a)
            if n == an or (len(an) >= 2 and (n.startswith(an) or an in n)):
                return field
    return None
