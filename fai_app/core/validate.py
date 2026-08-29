# -*- coding: utf-8 -*-
"""识别结果校验：用图像几何信息过滤 OCR / 矢量识别的误报。

移植自 Dimension_Extractor 的 ``apply_cad_heuristics``（
github.com/atharvayeole2023ainds-boop/Dimension_Extractor），针对本项目的
``DimItem``（PDF 页面坐标）做了适配。

核心思路：识别出的尺寸若在其位置附近没有相应的几何图形（尺寸线、箭头、
圆等），就是可疑的误识别。例如 OCR 常把标题栏里的 "Ø50"、备注文字误当成
尺寸，这些文字附近往往没有支撑它的几何图形。

设计原则（避免误删真尺寸）：
- 只有 ``source == "ocr"`` 的结果才可能被丢弃（OCR 是误报主要来源）；
  矢量来源（cluster/text/gdt/datum/bubble）已经过了几何配对，只打标注、不丢弃。
- 默认阈值较宽松，宁可少删也不要误删。
- 校验信息写入 ``item.custom["validation"]``，便于调试与 UI 展示。
"""

from __future__ import annotations

from .model import DimItem
from .preprocess import render_page


# kind -> 校验用类型；None 表示不参与几何校验（仅打标注）
_KIND_TO_DIMTYPE = {
    "linear": "linear",
    "diameter": "diameter",
    "radius": "radius",
    "thread": "thread",
    "angle": "angular",
    "chamfer": "chamfer",
    "fit": "linear",
    "roughness": "roughness",
    "gdt": "gdt",
}


def _pixel_rect(item: DimItem, page, img_w: int, img_h: int, scale: float):
    """把 DimItem 的页面坐标矩形换算成像素矩形（图像坐标系，原点左上）。

    页面有旋转时不精确，直接返回 None，调用方降级为文本校验。
    """
    if getattr(page, "rotation", 0) not in (0, 360):
        return None
    rect = page.rect
    x0 = int((item.x0 - rect.x0) * scale)
    x1 = int((item.x1 - rect.x0) * scale)
    y1 = int((rect.y1 - item.y0) * scale)  # PDF y 向上，图像 y 向下
    y0 = int((rect.y1 - item.y1) * scale)
    x0 = max(0, min(img_w, x0))
    x1 = max(0, min(img_w, x1))
    y0 = max(0, min(img_h, y0))
    y1 = max(0, min(img_h, y1))
    if x1 <= x0 or y1 <= y0:
        return None
    return (x0, y0, x1, y1)


def _edge_density(edges, x0, y0, x1, y1) -> float:
    h, w = edges.shape
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(w, x1), min(h, y1)
    if x1 <= x0 or y1 <= y0:
        return 0.0
    region = edges[y0:y1, x0:x1]
    return float(region.sum()) / (255.0 * region.size)


