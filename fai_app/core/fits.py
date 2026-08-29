# -*- coding: utf-8 -*-
"""ISO 286 公差配合查表（IT 等级 + 常用基本偏差）。"""

from __future__ import annotations

# IT 等级公差值（µm）: 尺寸区间 (低, 高) -> {IT5..IT17 对应索引}
_IT_GRADES = {
    "5": 4, "6": 6, "7": 10, "8": 14, "9": 25,
    "10": 40, "11": 60, "12": 100, "13": 140,
    "14": 250, "15": 400, "16": 600, "17": 1000,
}

_IT_TABLE = [
    (0, 3, (4, 6, 10, 14, 25, 40, 60, 100, 140, 250, 400, 600, 1000)),
    (3, 6, (5, 8, 12, 18, 30, 48, 75, 120, 180, 300, 480, 750, 1200)),
    (6, 10, (6, 9, 15, 22, 36, 58, 90, 150, 220, 360, 580, 900, 1500)),
    (10, 18, (8, 11, 18, 27, 43, 70, 110, 180, 270, 430, 700, 1100, 1800)),
    (18, 30, (9, 13, 21, 33, 52, 84, 130, 210, 330, 520, 840, 1300, 2100)),
    (30, 50, (11, 16, 25, 39, 62, 100, 160, 250, 390, 620, 1000, 1600, 2500)),
    (50, 80, (13, 19, 30, 46, 74, 120, 190, 300, 460, 740, 1200, 1900, 3000)),
    (80, 120, (15, 22, 35, 54, 87, 140, 220, 350, 540, 870, 1400, 2200, 3500)),
    (120, 180, (18, 25, 40, 63, 100, 160, 250, 400, 630, 1000, 1600, 2500, 4000)),
    (180, 250, (20, 29, 46, 72, 115, 185, 290, 460, 720, 1150, 1850, 2900, 4600)),
    (250, 315, (23, 32, 52, 81, 130, 210, 320, 520, 810, 1300, 2100, 3200, 5400)),
    (315, 400, (25, 36, 57, 89, 140, 230, 360, 570, 890, 1400, 2300, 3600, 6300)),
    (400, 500, (27, 40, 63, 97, 155, 250, 400, 630, 970, 1550, 2500, 4000, 7000)),
]

_IT_INDEX = {f"IT{it}": i for i, it in enumerate(range(5, 18))}

