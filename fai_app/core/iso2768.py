# -*- coding: utf-8 -*-
"""ISO 2768 未注公差表（2768-1 线性和角度，2768-2 几何公差 K 级）。"""

from __future__ import annotations

# ISO 2768-1 表1：线性尺寸极限偏差（±mm）
# 每行: (尺寸下限, 尺寸上限, f, m, c, v)
LINEAR_TABLE = [
    (0.5, 3, 0.05, 0.1, 0.2, 0.5),
    (3, 6, 0.05, 0.1, 0.3, 1.0),
    (6, 30, 0.1, 0.2, 0.5, 1.5),
    (30, 120, 0.15, 0.3, 0.8, 2.5),
    (120, 400, 0.2, 0.5, 1.2, 4.0),
    (400, 1000, 0.3, 0.8, 2.0, 6.0),
    (1000, 2000, 0.5, 1.2, 3.0, 8.0),
    (2000, 4000, 0.8, 2.0, 4.0, 10.0),
]

# ISO 2768-1 表2：外部半径和倒角高度（±mm）  (f 与 m 相同)
RADIUS_TABLE = [
    (0.5, 3, 0.2, 0.2, 0.4, 1.0),
    (3, 6, 0.5, 0.5, 1.0, 2.0),
    (6, 30, 1.0, 1.0, 2.0, 4.0),
    (30, None, 2.0, 2.0, 4.0, 8.0),
]

# ISO 2768-1 表3：角度尺寸（按短边长度，偏差为角度值；分为度/分）
# (边长下限, 边长上限, f/m 值, c 值, v 值, 单位)
ANGLE_TABLE = [
    (0, 10, 1.0, 1.5, 3.0, "deg"),
    (10, 50, 0.5, 1.0, 2.0, "deg"),
    (50, 120, 20.0, 30.0, 60.0, "min"),
    (120, 400, 10.0, 20.0, 30.0, "min"),
    (400, None, 5.0, 10.0, 20.0, "min"),
]

GRADES = ("f", "m", "c", "v")
GRADE_NAMES = {"f": "f（精密级）", "m": "m（中等级）", "c": "c（粗糙级）", "v": "v（最粗级）"}


def _lookup(table, size, grade_idx):
    for lo, hi, *vals in table:
        if lo <= size and (hi is None or size < hi):
            return vals[grade_idx]
    return None


def linear_tolerance(size_mm: float, grade: str = "m") -> float | None:
    """返回线性尺寸按 ISO 2768 的 ± 公差（mm）。"""
    if grade not in GRADES:
        grade = "m"
    return _lookup(LINEAR_TABLE, abs(size_mm), GRADES.index(grade))


def radius_tolerance(size_mm: float, grade: str = "m") -> float | None:
    """外部半径 / 倒角高度按 ISO 2768 的 ± 公差（mm）。"""
    if grade not in GRADES:
        grade = "m"
    return _lookup(RADIUS_TABLE, abs(size_mm), GRADES.index(grade))


def angle_tolerance(short_side_mm: float, grade: str = "m") -> tuple[float, str] | None:
    """角度按 ISO 2768 的偏差；返回 (数值, 单位 'deg'|'min')。"""
    if grade not in GRADES:
        grade = "m"
    for lo, hi, *vals in ANGLE_TABLE:
        if lo <= short_side_mm and (hi is None or short_side_mm < hi):
            return (vals[GRADES.index(grade)], vals[-1])
    return None


# ---------------------------------------------------------------------------
# ISO 2768-2 几何公差（K 级，未注几何公差）
# ---------------------------------------------------------------------------
STRAIGHT_FLAT_TABLE = [  # 直线度/平面度：按被测要素长度
    (0, 10, 0.05),
    (10, 30, 0.1),
    (30, 100, 0.2),
    (100, 300, 0.4),
    (300, 1000, 0.8),
    (1000, 3000, 1.2),
]
PERP_TABLE = [  # 垂直度：按较短边
    (0, 100, 0.2),
    (100, 300, 0.4),
    (300, 1000, 0.8),
    (1000, 3000, 1.2),
]
SYMMETRY_TABLE = [  # 对称度
    (0, 100, 0.6),
    (100, 300, 0.8),
    (300, 1000, 1.2),
    (1000, 3000, 1.6),
]
RUNOUT_TABLE = [  # 圆跳动
    (0, 100, 0.2),
    (100, 300, 0.4),
    (300, 1000, 0.8),
    (1000, 3000, 1.2),
]


def geometric_tolerance(symbol: str, length_mm: float) -> float | None:
    """按 ISO 2768-2 K 级返回几何公差值（mm）。symbol 用中文名。"""
    tables = {
        "直线度": STRAIGHT_FLAT_TABLE,
        "平面度": STRAIGHT_FLAT_TABLE,
        "垂直度": PERP_TABLE,
        "对称度": SYMMETRY_TABLE,
        "圆跳动": RUNOUT_TABLE,
        "全跳动": RUNOUT_TABLE,
    }
    table = tables.get(symbol)
    if not table:
        return None
    for lo, hi, val in table:
        if lo <= abs(length_mm) < hi:
            return val
    return table[-1][2]
