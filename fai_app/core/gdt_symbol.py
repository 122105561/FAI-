# -*- coding: utf-8 -*-
"""形位公差框的矢量形状识别 + 数值格高倍 OCR。

文字转曲线的图纸里，符号是矢量图形：用形状区分 位置度/轮廓度/同轴度/
平面度/直线度 等；数值格单独高倍 OCR 找回丢掉的 0 和小数点。
"""

from __future__ import annotations

import math
import re
from collections import defaultdict

import fitz

from .ocr_backend import ocr_image_bytes


# ---------------------------------------------------------------------------
# 14 个 ASME Y14.5 / ISO 1101 形位公差符号标准参考表（含分类）。
# 来源：CTQ-extraction 的 gdt_symbols.md（github.com/Eklavya-San/CTQ-extraction）。
# 用途：作为符号分类的权威对照；GDT_CATEGORIES 可用于对识别结果做合理性校验
#（如"位置度"应属于 Location 而非 Form）。
# ---------------------------------------------------------------------------
GDT_SYMBOL_REFERENCE = {
    "⎯": ("直线度", "form"),
    "⏥": ("平面度", "form"),
    "⌯": ("圆度", "form"),
    "⌭": ("圆柱度", "form"),
    "⌒": ("线轮廓度", "profile"),
    "⌓": ("面轮廓度", "profile"),
    "⊥": ("垂直度", "orientation"),
    "∥": ("平行度", "orientation"),
    "∠": ("倾斜度", "orientation"),
    "⌖": ("位置度", "location"),
    "◎": ("同轴度", "location"),
    "⊕": ("位置度", "location"),
    "↗": ("圆跳动", "runout"),
    "⌕": ("全跳动", "runout"),
}

# 中文名 -> 分类（用于校验识别结果是否合理）
GDT_CATEGORIES = {
    "直线度": "form", "平面度": "form", "圆度": "form", "圆柱度": "form",
    "线轮廓度": "profile", "面轮廓度": "profile",
    "垂直度": "orientation", "平行度": "orientation", "倾斜度": "orientation",
    "位置度": "location", "同轴度": "location", "同心度": "location",
    "对称度": "location",
    "圆跳动": "runout", "全跳动": "runout",
}


def gdt_category_of(name: str) -> str | None:
    """返回形位公差项目名的分类（form/profile/orientation/location/runout）。"""
    if not name:
        return None
    return GDT_CATEGORIES.get(name)


def find_frames(page: fitz.Page, cache: dict | None = None) -> list:
    """从矢量线段找出形位公差框矩形。"""
    key = ("frames", page.number)
    if cache is not None and key in cache:
        return cache[key]
    from .extractor import analyze_drawings
    segs, arrows, rects = analyze_drawings(page)
    # 直接用 "re" 矩形画出的框（draw_rect）：横向框 + 竖排框都要收
    out = []
    for r in rects:
        wide = 10 <= r.width <= 220 and 6 <= r.height <= 28
        tall = 6 <= r.width <= 30 and 28 <= r.height <= 220
        if wide or tall:
            out.append(fitz.Rect(r))
    hs = [s for s in segs if s.horizontal and 8 <= s.length <= 220]
    vs = [s for s in segs if s.vertical and 8 <= s.length <= 220]
    by_y = defaultdict(list)
    for s in hs:
        by_y[round(s.p1.y, 1)].append(s)
    ys = sorted(by_y)
    for i, yi in enumerate(ys):
        for yj in ys[i + 1:]:
            h = yj - yi
            if h > 220:
                break
            if h < 6:
                continue
            for a in by_y[yi]:
                for b in by_y[yj]:
                    left = max(a.bbox.x0, b.bbox.x0)
                    right = min(a.bbox.x1, b.bbox.x1)
                    w = right - left
                    wide = 10 <= w <= 220 and 6 <= h <= 28
                    tall = 6 <= w <= 40 and 28 <= h <= 220
                    if not (wide or tall):
                        continue
                    ok_l = any(abs(v.p1.x - left) < 2.5
                               and min(v.p1.y, v.p2.y) <= yi + 2
                               and max(v.p1.y, v.p2.y) >= yj - 2 for v in vs)
                    ok_r = any(abs(v.p1.x - right) < 2.5
                               and min(v.p1.y, v.p2.y) <= yi + 2
                               and max(v.p1.y, v.p2.y) >= yj - 2 for v in vs)
                    if ok_l and ok_r:
                        out.append(fitz.Rect(left, yi, right, yj))
    uniq = []
    for r in sorted(out, key=lambda r: (r.y0, r.x0, -r.y1)):
        if not any(abs(r.x0 - u.x0) < 3 and abs(r.y0 - u.y0) < 3
                   and abs(r.x1 - u.x1) < 3 and abs(r.y1 - u.y1) < 3 for u in uniq):
            uniq.append(r)
    if cache is not None:
        cache[key] = uniq
    return uniq


