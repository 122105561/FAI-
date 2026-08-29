# -*- coding: utf-8 -*-
"""生成一张含竖排（旋转 90°/-90°）标注的测试图纸 PDF。

现有 sample_drawing.pdf 的尺寸文字都是水平的，覆盖不到
"旋转 90°/-90° 竖排标注"的识别路径；本脚本补一张专门测竖排文字的图纸。
"""

from __future__ import annotations

import math
import os
import sys

import fitz


def arrow(page, tip, dx, dy, size=3.0, half=1.6):
    L = math.hypot(dx, dy) or 1.0
    ux, uy = dx / L, dy / L
    px, py = -uy, ux
    bx = tip.x - ux * size
    by = tip.y - uy * size
    page.draw_polyline(
        [tip, fitz.Point(bx + px * half, by + py * half),
         fitz.Point(bx - px * half, by - py * half)],
        fill=(0, 0, 0), width=0.3,
    )


def v_dim_rot(page, x, y0, y1, text, rotate, fontsize=11, side="right"):
    """垂直尺寸线 + 旋转文字。rotate=90 自下而上，rotate=270 自上而下。"""
    page.draw_line(fitz.Point(x, y0), fitz.Point(x, y1), color=(0, 0, 0), width=0.7)
    arrow(page, fitz.Point(x, y0), 0, 1)
    arrow(page, fitz.Point(x, y1), 0, -1)

    my = (y0 + y1) / 2.0
    if rotate == 90:
        # 文字自下而上：锚点在文字底部，向左偏移半字宽居中
        anchor = fitz.Point(x + (12 if side == "right" else -12), my + len(text) * fontsize * 0.28)
        page.insert_text(anchor, text, fontsize=fontsize, fontname="helv",
                         color=(0, 0, 0), rotate=90)
    else:  # 270，自上而下
        anchor = fitz.Point(x + (16 if side == "right" else -16), my - len(text) * fontsize * 0.28)
        page.insert_text(anchor, text, fontsize=fontsize, fontname="helv",
                         color=(0, 0, 0), rotate=270)


def h_dim(page, x0, x1, y, text, text_y=None, fontsize=10):
    page.draw_line(fitz.Point(x0, y), fitz.Point(x1, y), color=(0, 0, 0), width=0.7)
    arrow(page, fitz.Point(x0, y), 1, 0)
    arrow(page, fitz.Point(x1, y), -1, 0)
    ty = text_y if text_y is not None else y - 8
    page.insert_text(fitz.Point((x0 + x1) / 2 - len(text) * fontsize * 0.28, ty),
                     text, fontsize=fontsize, fontname="helv", color=(0, 0, 0))


def d_dim(page, x0, y0, x1, y1, text, fontsize=11):
    """任意角度（斜向）尺寸线 + 两端箭头 + 文字。"""
    import math
    page.draw_line(fitz.Point(x0, y0), fitz.Point(x1, y1), color=(0, 0, 0), width=0.7)
    arrow(page, fitz.Point(x0, y0), x1 - x0, y1 - y0)
    arrow(page, fitz.Point(x1, y1), x0 - x1, y0 - y1)
    mx, my = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    page.insert_text(fitz.Point(mx - len(text) * fontsize * 0.28, my + 14),
                     text, fontsize=fontsize, fontname="helv", color=(0, 0, 0))


def make(path: str):
    doc = fitz.open()
    page = doc.new_page(width=840, height=620)

    # ---- 零件轮廓 ----
    page.draw_rect(fitz.Rect(120, 160, 430, 430), color=(0, 0, 0), width=1.0)
    page.draw_circle(fitz.Point(275, 295), 28, color=(0, 0, 0), width=1.0)

    # ---- 竖排尺寸（旋转 90°，自下而上） ----
    v_dim_rot(page, 455, 160, 300, "88", rotate=90, side="right")
    # ---- 竖排尺寸（旋转 270°，自上而下） ----
    v_dim_rot(page, 500, 160, 300, "66", rotate=270, side="right")

    # ---- 任意角度（斜向 30°）尺寸线 ----
    d_dim(page, 150, 350, 350, 235, "75")

    # ---- 一个水平尺寸做参照 ----
    h_dim(page, 120, 430, 145, "310±0.3")

    # ---- 旋转 90° 的形位公差框（竖排框） ----
    # 竖框：厚度（短边）贴近真实横框高度，长边沿文字方向
    fr = fitz.Rect(620, 120, 642, 210)
    page.draw_rect(fr, color=(0, 0, 0), width=0.8)
    page.insert_text(fitz.Point(638, 200), "⊥ 0.05 A", fontsize=11,
                     fontname="helv", color=(0, 0, 0), rotate=90)

    # ---- 旋转 -90°（270°）的文字尺寸 ----
    page.insert_text(fitz.Point(150, 480), "Ø20±0.1", fontsize=12,
                     fontname="helv", color=(0, 0, 0), rotate=270)

    # ---- 标题栏 ----
    tb = fitz.Rect(560, 520, 810, 600)
    page.draw_rect(tb, color=(0, 0, 0), width=1.0)
    page.insert_text(fitz.Point(570, 545), "DWG: FAI-VERT-001", fontsize=9, fontname="helv")
    page.insert_text(fitz.Point(570, 580), "竖排标注测试图", fontsize=9, fontname="helv")

    doc.save(path)
    doc.close()
    print("已生成:", path)


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "test_data", "sample_vertical.pdf")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    make(out)