# 孔的基本偏差 EI（µm）：A..H（H 全为 0）
_HOLE_EI = {
    "A": (270, 270, 280, 290, 300, 310, 320, 340, 380, 430, 480, 540, 600),
    "B": (140, 140, 150, 150, 160, 170, 180, 200, 230, 260, 290, 320, 360),
    "C": (60, 70, 80, 95, 110, 120, 130, 150, 180, 200, 220, 240, 260),
    "D": (20, 30, 40, 50, 65, 80, 100, 120, 145, 170, 190, 210, 230),
    "E": (14, 20, 25, 32, 40, 50, 60, 72, 85, 100, 110, 125, 135),
    "F": (6, 10, 13, 16, 20, 25, 30, 36, 43, 50, 56, 62, 68),
    "G": (2, 4, 5, 6, 7, 9, 10, 12, 14, 15, 17, 18, 20),
    "H": (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
}

# 轴的基本偏差 es（µm）：a..h（h 全为 0；js 对称）
_SHAFT_ES = {
    "a": (-270, -270, -280, -290, -300, -310, -320, -340, -380, -430, -480, -540, -600),
    "b": (-140, -140, -150, -150, -160, -170, -180, -200, -230, -260, -290, -320, -360),
    "c": (-60, -70, -80, -95, -110, -120, -130, -150, -180, -200, -220, -240, -260),
    "d": (-20, -30, -40, -50, -65, -80, -100, -120, -145, -170, -190, -210, -230),
    "e": (-14, -20, -25, -32, -40, -50, -60, -72, -85, -100, -110, -125, -135),
    "f": (-6, -10, -13, -16, -20, -25, -30, -36, -43, -50, -56, -62, -68),
    "g": (-2, -4, -5, -6, -7, -9, -10, -12, -14, -15, -17, -18, -20),
    "h": (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
}

# 轴的 ei（µm）：k..u
_SHAFT_EI = {
    "k": (0, 1, 1, 1, 2, 2, 2, 3, 3, 4, 4, 4, 5),
    "n": (4, 8, 10, 12, 15, 17, 20, 23, 27, 31, 34, 37, 40),
    "p": (6, 12, 15, 18, 22, 26, 32, 37, 43, 50, 56, 62, 68),
    "r": (10, 15, 19, 23, 28, 34, 41, 48, 60, 73, 87, 98, 112),
    "s": (14, 19, 23, 28, 35, 43, 53, 64, 79, 97, 114, 132, 150),
    "u": (18, 23, 28, 33, 41, 51, 60, 71, 91, 111, 131, 151, 171),
}


def _size_index(size_mm: float) -> int:
    for i, (lo, hi, _) in enumerate(_IT_TABLE):
        if (lo < size_mm <= hi) or (lo == 0 and size_mm <= hi):
            return i
    if size_mm >= 500:
        raise ValueError("超出 ISO 286 查表范围（>500mm）")
    raise ValueError("尺寸过小（<0mm）")


def _it_value(size_mm: float, it_label: str) -> float | None:
    """返回 IT 等级公差值（mm）。it_label 如 '7' 或 'IT7'。"""
    it = it_label.upper().removeprefix("IT")
    key = f"IT{it}"
    if key not in _IT_INDEX:
        return None
    try:
        idx = _size_index(size_mm)
    except ValueError:
        return None
    vals = _IT_TABLE[idx][2]
    return vals[_IT_INDEX[key]] / 1000.0


def hole_tolerance(size_mm: float, letter: str, it_label: str) -> tuple[float, float] | None:
    """孔配合：返回 (上偏差mm, 下偏差mm)。支持 A..H、Js。"""
    upper = letter.upper()
    if upper == "JS":
        it = _it_value(size_mm, it_label)
        if it is None:
            return None
        half = round(it / 2, 6)
        return (half, -half)
    if upper not in _HOLE_EI:
        return None
    it = _it_value(size_mm, it_label)
    if it is None:
        return None
    try:
        idx = _size_index(size_mm)
    except ValueError:
        return None
    ei = _HOLE_EI[upper][idx] / 1000.0
    es = ei + it
    return (round(es, 6), round(ei, 6))


def shaft_tolerance(size_mm: float, letter: str, it_label: str) -> tuple[float, float] | None:
    """轴配合：返回 (上偏差mm, 下偏差mm)。支持 a..h、js、k..u。"""
    low = letter.lower()
    it = _it_value(size_mm, it_label)
    if it is None:
        return None
    try:
        idx = _size_index(size_mm)
    except ValueError:
        return None
    if low == "js":
        half = round(it / 2, 6)
        return (half, -half)
    if low in _SHAFT_ES:
        es = _SHAFT_ES[low][idx] / 1000.0
        ei = es - it
        return (round(es, 6), round(ei, 6))
    if low in _SHAFT_EI:
        ei = _SHAFT_EI[low][idx] / 1000.0
        es = ei + it
        return (round(es, 6), round(ei, 6))
    return None


def fit_tolerance(size_mm: float, letter: str, it_label: str) -> tuple[float, float] | None:
    """根据字母大小写自动选择孔或轴。"""
    if letter.isupper():
        return hole_tolerance(size_mm, letter, it_label)
    return shaft_tolerance(size_mm, letter, it_label)


SUPPORTED_FIT_LETTERS = (
    "A B C D E F G H Js JS K M N P R S U k n p r s u a b c d e f g h js js"
).split()

SUPPORTED_FIT_LETTERS = tuple(dict.fromkeys(SUPPORTED_FIT_LETTERS))