def _raster_render(page: fitz.Page, rect: fitz.Rect, scale: float):
    """渲染页面区域为 BGR 图像。"""
    import cv2
    import numpy as np
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=rect, alpha=False)
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(
        pix.height, pix.width, pix.n)
    return cv2.cvtColor(img, cv2.COLOR_RGB2BGR)


def find_raster_frames(page: fitz.Page, cx: float, cy: float,
                       half: float = 110, vhalf: float = 70,
                       scale: float = 5.0) -> list:
    """在点击点附近的光栅图中找形位公差框矩形（PDF 坐标）。"""
    import cv2
    import numpy as np
    clip = fitz.Rect(cx - half, cy - vhalf, cx + half, cy + vhalf)
    img = _raster_render(page, clip, scale)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    if cv2.countNonZero(bw) < 250:   # 几乎空白区域直接跳过 Hough 扫描
        return []
    hk = cv2.getStructuringElement(cv2.MORPH_RECT, (max(3, int(6 * scale)), 2))
    hl = cv2.morphologyEx(bw, cv2.MORPH_OPEN, hk)
    vk = cv2.getStructuringElement(cv2.MORPH_RECT, (2, max(3, int(4 * scale))))
    vl = cv2.morphologyEx(bw, cv2.MORPH_OPEN, vk)
    hl_ = cv2.HoughLinesP(hl, 1, np.pi / 180, threshold=50,
                          minLineLength=int(15 * scale), maxLineGap=int(3 * scale))
    vl_ = cv2.HoughLinesP(vl, 1, np.pi / 180, threshold=30,
                          minLineLength=int(6 * scale), maxLineGap=int(3 * scale))
    hs, vs = [], []
    if hl_ is not None:
        for arr in hl_:
            x1, y1, x2, y2 = arr.reshape(-1).tolist()
            hs.append((min(x1, x2) / scale + clip.x0,
                       max(x1, x2) / scale + clip.x0,
                       (y1 + y2) / 2 / scale + clip.y0))
    if vl_ is not None:
        for arr in vl_:
            x1, y1, x2, y2 = arr.reshape(-1).tolist()
            vs.append(((x1 + x2) / 2 / scale + clip.x0,
                       min(y1, y2) / scale + clip.y0,
                       max(y1, y2) / scale + clip.y0))
    hs.sort(key=lambda t: t[2])
    frames = []
    for i in range(len(hs)):
        for j in range(i + 1, len(hs)):
            y0, y1 = hs[i][2], hs[j][2]
            h = y1 - y0
            if not (4 <= h <= 30):
                continue
            left = max(hs[i][0], hs[j][0])
            right = min(hs[i][1], hs[j][1])
            w = right - left
            if not (18 <= w <= 170):
                continue
            ok_l = any(abs(v[0] - left) < 3 and v[1] <= y0 + 3 and v[2] >= y1 - 3
                       for v in vs)
            ok_r = any(abs(v[0] - right) < 3 and v[1] <= y0 + 3 and v[2] >= y1 - 3
                       for v in vs)
            if ok_l and ok_r:
                frames.append((round(left, 1), round(y0, 1),
                               round(right, 1), round(y1, 1)))
    uniq = []
    for f in frames:
        if not any(abs(f[0] - u[0]) < 2 and abs(f[2] - u[2]) < 2
                   and abs(f[1] - u[1]) < 2 for u in uniq):
            uniq.append(f)
    return [fitz.Rect(*f) for f in uniq]


