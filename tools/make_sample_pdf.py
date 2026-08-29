# -*- coding: utf-8 -*-
"""生成一张模拟机械图纸 PDF，用于测试识别效果。"""

from __future__ import annotations

import os
import sys

import fitz


def arrow(page, tip, dx, dy, size=3.0, half=1.6):
    """在 tip 处画一个指向 (dx,dy) 方向的实心三角箭头。"""
    import math
    L = math.hypot(dx, dy) or 1.0
    ux, uy = dx / L, dy / L
    px, py = -uy, ux
    base_x = tip.x - ux * size
    base_y = tip.y - uy * size
    p1 = fitz.Point(base_x + px * half, base_y + py * half)
    p2 = fitz.Point(base_x - px * half, base_y - py * half)
    page.draw_polyline([tip, p1, p2], fill=(0, 0, 0), width=0.3)


def h_dim(page, x0, x1, y, text, text_y=None, fontsize=10):
    """水平线性尺寸线 + 两端箭头 + 文字。"""
    page.draw_line(fitz.Point(x0, y), fitz.Point(x1, y), color=(0, 0, 0), width=0.7)
    arrow(page, fitz.Point(x0, y), 1, 0)
    arrow(page, fitz.Point(x1, y), -1, 0)
    ty = text_y if text_y is not None else y - 8
    page.insert_text(fitz.Point((x0 + x1) / 2 - len(text) * fontsize * 0.28, ty), text,
                     fontsize=fontsize, fontname="helv", color=(0, 0, 0))


def v_dim(page, y0, y1, x, text, text_x=None, fontsize=10):
    """垂直线性尺寸线 + 两端箭头 + 文字。"""
    page.draw_line(fitz.Point(x, y0), fitz.Point(x, y1), color=(0, 0, 0), width=0.7)
    arrow(page, fitz.Point(x, y0), 0, 1)
    arrow(page, fitz.Point(x, y1), 0, -1)
    tx = text_x if text_x is not None else x + 6
    page.insert_text(fitz.Point(tx, (y0 + y1) / 2 + 3), text,
                     fontsize=fontsize, fontname="helv", color=(0, 0, 0))


def leader(page, p0, p1, text, text_anchor, fontsize=10):
    """引线 + 单箭头 + 文字。"""
    page.draw_line(p0, p1, color=(0, 0, 0), width=0.6)
    arrow(page, p1, p1.x - p0.x, p1.y - p0.y)
    page.insert_text(text_anchor, text, fontsize=fontsize, fontname="helv", color=(0, 0, 0))