def _circle_near(gray, x0, y0, x1, y1) -> bool:
    """在给定区域里用 HoughCircles 找圆（矢量圆渲染成细环也能检出）。"""
    cv2, _ = _cv2_np()
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    half = max(20, (x1 - x0), (y1 - y0))
    x0c = max(0, int(cx - half))
    y0c = max(0, int(cy - half))
    x1c = min(gray.shape[1], int(cx + half))
    y1c = min(gray.shape[0], int(cy + half))
    roi = gray[y0c:y1c, x0c:x1c]
    if roi.size == 0:
        return False
    roi = cv2.medianBlur(roi, 5)
    # 半径范围：取区域短边的 1/8 ~ 1/2
    short = min(roi.shape[:2])
    rmin = max(4, short // 8)
    rmax = max(rmin + 2, short // 2)
    try:
        circles = cv2.HoughCircles(
            roi, cv2.HOUGH_GRADIENT, dp=1.2, minDist=short,
            param1=100, param2=30, minRadius=rmin, maxRadius=rmax,
        )
    except Exception:
        return False
    return circles is not None


def _cv2_np():
    import cv2
    import numpy as np
    return cv2, np


def _check_item(item: DimItem, edges, gray, page, img_w: int, img_h: int,
                scale: float):
    """对单个识别项做启发式校验。

    返回 ``(confidence, reasons, hard_reject)``。confidence 从 1.0 起，
    每命中一条可疑规则就乘以惩罚系数；hard_reject 表示证据确凿的误报。
    """
    reasons: list = []
    confidence = 1.0

    dtyp = _KIND_TO_DIMTYPE.get(item.kind)
    spec = (item.spec or "").replace(" ", "")
    nominal = item.nominal

    # ---- 几何邻近性：尺寸位置附近是否有图形（尺寸线/箭头/圆） ----
    rect = _pixel_rect(item, page, img_w, img_h, scale)
    if rect is not None:
        x0, y0, x1, y1 = rect
        # 在文字框外扩一圈，检测"支撑该尺寸"的线条
        pad_x = max(20, (x1 - x0))
        pad_y = max(20, (y1 - y0))
        density = _edge_density(
            edges, x0 - pad_x, y0 - pad_y, x1 + pad_x, y1 + pad_y)
        if density < 0.01:
            confidence *= 0.3
            reasons.append("附近无几何图形")
    else:
        # 旋转页面降级：跳过几何邻近检查
        density = None

    # ---- 直径必须有圆支撑 ----
    if dtyp == "diameter" and rect is not None:
        if not _circle_near(gray, *rect):
            confidence *= 0.4
            reasons.append("Ø 附近未检出圆")

    # ---- 符号一致性（纯文本，零风险） ----
    if dtyp == "angular" and "°" not in spec:
        confidence *= 0.3
        reasons.append("角度缺少 °")
    if dtyp == "chamfer" and not any(c in spec for c in ("C", "c", "×", "x")):
        confidence *= 0.3
        reasons.append("倒角缺少 C/×")
    if dtyp == "thread" and not spec.upper().startswith("M"):
        confidence *= 0.5
        reasons.append("螺纹缺少 M 前缀")

    # ---- 比例合理性：数值离谱（OCR 多读位数） ----
    if nominal is not None:
        if abs(nominal) > 100000:
            confidence *= 0.3
            reasons.append("数值异常大")
        elif nominal < 0 and dtyp not in ("linear", "gdt"):
            # 直径/半径/角度等不该为负
            confidence *= 0.5
            reasons.append("数值为负")

    confidence = round(min(confidence, 0.99), 3)

    # ---- 硬误报：OCR 来源 + 无任何几何支撑 + 数值也异常 ----
    hard_reject = False
    if item.source == "ocr" and density is not None and density < 0.005:
        if nominal is not None and (abs(nominal) > 100000 or nominal < 0):
            hard_reject = True
            reasons.append("硬误报：无几何+数值异常")

    return confidence, reasons, hard_reject


def validate_page(page, items: list, scale: float = 2.0,
                  min_confidence: float = 0.3):
    """校验一页的识别结果。

    返回 ``(kept, dropped)``。只有 OCR 来源且置信度低于阈值的项才会被丢弃；
    矢量来源的项只写入 ``item.custom["validation"]`` 标注，不丢弃。
    """
    cv2, _ = _cv2_np()

    kept: list = []
    dropped: list = []

    # 只对可能存在误报的几何/尺寸类型做渲染；纯 datum/other 直接放行
    need_render = any(
        (_KIND_TO_DIMTYPE.get(i.kind) is not None and i.source == "ocr")
        for i in items
    )
    if need_render:
        try:
            img, actual_scale = render_page(page, scale)
        except Exception:
            return items, []
    else:
        img, actual_scale = None, scale

    if img is not None:
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        edges = cv2.Canny(gray, 50, 150)
        img_h, img_w = gray.shape[:2]
    else:
        gray = edges = None
        img_h = img_w = 0

    for item in items:
        dtyp = _KIND_TO_DIMTYPE.get(item.kind)
        if dtyp is None or (img is None and item.source != "ocr"):
            # 无渲染能力时放行
            kept.append(item)
            continue

        confidence, reasons, hard_reject = _check_item(
            item, edges, gray, page, img_w, img_h, actual_scale)

        item.custom.setdefault("validation", {
            "confidence": confidence,
            "reasons": reasons,
            "hard_reject": hard_reject,
        })

        if item.source == "ocr" and (hard_reject or confidence < min_confidence):
            dropped.append(item)
        else:
            kept.append(item)

    return kept, dropped


def validate_document(doc, items: list, scale: float = 2.0,
                      min_confidence: float = 0.3):
    """对整个文档的识别结果做校验。``items`` 里的 ``page`` 为 1-based 页码。"""
    by_page: dict = {}
    for it in items:
        by_page.setdefault(it.page, []).append(it)

    kept: list = []
    dropped: list = []
    for pageno in sorted(by_page):
        page_items = by_page[pageno]
        if doc is None or pageno < 1 or pageno > doc.page_count:
            kept.extend(page_items)
            continue
        page = doc[pageno - 1]
        k, d = validate_page(page, page_items, scale=scale,
                             min_confidence=min_confidence)
        kept.extend(k)
        dropped.extend(d)
    return kept, dropped