def _raster_split_cells(page: fitz.Page, frame: fitz.Rect,
                        scale: float = 12.0) -> list:
    """按贯穿上下框边的长竖线切分光栅形位公差框的格。"""
    import cv2
    import numpy as np
    x0, y0, x1, y1 = frame.x0, frame.y0, frame.x1, frame.y1
    pad = 1.5
    clip = fitz.Rect(x0 - pad, y0 - pad, x1 + pad, y1 + pad)
    img = _raster_render(page, clip, scale)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    vk = cv2.getStructuringElement(cv2.MORPH_RECT,
                                   (2, max(3, int((y1 - y0) * scale * 0.8))))
    vl = cv2.morphologyEx(bw, cv2.MORPH_OPEN, vk)
    h_px = max(1, int((y1 - y0) * scale))
    density = vl.sum(axis=0) / 255.0
    xs = []
    for cxp in range(vl.shape[1]):
        if density[cxp] >= h_px * 0.6:
            xm = cxp / scale + clip.x0
            if x0 + 1.5 < xm < x1 - 1.5:
                xs.append(xm)
    dedup = []
    for v in xs:
        if not dedup or v - dedup[-1] > 1.2:
            dedup.append(v)
    edges = [x0] + dedup + [x1]
    return [fitz.Rect(edges[i], y0, edges[i + 1], y1)
            for i in range(len(edges) - 1)]


def _ocr_rect(page: fitz.Page, rect: fitz.Rect, scale: float = 16.0) -> list:
    """渲染区域并 OCR，返回文本列表（页面坐标）。"""
    import cv2
    from .ocr_backend import ocr_image_bytes
    pad = 2.0
    clip = fitz.Rect(rect.x0 - pad, rect.y0 - pad, rect.x1 + pad, rect.y1 + pad)
    img = _raster_render(page, clip, scale)
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        return []
    return [t for t, *_ in ocr_image_bytes(buf.tobytes())]


def _raster_symbol_classify(page: fitz.Page, cell: fitz.Rect) -> str | None:
    """光栅符号格分类：◎双环→同心度；斜线簇→跳动；横竖条→垂直度/直线度等。"""
    import cv2
    import numpy as np
    import math as _math
    pad = 1.5
    scale = 24.0
    clip = fitz.Rect(cell.x0 - pad, cell.y0 - pad, cell.x1 + pad, cell.y1 + pad)
    img = _raster_render(page, clip, scale)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    h, w = bw.shape
    hk = cv2.getStructuringElement(cv2.MORPH_RECT, (max(3, int(w * 0.7)), 3))
    vk = cv2.getStructuringElement(cv2.MORPH_RECT, (3, max(3, int(h * 0.7))))
    border = (cv2.morphologyEx(bw, cv2.MORPH_OPEN, hk)
              | cv2.morphologyEx(bw, cv2.MORPH_OPEN, vk))
    sym = cv2.bitwise_and(bw, cv2.bitwise_not(border))
    n, _, stats, _ = cv2.connectedComponentsWithStats(sym, 8)
    comps = []
    for i in range(1, n):
        x, y, cw, ch, area = stats[i]
        if area < 300:
            continue
        comps.append((int(area), int(cw), int(ch)))
    squares = [c for c in comps if 0.65 <= c[1] / c[2] <= 1.5 and c[1] >= 40]
    if len(squares) >= 2:
        return "同心度"  # ◎ 内外双环
    # 斜线聚类（跳动符号）
    lines = cv2.HoughLinesP(sym, 1, np.pi / 180, threshold=15,
                            minLineLength=int(h * 0.12), maxLineGap=4)
    slants = []
    if lines is not None:
        for arr in lines:
            x1, y1, x2, y2 = arr.reshape(-1).tolist()
            L = _math.hypot(x2 - x1, y2 - y1)
            if L < h * 0.15:
                continue
            ang = abs(_math.degrees(_math.atan2(abs(y2 - y1), x2 - x1)) % 180)
            if 15 <= ang <= 75 or 105 <= ang <= 165:
                # 用角度+位置聚成不同直线
                mx, my = (x1 + x2) / 2, (y1 + y2) / 2
                rho = abs(mx * _math.cos(_math.radians(ang))
                          + my * _math.sin(_math.radians(ang)))
                if not any(abs(ang - s[0]) < 8 and abs(rho - s[2]) < 12
                           for s in slants):
                    slants.append((ang, L, rho))
    if len(slants) >= 2:
        return "全跳动"
    if len(slants) == 1:
        return "圆跳动"
    # 横竖条
    hb = sum(1 for s in slants if s[0] < 15 or s[0] > 165)
    vb = sum(1 for s in slants if 75 <= s[0] <= 105)
    if hb and vb:
        return "垂直度"
    if hb:
        return "直线度"
    return None