def make(path: str):
    doc = fitz.open()
    page = doc.new_page(width=840, height=620)

    # ---- 零件轮廓 ----
    page.draw_rect(fitz.Rect(120, 160, 430, 430), color=(0, 0, 0), width=1.0)
    page.draw_circle(fitz.Point(275, 295), 28, color=(0, 0, 0), width=1.0)
    page.draw_circle(fitz.Point(170, 220), 6, color=(0, 0, 0), width=0.8)
    page.draw_circle(fitz.Point(170, 360), 6, color=(0, 0, 0), width=0.8)
    page.draw_rect(fitz.Rect(360, 250, 430, 340), color=(0, 0, 0), width=1.0)
    page.draw_line(fitz.Point(120, 430), fitz.Point(158, 430), color=(0, 0, 0), width=1.0)
    page.draw_line(fitz.Point(158, 430), fitz.Point(158, 398), color=(0, 0, 0), width=1.0)

    # ---- 尺寸标注 ----
    h_dim(page, 120, 430, 145, "310±0.3")
    h_dim(page, 120, 430, 465, "310")
    # 堆叠公差：+0.025 / 0 在 47 上下
    page.draw_line(fitz.Point(500, 430), fitz.Point(680, 430), color=(0, 0, 0), width=0.7)
    arrow(page, fitz.Point(500, 430), 1, 0)
    arrow(page, fitz.Point(680, 430), -1, 0)
    page.insert_text(fitz.Point(555, 424), "+0.025", fontsize=9, fontname="helv")
    page.insert_text(fitz.Point(575, 440), "47", fontsize=9, fontname="helv")
    page.insert_text(fitz.Point(565, 454), "0", fontsize=9, fontname="helv")
    v_dim(page, 160, 430, 455, "270")
    leader(page, fitz.Point(275 + 28, 295), fitz.Point(500, 380),
           "Ø50H7", fitz.Point(500, 378))
    leader(page, fitz.Point(275, 295 - 28), fitz.Point(505, 330),
           "Ø28±0.05", fitz.Point(505, 328))
    leader(page, fitz.Point(170 + 6, 220), fitz.Point(330, 180),
           "2×Ø12", fitz.Point(330, 178))
    leader(page, fitz.Point(360, 340), fitz.Point(500, 500),
           "R70", fitz.Point(500, 498))
    leader(page, fitz.Point(430, 410), fitz.Point(510, 560),
           "M6×1-6H", fitz.Point(510, 558))
    page.insert_text(fitz.Point(640, 480), "45°", fontsize=10, fontname="helv")
    page.insert_text(fitz.Point(700, 500), "C1.5", fontsize=10, fontname="helv")

    # ---- 形位公差框 ----
    f1 = fitz.Rect(560, 60, 680, 80)
    page.draw_rect(f1, color=(0, 0, 0), width=0.8)
    page.insert_text(fitz.Point(568, 74), "Ø0.05 A B", fontsize=10, fontname="helv")
    f2 = fitz.Rect(560, 95, 650, 115)
    page.draw_rect(f2, color=(0, 0, 0), width=0.8)
    page.insert_text(fitz.Point(568, 109), "0.1 A", fontsize=10, fontname="helv")
    f3 = fitz.Rect(560, 130, 660, 150)
    page.draw_rect(f3, color=(0, 0, 0), width=0.8)
    page.insert_text(fitz.Point(568, 144), "0.05", fontsize=10, fontname="helv")

    # ---- 基准符号 ----
    d1 = fitz.Rect(700, 60, 716, 76)
    page.draw_rect(d1, color=(0, 0, 0), width=0.8)
    page.insert_text(fitz.Point(703, 73), "A", fontsize=9, fontname="helv")
    tri = [fitz.Point(708, 80), fitz.Point(702, 92), fitz.Point(714, 92)]
    page.draw_polyline(tri, fill=(0, 0, 0), width=0.3)
    page.draw_line(fitz.Point(708, 92), fitz.Point(708, 105), color=(0, 0, 0), width=0.7)

    d2 = fitz.Rect(700, 130, 716, 146)
    page.draw_rect(d2, color=(0, 0, 0), width=0.8)
    page.insert_text(fitz.Point(703, 143), "B", fontsize=9, fontname="helv")
    tri2 = [fitz.Point(708, 150), fitz.Point(702, 162), fitz.Point(714, 162)]
    page.draw_polyline(tri2, fill=(0, 0, 0), width=0.3)
    page.draw_line(fitz.Point(708, 162), fitz.Point(708, 175), color=(0, 0, 0), width=0.7)

    # ---- 标题栏 ----
    tb = fitz.Rect(560, 520, 810, 600)
    page.draw_rect(tb, color=(0, 0, 0), width=1.0)
    page.draw_line(fitz.Point(560, 560), fitz.Point(810, 560), color=(0, 0, 0), width=0.5)
    page.draw_line(fitz.Point(560, 585), fitz.Point(810, 585), color=(0, 0, 0), width=0.5)
    page.draw_line(fitz.Point(700, 520), fitz.Point(700, 560), color=(0, 0, 0), width=0.5)
    page.draw_line(fitz.Point(750, 560), fitz.Point(750, 600), color=(0, 0, 0), width=0.5)
    page.insert_text(fitz.Point(570, 540), "DWG: FAI-TEST-001", fontsize=9, fontname="helv")
    page.insert_text(fitz.Point(710, 540), "REV: A", fontsize=9, fontname="helv")
    page.insert_text(fitz.Point(570, 578), "材料: AL6061", fontsize=9, fontname="helv")
    page.insert_text(fitz.Point(760, 578), "1:1", fontsize=9, fontname="helv")
    page.insert_text(fitz.Point(570, 596), "未注公差: ISO 2768-mK", fontsize=9, fontname="helv")
    page.insert_text(fitz.Point(710, 596), "2026-08-12", fontsize=9, fontname="helv")

    doc.save(path)
    doc.close()
    print("已生成:", path)


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "test_data", "sample_drawing.pdf")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    make(out)