def recognize_raster_frame(page: fitz.Page, x: float, y: float) -> dict | None:
    """光栅图纸：识别点击点附近的形位公差框，返回
    {symbol, value, datums, rect}。找不到则返回 None。"""
    frames = find_raster_frames(page, x, y)
    if not frames:
        return None
    pt = fitz.Point(x, y)
    best = min(frames, key=lambda f: (
        abs((f.x0 + f.x1) / 2 - x) + abs((f.y0 + f.y1) / 2 - y)))
    if not fitz.Rect(best.x0 - 30, best.y0 - 30,
                     best.x1 + 30, best.y1 + 30).contains(pt):
        return None
    cells = _raster_split_cells(page, best)
    if len(cells) < 2:
        return None
    symbol = None
    value = None
    datums: list = []
    try:
        sym_tokens = _ocr_rect(page, cells[0], 20)
        for tk in sym_tokens:
            t = tk.strip()
            mapping = {
                "◎": "同心度", "○": "圆度", "⊕": "位置度", "⧉": "位置度",
                "⊥": "垂直度", "∥": "平行度", "∠": "倾斜度", "⌓": "面轮廓度",
                "⌒": "线轮廓度", "⏥": "平面度", "—": "直线度", "↗": "圆跳动",
                "⌰": "全跳动", "⌭": "圆柱度",
            }
            for ch, name in mapping.items():
                if ch in t:
                    symbol = name
                    break
            if symbol:
                break
        if not symbol:
            symbol = _raster_symbol_classify(page, cells[0])
    except Exception:
        pass
    for vcell in cells[1:2]:
        for tk in _ocr_rect(page, vcell, 20):
            v = _normalize_value_token(tk)
            if v is not None:
                value = v
                break
        if value is not None:
            break
    if value is None:
        for tk in _ocr_rect(page, best, 16):
            v = _normalize_value_token(tk)
            if v is not None:
                value = v
                break
    if value is None:
        return None
    for cell in cells[2:]:
        for tk in _ocr_rect(page, cell, 20):
            for ch in tk.strip():
                if ch.isalpha() and ch.upper() not in datums:
                    datums.append(ch.upper())
    if not datums:
        # 兜底：整框 OCR 中提取基准字母
        for tk in _ocr_rect(page, best, 16):
            for ch in tk:
                if ch.isalpha() and ch.upper() not in datums:
                    datums.append(ch.upper())
    return {"symbol": symbol, "value": abs(value),
            "datums": datums, "rect": best}


def _cell_points(page: fitz.Page, cell: fitz.Rect) -> list:
    pts = []
    for dr in page.get_drawings():
        for it in dr.get("items", []):
            op = it[0]
            if op == "l" and len(it) >= 3:
                pts += [it[1], it[2]]
            elif op == "re" and len(it) >= 2:
                r = it[1]
                pts += [r.tl, r.tr, r.br, r.bl]
            elif op == "c" and len(it) >= 5:
                pts += [it[1], it[2], it[3], it[4]]
    return [p for p in pts
            if cell.x0 <= p.x <= cell.x1 and cell.y0 <= p.y <= cell.y1]


def _circle_stats(pts: list):
    cx = sum(p.x for p in pts) / len(pts)
    cy = sum(p.y for p in pts) / len(pts)
    angles = []
    for p in pts:
        r = math.hypot(p.x - cx, p.y - cy)
        if r > 0:
            angles.append(math.degrees(math.atan2(p.y - cy, p.x - cx)) % 360)
    cov = len({int(a // 15) for a in angles}) * 15 if angles else 0
    return cov, cx, cy


def _long_segments(page: fitz.Page, cell: fitz.Rect, minlen: float = 0.15) -> list:
    segs = []
    cell = fitz.Rect(cell.x0 + 0.8, cell.y0 + 0.8, cell.x1 - 0.8, cell.y1 - 0.8)
    for dr in page.get_drawings():
        fill = dr.get("fill")
        items = dr.get("items", [])
        line_pts: list = []
        for it in items:
            if it[0] == "l" and len(it) >= 3:
                p1, p2 = it[1], it[2]
                if cell.contains(p1) and cell.contains(p2):
                    L = math.hypot(p2.x - p1.x, p2.y - p1.y)
                    if L >= minlen:
                        segs.append((p1, p2))
                line_pts += [p1, p2]
            elif it[0] == "re" and len(it) >= 2:
                r = it[1]
                for a, b in ((r.tl, r.tr), (r.tr, r.br), (r.br, r.bl), (r.bl, r.tl)):
                    if cell.contains(a) and cell.contains(b):
                        L = math.hypot(b.x - a.x, b.y - a.y)
                        if L >= minlen:
                            segs.append((a, b))
            elif it[0] == "c" and len(it) >= 5:
                # 三次贝塞尔曲线：采样成折线段（CAD 文字转曲线后符号常是贝塞尔）
                p0, p1, p2, p3 = it[1], it[2], it[3], it[4]
                prev = p0
                for k in range(1, 5):
                    t = k / 4.0
                    mt = 1.0 - t
                    x = (mt ** 3 * p0.x + 3 * mt ** 2 * t * p1.x
                         + 3 * mt * t ** 2 * p2.x + t ** 3 * p3.x)
                    y = (mt ** 3 * p0.y + 3 * mt ** 2 * t * p1.y
                         + 3 * mt * t ** 2 * p2.y + t ** 3 * p3.y)
                    cur = fitz.Point(x, y)
                    if cell.contains(prev) and cell.contains(cur):
                        L = math.hypot(cur.x - prev.x, cur.y - prev.y)
                        if L >= minlen:
                            segs.append((prev, cur))
                    prev = cur
        # 填充折线多边形：补上隐式闭合边（首点→末点），否则封闭形状被拆成开放笔画
        if fill is not None and len(line_pts) >= 4:
            a, b = line_pts[0], line_pts[-1]
            if cell.contains(a) and cell.contains(b):
                L = math.hypot(b.x - a.x, b.y - a.y)
                if L >= minlen:
                    segs.append((a, b))
    return segs


def _merge_strokes(page: fitz.Page, cell: fitz.Rect) -> list:
    """把细碎线段按端点相邻、方向连续合并成笔画，返回 [points...]。"""
    segs = _long_segments(page, cell, 0.15)
    if not segs:
        return []
    remaining = [(p1, p2) for p1, p2 in segs]
    strokes = []
    while remaining:
        p1, p2 = remaining.pop(0)
        pts = [p1, p2]
        changed = True
        while changed:
            changed = False
            for i, (a, b) in enumerate(remaining):
                for end_i, end in ((0, pts[0]), (-1, pts[-1])):
                    for aa, bb in ((a, b), (b, a)):
                        if math.hypot(aa.x - end.x, aa.y - end.y) > 1.5:
                            continue
                        # 方向连续性
                        ang_new = math.degrees(math.atan2(bb.y - aa.y, bb.x - aa.x))
                        if len(pts) >= 2:
                            if end_i == 0:
                                prev = pts[1]
                            else:
                                prev = pts[-2]
                            ang_old = math.degrees(math.atan2(end.y - prev.y, end.x - prev.x))
                            diff = abs((ang_new - ang_old + 540) % 360 - 180)
                            if diff > 30:
                                continue
                        if end_i == 0:
                            pts.insert(0, bb)
                        else:
                            pts.append(bb)
                        remaining.pop(i)
                        changed = True
                        break
                    if changed:
                        break
                if changed:
                    break
        strokes.append(pts)
    return strokes


def _raster_ring_cross(page: fitz.Page, cell: fitz.Rect):
    """栅格检测符号格：返回 (圆环占比, 中心十字占比, 是否有闭合近圆轮廓)。"""
    try:
        import cv2
        import numpy as np
    except Exception:
        return None, None
    inset = 1.5
    clip = fitz.Rect(cell.x0 + inset, cell.y0 + inset,
                     cell.x1 - inset, cell.y1 - inset)
    if clip.width < 4 or clip.height < 4:
        return None, None, False
    try:
        pix = page.get_pixmap(matrix=fitz.Matrix(24, 24), clip=clip,
                              alpha=False, colorspace=fitz.csGRAY)
    except Exception:
        return None, None, False
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
    _, bw = cv2.threshold(img, 170, 255, cv2.THRESH_BINARY_INV)
    bw = cv2.medianBlur(bw, 3)
    ys, xs = np.nonzero(bw)
    if len(xs) < 10:
        return None, None, False
    cx, cy = float(xs.mean()), float(ys.mean())
    r = np.hypot(xs - cx, ys - cy)
    rmean = float(r.mean())
    if rmean <= 0:
        return None, None, False
    ring = float(np.sum((r > 0.55 * rmean) & (r < 1.25 * rmean))) / len(xs)
    center = float(np.sum(r < 0.4 * rmean)) / len(xs)
    # 闭合近圆轮廓（真正的圆）
    has_circle = False
    contours, _ = cv2.findContours(bw, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    for c in contours:
        area = cv2.contourArea(c)
        if area < 15:
            continue
        per = cv2.arcLength(c, True)
        circ = 4 * math.pi * area / (per * per) if per else 0
        x, y, w, h = cv2.boundingRect(c)
        if circ > 0.45 and w > 8 and h > 8 and 0.6 < w / h < 1.6:
            has_circle = True
            break
    return ring, center, has_circle


def _stroke_metrics(pts: list) -> dict:
    """返回笔画特征：总长、端点距、直线度、角度、闭合、包络。"""
    L = sum(math.hypot(pts[i + 1].x - pts[i].x, pts[i + 1].y - pts[i].y)
            for i in range(len(pts) - 1))
    gap = math.hypot(pts[0].x - pts[-1].x, pts[0].y - pts[-1].y)
    xs = [p.x for p in pts]
    ys = [p.y for p in pts]
    w = max(xs) - min(xs)
    h = max(ys) - min(ys)
    straight = gap / L if L > 0 else 1.0
    ang = math.degrees(math.atan2(pts[-1].y - pts[0].y, pts[-1].x - pts[0].x)) % 180
    # 轴线方向：最远点对
    axis = 0.0
    best = 0.0
    for i in range(len(pts)):
        for j in range(i + 1, len(pts)):
            d = math.hypot(pts[j].x - pts[i].x, pts[j].y - pts[i].y)
            if d > best:
                best = d
                axis = math.degrees(math.atan2(pts[j].y - pts[i].y,
                                               pts[j].x - pts[i].x)) % 180
    return {"len": L, "gap": gap, "straight": straight, "ang": ang,
            "axis": axis, "w": w, "h": h, "closed": gap < 2.0}


def _max_turn(pts: list) -> float:
    """笔画中相邻线段的最大转向角（度）：弧线小，直角折线大。"""
    mx = 0.0
    for i in range(1, len(pts) - 1):
        a = math.degrees(math.atan2(pts[i].y - pts[i - 1].y, pts[i].x - pts[i - 1].x))
        b = math.degrees(math.atan2(pts[i + 1].y - pts[i].y, pts[i + 1].x - pts[i].x))
        d = abs((b - a + 540) % 360 - 180)
        mx = max(mx, d)
    return mx


def _total_turn(pts: list) -> float:
    """笔画累计转向（度）：直线≈0，L形≈90，弧线≈180，D形≥270。"""
    total = 0.0
    for i in range(1, len(pts) - 1):
        a = math.degrees(math.atan2(pts[i].y - pts[i - 1].y, pts[i].x - pts[i - 1].x))
        b = math.degrees(math.atan2(pts[i + 1].y - pts[i].y, pts[i + 1].x - pts[i].x))
        total += abs((b - a + 540) % 360 - 180)
    return total


def classify_symbol(page: fitz.Page, cell: fitz.Rect) -> str | None:
    """矢量笔画 + 栅格圆环/十字检测分类符号。"""
    pts = _cell_points(page, cell)
    if len(pts) < 6:
        return None

    strokes = _merge_strokes(page, cell)
    bars_h = bars_v = 0
    slanted = []
    circles = 0
    polys = 0
    arcs = []
    ring, center, has_circle = _raster_ring_cross(page, cell)

    for st in strokes:
        m = _stroke_metrics(st)
        m["cx"] = (min(p.x for p in st) + max(p.x for p in st)) / 2
        m["cy"] = (min(p.y for p in st) + max(p.y for p in st)) / 2
        if m["len"] < 2.0:
            continue
        mx = _max_turn(st)
        axis = m["axis"] % 90
        if m["closed"] and (m["w"] > 2.6 * m["h"] or m["h"] > 2.6 * m["w"]):
            # 细长条（填充长条）
            if m["w"] > m["h"]:
                bars_h += 1
            else:
                bars_v += 1
        elif m["closed"] and 0.55 <= m["w"] / m["h"] <= 1.8 and mx < 35:
            circles += 1
        elif m["closed"] and 0.55 <= m["w"] / m["h"] <= 1.8 and mx >= 35:
            polys += 1
        elif not m["closed"] and m["straight"] < 0.85:
            arcs.append(m)
        if 18 < axis < 72 and m["w"] > 2.5 and m["h"] > 2.5:
            if not any(abs(m["axis"] - s["axis"]) < 8
                       and math.hypot(m["cx"] - s["cx"], m["cy"] - s["cy"]) < 3
                       for s in slanted):
                slanted.append(m)

    # 开放笔画里的横/竖线（⏥ 平行四边形的横边是开放笔画）
    h_open = v_open = 0
    for st in strokes:
        m = _stroke_metrics(st)
        if m["len"] < 2.0:
            continue
        a = m["axis"] % 180
        if a < 15 or a > 165:
            h_open += 1
        elif 75 <= a <= 105:
            v_open += 1

    base = _baseline_below(page, cell)
    if base:
        return "面轮廓度"
    if polys:
        return "平面度"  # ⏥ 填充平行四边形
    if arcs:
        return "线轮廓度"
    if h_open >= 2 and len(slanted) >= 2:
        return "平面度"  # ⏥ 开放笔画平行四边形：上下横线 + 两侧斜线
    # 栅格圆环检测会误报（把 ⏥/⊥/∥ 等非圆形状判成圆），因此只有
    # 先排除了以上笔画特征后才用 has_circle 判圆类符号。
    if has_circle:
        if center is not None and center > 0.08:
            return "位置度"
        if circles >= 2:
            return "同轴度"
        if len(slanted) >= 2:
            return "圆柱度"
        if not (bars_h or bars_v or h_open or v_open):
            return "圆度"
    if h_open >= 1 and v_open >= 1:
        return "垂直度"
    if h_open >= 1 and len(slanted) == 0:
        return "直线度"
    if len(slanted) >= 2:
        if len(slanted) >= 4:
            return "全跳动"
        # V 形（跳动）或平行线：看两斜条中心距离
        sl2 = [m for m in slanted]
        if len(sl2) >= 2:
            # 中心距离难以直接拿，用笔画近似：同角度平行 → 平行度
            a1 = sl2[0]["ang"] % 180
            a2 = sl2[1]["ang"] % 180
            if abs(a1 - a2) < 8:
                return "平行度"
        return "圆跳动"
    return None


def _baseline_below(page: fitz.Page, cell: fitz.Rect) -> bool:
    """弧线符号下方是否有一条水平基线（面轮廓度特征）。"""
    band = fitz.Rect(cell.x0 + 1, cell.y1 - 5.5, cell.x1 + 12, cell.y1 - 0.6)
    for dr in page.get_drawings():
        for it in dr.get("items", []):
            if it[0] == "l" and len(it) >= 3:
                p1, p2 = it[1], it[2]
                if abs(p2.y - p1.y) <= 0.8:
                    if math.hypot(p2.x - p1.x, p2.y - p1.y) < 5.0:
                        continue
                    if band.intersects(fitz.Rect(min(p1.x, p2.x), min(p1.y, p2.y),
                                                  max(p1.x, p2.x), max(p1.y, p2.y))):
                        return True
    return False


def _split_cells(page: fitz.Page, frame: fitz.Rect) -> list:
    x0, y0, x1, y1 = frame.x0, frame.y0, frame.x1, frame.y1
    if frame.height > frame.width:
        # 竖排（旋转90°）框：按水平格线切成行
        hy = []
        for dr in page.get_drawings():
            for it in dr.get("items", []):
                if it[0] == "l" and len(it) >= 3:
                    p1, p2 = it[1], it[2]
                    if abs(p1.y - p2.y) < 0.8 \
                            and x0 - 1 <= min(p1.x, p2.x) <= x0 + 1.5 \
                            and x1 - 1.5 <= max(p1.x, p2.x) <= x1 + 1:
                        hy.append((p1.y + p2.y) / 2)
        hy = sorted(set(round(v, 1) for v in hy))
        hy = [v for v in hy if y0 + 2 < v < y1 - 2]
        edges = [y0] + hy + [y1]
        return [fitz.Rect(x0, edges[i], x1, edges[i + 1])
                for i in range(len(edges) - 1)]
    vx = []
    for dr in page.get_drawings():
        for it in dr.get("items", []):
            if it[0] == "l" and len(it) >= 3:
                p1, p2 = it[1], it[2]
                if abs(p1.x - p2.x) < 0.8 \
                        and y0 - 1 <= min(p1.y, p2.y) <= y0 + 1.5 \
                        and y1 - 1.5 <= max(p1.y, p2.y) <= y1 + 1:
                    vx.append((p1.x + p2.x) / 2)
    vx = sorted(set(round(v, 1) for v in vx))
    vx = [v for v in vx if x0 + 2 < v < x1 - 2]
    edges = [x0] + vx + [x1]
    return [fitz.Rect(edges[i], y0, edges[i + 1], y1)
            for i in range(len(edges) - 1)]


def _ocr_cell(page: fitz.Page, rect: fitz.Rect, scale: float = 16.0) -> list:
    """渲染区域并 OCR（自动旋转90°/-90°处理竖排文字），返回页面坐标行。"""
    try:
        import cv2
        import numpy as np
    except Exception:
        return []
    clip = fitz.Rect(rect.x0 - 2, rect.y0 - 2, rect.x1 + 2, rect.y1 + 2)
    try:
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=clip, alpha=False)
    except Exception:
        return []
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(
        pix.height, pix.width, pix.n)
    if pix.n == 4:
        img = cv2.cvtColor(img, cv2.COLOR_RGBA2BGR)
    elif pix.n == 3:
        img = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
    else:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    variants = [(img, 0),
                (cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE), 90),
                (cv2.rotate(img, cv2.ROTATE_90_COUNTERCLOCKWISE), -90)]
    H, W = img.shape[:2]
    out = []
    for arr, angle in variants:
        ok, buf = cv2.imencode(".png", arr)
        if not ok:
            continue
        res = []
        try:
            # Vision OCR 偶发空返回，重试一次
            for _ in range(2):
                res = ocr_image_bytes(buf.tobytes())
                if res:
                    break
        except Exception:
            res = []
        for text, x0, y0, x1, y1 in res:
            if angle == 0:
                ox0, oy0, ox1, oy1 = x0, y0, x1, y1
            elif angle == 90:
                ox0, oy0 = y0, H - 1 - x1
                ox1, oy1 = y1, H - 1 - x0
            else:
                ox0, oy0 = W - 1 - y1, x0
                ox1, oy1 = W - 1 - y0, x1
            out.append((text,
                        ox0 / scale + clip.x0, oy0 / scale + clip.y0,
                        ox1 / scale + clip.x0, oy1 / scale + clip.y0))
        if out and angle == 0:
            # 水平方向已读出，不再试旋转变体（减少 OCR 调用、避免节流失败）
            break
    return out


def _normalize_value_token(tk: str) -> float | None:
    tk = tk.replace("⑦", "").replace("Ø", "").replace("⌀", "").replace("O", "")
    tk = tk.replace(",", ".").strip()
    if not tk:
        return None
    if re.fullmatch(r"\d+\.\d+", tk):
        return float(tk)
    if re.fullmatch(r"0\d", tk):          # "01" -> 0.1
        return float(tk) / 10.0
    if re.fullmatch(r"00\d", tk):         # "001" -> 0.01
        return float(tk) / 100.0
    if re.fullmatch(r"\d{1,2}", tk):      # 单/双位整数，留给宽度判断
        return float(tk)
    return None


def read_frame_cells(page: fitz.Page, frame: fitz.Rect) -> dict:
    """OCR 数值格与基准格，返回 {value, datums}。"""
    cells = _split_cells(page, frame)
    value = None
    datums: list = []
    frame_texts = []
    try:
        frame_texts = [t for t, *_ in _ocr_cell(
            page, fitz.Rect(frame.x0, frame.y0, frame.x1, frame.y1), 12)]
    except Exception:
        pass
    if len(cells) >= 2:
        vcell = cells[1]
        # 数值格 OCR 受缩放影响大，多倍率尝试（控制次数，避免过多 OCR 调用拖慢识别）
        for scl in (10, 14, 20):
            tokens = [t for t, *_ in _ocr_cell(page, vcell, scl)]
            for tk in tokens:
                v = _normalize_value_token(tk)
                if v is not None:
                    value = v
                    break
            if value is not None:
                break
    if value is None:
        # 兜底：整框 OCR 中取第一个数值 token
        for tk in frame_texts:
            m = re.search(r"(\d+[.,]\d+|\d+)", tk.replace(" ", ""))
            if m:
                value = _normalize_value_token(m.group(1))
                if value is not None:
                    if len(cells) >= 2 and re.fullmatch(r"[1-9]", m.group(1)):
                        w = _ink_width(page, cells[1])
                        if w and w > 7.5:
                            value = value / 10.0
                    break
    if value is not None and 1 <= value <= 9 and float(value).is_integer() and len(cells) >= 2:
        w = _ink_width(page, cells[1])
        if w and w > 7.5:
            value = value / 10.0
    for cell in cells[2:]:
        for t, *_ in _ocr_cell(page, cell, 16):
            t2 = t.strip()
            if re.fullmatch(r"[A-F]", t2) and t2 not in datums:
                datums.append(t2)
    return {"value": value, "datums": datums, "frame_texts": frame_texts}


def _ink_width(page: fitz.Page, cell: fitz.Rect) -> float | None:
    inner = fitz.Rect(cell.x0 + 1, cell.y0 + 1, cell.x1 - 1, cell.y1 - 1)
    pts = _cell_points(page, inner)
    if not pts:
        return None
    xs = [p.x for p in pts]
    return max(xs) - min(xs)
