# -*- coding: utf-8 -*-
"""PDF 尺寸标注识别引擎。

策略：
1. 从矢量 PDF 提取文本 span 与矢量图元（线、箭头、矩形）；
2. 由“尺寸线 + 两端箭头”构成尺寸簇，把附近文本配对成尺寸标注；
3. 识别形位公差框格（矩形 + 符号/数值/基准字母）与基准符号；
4. 纯文本兜底（带 Ø/±/R/M/° 等强标记，或两边有尺寸界线夹着的数字）；
5. 对未注公差项按 ISO 2768 自动赋予公差。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

import fitz

from . import fits
from .iso2768 import angle_tolerance, geometric_tolerance, linear_tolerance, radius_tolerance
from .model import DimItem
from .parser import (
    GDT_SYMBOLS,
    is_gdt_frame_text_strict,
    looks_like_dimension_text,
    norm_text,
    parse_dimension_text,
    parse_gdt_frame_text,
    is_gdt_frame_text,
)


@dataclass
class Span:
    text: str
    bbox: fitz.Rect
    font: str = ""
    size: float = 0.0
    dir: tuple = (1.0, 0.0)   # 文字方向余弦（PDF 坐标，用于斜向标注转正）

    @property
    def cx(self) -> float:
        return (self.bbox.x0 + self.bbox.x1) / 2.0

    @property
    def cy(self) -> float:
        return (self.bbox.y0 + self.bbox.y1) / 2.0


@dataclass
class Segment:
    p1: fitz.Point
    p2: fitz.Point

    @property
    def length(self) -> float:
        return math.hypot(self.p2.x - self.p1.x, self.p2.y - self.p1.y)

    @property
    def horizontal(self) -> bool:
        return abs(self.p2.y - self.p1.y) <= max(0.8, self.length * 0.015)

    @property
    def vertical(self) -> bool:
        return abs(self.p2.x - self.p1.x) <= max(0.8, self.length * 0.015)

    @property
    def bbox(self) -> fitz.Rect:
        return fitz.Rect(min(self.p1.x, self.p2.x), min(self.p1.y, self.p2.y),
                         max(self.p1.x, self.p2.x), max(self.p1.y, self.p2.y))

    @property
    def key(self) -> tuple:
        b = self.bbox
        return (round(b.x0, 1), round(b.y0, 1), round(b.x1, 1), round(b.y1, 1))


@dataclass
class Arrow:
    points: list
    centroid: fitz.Point
    tip: fitz.Point
    size: float = 0.0

    @property
    def direction(self) -> tuple[float, float]:
        dx = self.tip.x - self.centroid.x
        dy = self.tip.y - self.centroid.y
        d = math.hypot(dx, dy) or 1.0
        return (dx / d, dy / d)


@dataclass
class Cluster:
    seg: Segment
    arrows: list
    bbox: fitz.Rect

    @property
    def key(self) -> tuple:
        return self.seg.key


def extract_spans(page: fitz.Page) -> list:
    spans: list = []
    raw = page.get_text("rawdict")
    for block in raw.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                text = span.get("text") or "".join(
                    ch.get("c", "") for ch in span.get("chars", [])
                )
                if not text.strip():
                    continue
                spans.append(Span(
                    text=text,
                    bbox=fitz.Rect(span["bbox"]),
                    font=span.get("font", ""),
                    size=span.get("size", 0.0),
                    dir=tuple(line.get("dir", (1.0, 0.0))),
                ))
    return spans


def _polygon_area(pts) -> float:
    if len(pts) < 3:
        return 0.0
    s = 0.0
    for i in range(len(pts)):
        p1, p2 = pts[i], pts[(i + 1) % len(pts)]
        s += p1.x * p2.y - p2.x * p1.y
    return abs(s) / 2.0


def _polygon_centroid(pts) -> fitz.Point:
    if not pts:
        return fitz.Point(0, 0)
    return fitz.Point(sum(p.x for p in pts) / len(pts), sum(p.y for p in pts) / len(pts))


def _arrow_tip(pts) -> fitz.Point:
    """三角形箭头：尖端为离另两点连线最远的顶点。"""
    if len(pts) == 2:
        return max(pts, key=lambda p: p.x * p.x + p.y * p.y)
    best, best_d = pts[0], -1.0
    for i, tip in enumerate(pts):
        others = [p for j, p in enumerate(pts) if j != i]
        if len(others) < 2:
            continue
        (a, b) = others[:2]
        vx, vy = b.x - a.x, b.y - a.y
        L = math.hypot(vx, vy) or 1.0
        dist = abs((tip.x - a.x) * vy - (tip.y - a.y) * vx) / L
        if dist > best_d:
            best, best_d = tip, dist
    return best


def analyze_drawings(page: fitz.Page, min_len: float = 10.0) -> tuple:
    """返回 (segments, arrows, rects)。"""
    segments: list = []
    arrows: list = []
    rects: list = []
    seen_segs = set()

    for dr in page.get_drawings():
        items = dr.get("items", [])
        fill = dr.get("fill")
        stroke = dr.get("color")
        points: list = []

        for it in items:
            try:
                op = it[0]
                if op == "l" and len(it) >= 3:
                    p1, p2 = it[1], it[2]
                    points += [p1, p2]
                    if fill is None:  # 实心多边形（箭头等）的边不作为尺寸线
                        seg = Segment(p1, p2)
                        if seg.length >= min_len and seg.key not in seen_segs:
                            seen_segs.add(seg.key)
                            segments.append(seg)
                elif op == "re" and len(it) >= 2:
                    r = it[1]
                    rects.append(fitz.Rect(r))
                    if r.width <= 3.0 and r.height >= min_len:
                        seg = Segment(fitz.Point(r.x0, r.y0), fitz.Point(r.x0, r.y1))
                        if seg.key not in seen_segs:
                            seen_segs.add(seg.key)
                            segments.append(seg)
                    elif r.height <= 3.0 and r.width >= min_len:
                        seg = Segment(fitz.Point(r.x0, r.y0), fitz.Point(r.x1, r.y0))
                        if seg.key not in seen_segs:
                            seen_segs.add(seg.key)
                            segments.append(seg)
                    points += [r.tl, r.tr, r.br, r.bl]
                elif op == "c" and len(it) >= 5:
                    points += [it[1], it[2], it[3], it[4]]
                elif op == "qu" and len(it) >= 2:
                    q = it[1]
                    try:
                        points += [q.ul, q.ur, q.ll, q.lr]
                    except AttributeError:
                        points += list(q)[:4]
            except Exception:
                # 遇到不认识的绘图指令直接跳过，不影响整页识别
                continue

        # 小面积填充多边形 -> 箭头（先去重顶点）
        if fill is not None and len(points) >= 3:
            uniq = []
            seen_pt = set()
            for p in points:
                k = (round(p.x, 2), round(p.y, 2))
                if k not in seen_pt:
                    seen_pt.add(k)
                    uniq.append(p)
            if len(uniq) < 3:
                continue
            area = _polygon_area(uniq)
            if 1.0 <= area <= 400.0:
                centroid = _polygon_centroid(uniq)
                tip = _arrow_tip(uniq)
                arrows.append(Arrow(uniq, centroid, tip, area))

    return segments, arrows, rects


def _arrow_near(arrow: Arrow, pt: fitz.Point, dist: float = 8.0) -> bool:
    return math.hypot(arrow.centroid.x - pt.x, arrow.centroid.y - pt.y) <= dist


def build_clusters(segments: list, arrows: list) -> list:
    clusters: list = []
    seen = set()
    for seg in segments:
        e1, e2 = seg.p1, seg.p2
        n1 = [a for a in arrows if _arrow_near(a, e1)]
        n2 = [a for a in arrows if _arrow_near(a, e2)]
        near = n1 + n2
        if not near:
            continue
        if not (seg.horizontal or seg.vertical):
            # 斜向尺寸线：两端都要有箭头，避免把单箭头引线/轮廓线误判成尺寸线
            if not (n1 and n2):
                continue
        b = seg.bbox
        # 箭头朝向判断：线性尺寸箭头指向线内侧
        good = []
        cx = (b.x0 + b.x1) / 2.0
        cy = (b.y0 + b.y1) / 2.0
        for a in near:
            tx, ty = a.direction
            to_c = (cx - a.centroid.x, cy - a.centroid.y)
            d = math.hypot(*to_c) or 1.0
            dot = (tx * to_c[0] + ty * to_c[1]) / d
            if dot > -0.2:  # 朝向中心或允许一点偏差
                good.append(a)
        if not good:
            good = near
        cluster_bbox = fitz.Rect(b.x0 - 15, b.y0 - 35, b.x1 + 15, b.y1 + 35)
        key = seg.key
        if key not in seen:
            seen.add(key)
            clusters.append(Cluster(seg, good, cluster_bbox))
    return clusters


def _rect_from_lines(segments: list) -> list:
    """由四条边组成的矩形（形位公差框常这样画）。"""
    h = [s for s in segments if s.horizontal and s.length >= 4]
    v = [s for s in segments if s.vertical and s.length >= 4]
    out = []
    for i in range(len(h)):
        for j in range(i + 1, len(h)):
            a, b = h[i], h[j]
            if abs(a.p1.y - b.p1.y) > 0.5 or abs(a.p2.y - b.p2.y) > 0.5:
                continue
            y = (a.p1.y + b.p1.y) / 2.0
            x0 = min(a.p1.x, a.p2.x, b.p1.x, b.p2.x)
            x1 = max(a.p1.x, a.p2.x, b.p1.x, b.p2.x)
            w = x1 - x0
            if not (4 <= w <= 180):
                continue
            # 找左右竖边
            ok = False
            for sv in v:
                vx = sv.p1.x
                if abs(vx - x0) < 2.0 or abs(vx - x1) < 2.0:
                    if sv.p1.y <= y + 0.5 and sv.p2.y >= y + 10:
                        ok = True
                        break
            if ok:
                out.append(fitz.Rect(x0, y, x1, y + 4))
    return out


def _spans_in_rect(spans: list, r: fitz.Rect, pad: float = 1.0) -> list:
    rr = fitz.Rect(r.x0 - pad, r.y0 - pad, r.x1 + pad, r.y1 + pad)
    return [s for s in spans if rr.contains(s.bbox) or rr.intersects(s.bbox)]


def _point_seg_dist(px: float, py: float, seg: Segment) -> tuple[float, float]:
    """点到线段的 (垂直距离, 投影参数 t)。t 在 [0,1] 内表示投影落在线段上。"""
    dx = seg.p2.x - seg.p1.x
    dy = seg.p2.y - seg.p1.y
    L2 = dx * dx + dy * dy
    if L2 < 1e-9:
        return math.hypot(px - seg.p1.x, py - seg.p1.y), 0.5
    t = ((px - seg.p1.x) * dx + (py - seg.p1.y) * dy) / L2
    tc = max(0.0, min(1.0, t))
    cx = seg.p1.x + tc * dx
    cy = seg.p1.y + tc * dy
    return math.hypot(px - cx, py - cy), t


def _cluster_texts(spans: list, cluster: Cluster, settings) -> tuple:
    """把尺寸簇附近的文本组装成 (主文本, 附加文本列表)。

    对任意角度的尺寸线通用：用点到线段的垂直距离 + 投影范围判断邻近。
    """
    candidates = []
    for s in spans:
        if s.size < settings.min_font_size or s.size > settings.max_font_size:
            continue
        d, t = _point_seg_dist(s.cx, s.cy, cluster.seg)
        if d <= max(30.0, 4.5 * s.size) and -0.35 <= t <= 1.35:
            candidates.append((d, s))
    if not candidates:
        return "", []
    candidates.sort(key=lambda t: t[0])
    # 主文本：优先选择以数字开头的候选，取 y 坐标最接近中间值的那个
    digit_cands = [c for c in candidates if re.match(r"^\d", c[1].text.strip())]
    pool = digit_cands or [candidates[0]]
    if len(pool) == 2:
        pool.sort(key=lambda c: c[0])  # 两条文本：选更靠近尺寸线的那条
    elif len(pool) > 2:
        ys = sorted(s.cy for _, s in pool)
        median = ys[len(ys) // 2]
        pool.sort(key=lambda c: abs(c[1].cy - median))
    primary = pool[0][1]
    others = [c[1] for c in candidates[1:]]
    return primary.text, [primary] + others


def _is_stack_fragment(t: str) -> bool:
    """堆叠公差碎片：纯数字或带符号偏差（如 '47'、'+0.025'、'0'、'-0.4'）。
    带方括号公制换算、半径符号等完整尺寸行不算碎片，避免误拼。"""
    t = norm_text(t).replace(" ", "")
    return bool(re.fullmatch(r"[+-]?\.?\d+(?:\.\d+)?", t))


def _is_tolerance_only(text: str) -> bool:
    """纯公差碎片（无公称值）：如 ±0.05、+0.025、-0.05、+0.025/0、0/-0.05。
    这类文本只能拼接到主尺寸的公差上，不能单独当作尺寸识别。"""
    t = norm_text(text).replace(" ", "")
    if not t:
        return False
    if re.fullmatch(r"±\d+(?:\.\d+)?", t):
        return True
    if re.fullmatch(r"[+-]\d+(?:\.\d+)?", t):
        return True
    if re.fullmatch(r"[+-]\d+(?:\.\d+)?/[+-]?\d+(?:\.\d+)?", t):
        return True
    if re.fullmatch(r"[+-]?\d+(?:\.\d+)?/[+-]\d+(?:\.\d+)?", t):
        return True
    return False


def _fragment_join(primary: Span, others: list) -> tuple:
    """把拆开的标注碎片拼回完整文本：
    同行：⌀ + 2 + ± + 0,05 → ⌀2±0.05；
    堆叠：63,05 +（± / 0,2）→ 63.05±0.2。
    返回 (文本, 用到的span)。"""
    from .parser import parse_dimension_text
    base = norm_text(primary.text).replace(" ", "")
    if not base:
        return base, []
    line = [s for s in others if s is not primary
            and abs(s.cy - primary.cy) <= max(10.0, primary.size)]
    left = sorted([s for s in line if s.cx < primary.cx - 2],
                  key=lambda s: -s.bbox.x1)
    right = sorted([s for s in line if s.cx > primary.cx + 2],
                   key=lambda s: s.bbox.x0)
    lparts, edge = [], primary.bbox.x0
    for s in left:
        if edge - s.bbox.x1 <= 10:
            lparts.insert(0, s)
            edge = s.bbox.x0
        else:
            break
    rparts, edge = [], primary.bbox.x1
    for s in right:
        if s.bbox.x0 - edge <= 10:
            rparts.append(s)
            edge = s.bbox.x1
        else:
            break
    merged = base
    used = [primary]
    if lparts or rparts:
        merged = ("".join(norm_text(s.text).replace(" ", "") for s in lparts)
                  + base
                  + "".join(norm_text(s.text).replace(" ", "") for s in rparts))
        used = lparts + [primary] + rparts
    # 堆叠公差：主值附近（同一 x 区间、上下 40pt 内）的 ±/数字碎片
    tol_frags = []
    for s in others:
        if s is primary:
            continue
        t = norm_text(s.text).replace(" ", "")
        if abs(s.cx - primary.cx) > 15:
            continue
        if abs(s.cy - primary.cy) > 40:
            continue
        if (t == "±" or re.fullmatch(r"[+-]?\d+(?:\.\d+)?", t)
                or re.fullmatch(r"±\d+(?:\.\d+)?", t)
                or re.fullmatch(r"\d+[×x]", t)):
            tol_frags.append(s)
    if tol_frags:
        has_pm = False
        nums = []
        qty = ""
        for s in tol_frags:
            t = norm_text(s.text).replace(" ", "")
            if t == "±":
                has_pm = True
            elif re.fullmatch(r"±\d+(?:\.\d+)?", t):
                has_pm = True
                nums.append(t[1:])
            elif re.fullmatch(r"\d+(?:\.\d+)?|[+-]\d+(?:\.\d+)?", t):
                nums.append(t)
            elif re.fullmatch(r"\d+[×x]", t):
                qty = t
        if has_pm and nums:
            cand = qty + merged + "±" + "".join(nums)
            if parse_dimension_text(cand).get("nominal") is not None:
                return cand, used + tol_frags
    if merged != base and parse_dimension_text(merged).get("nominal") is not None:
        return merged, used
    return base, []


def _join_stacked(primary: Span, others: list) -> tuple:
    """把上下堆叠的公差文本拼成 '47+0.025/0' 形式；返回 (文本, 用到的span)。"""
    from .parser import parse_dimension_text
    # 配合尺寸（如 6 F7 / Ø47H7）自带 ISO 公差，不再拼显式堆叠公差，
    # 否则 F7 旁的显式 (+0.022/+0.010) 会被拼进来、把名义值 6 误读成 7。
    if parse_dimension_text(primary.text).get("kind") == "fit":
        return norm_text(primary.text).replace(" ", ""), [primary]
    up = down = None
    gap = max(16.0, 2.0 * primary.size)
    gap_x = max(24.0, 3.0 * primary.size)  # 上下公差碎片必须水平贴近主值，避免误拼远处尺寸
    for s in others:
        if s is primary or not _is_stack_fragment(s.text):
            continue
        if abs(s.cx - primary.cx) > gap_x:
            continue
        dy = s.cy - primary.cy
        if dy < -1.0 and -dy <= gap and up is None:
            up = s
        elif dy > 1.0 and dy <= gap and down is None:
            down = s
    base = norm_text(primary.text)
    used = [primary]
    if up is not None and down is not None:
        up_t = norm_text(up.text).replace(" ", "")
        down_t = norm_text(down.text).replace(" ", "")
        used += [up, down]
        return f"{base}{up_t}/{down_t}", used
    if up is not None and not any(c in base for c in "±"):
        up_t = norm_text(up.text).replace(" ", "")
        used.append(up)
        return f"{base}{up_t}", used
    if down is not None and not any(c in base for c in "±"):
        down_t = norm_text(down.text).replace(" ", "")
        # 主文本已带一个符号公差：如 "24.5+0" + "-0.4" -> "24.5+0/-0.4"
        m = re.match(r"^([\d.]+)([+-]\d+(?:\.\d+)?)$", base)
        if m and down_t.startswith(("+", "-")):
            used.append(down)
            return f"{m.group(1)}{m.group(2)}/{down_t}", used
        if down_t.startswith("-") or down_t.startswith("+"):
            used.append(down)
            return (f"{base}{down_t}/0" if down_t.startswith("-") else f"{base}+0/{down_t[1:]}"), used
    # 同行公差：如 "63.05" + "±0.2"（OCR 常把公差拆成独立行/跨度）
    if not any(c in base for c in "±") and not re.match(r"^[\d.]+[+-]\d", base):
        for s in others:
            if s is primary:
                continue
            if abs(s.cy - primary.cy) > max(8.0, primary.size):
                continue
            if s.bbox.x0 < primary.bbox.x0 - 2 or s.bbox.x0 > primary.bbox.x1 + 90:
                continue
            st = norm_text(s.text).replace(" ", "")
            if re.fullmatch(r"±\d+(?:\.\d+)?", st):
                used.append(s)
                return f"{base}{st}", used
            if re.fullmatch(r"[+-]\d+(?:\.\d+)?", st):
                used.append(s)
                return f"{base}{st}", used
            if re.fullmatch(r"[+-]\d+(?:\.\d+)?/[+-]?\d+(?:\.\d+)?", st):
                used.append(s)
                return f"{base}{st}", used
    frag, frag_used = _fragment_join(primary, others)
    if frag != base:
        return frag, frag_used
    return base, used


def _detect_gdt_frames(spans: list, rects: list, segments: list, settings) -> list:
    rects = rects + _rect_from_lines(segments)
    frames = []
    seen = set()
    for r in rects:
        # 横向框（宽为长边）或竖排框（高为长边）都接受
        wide = 8 <= r.width <= 180 and 5 <= r.height <= 26
        tall = 5 <= r.width <= 30 and 8 <= r.height <= 180
        if not (wide or tall):
            continue
        inside = _spans_in_rect(spans, r, pad=1.5)
        if not inside:
            continue
        inside = [s for s in inside if s.size >= settings.min_font_size and s.size <= 24]
        if not inside:
            continue
        inside.sort(key=lambda s: s.bbox.x0)
        joined = " ".join(s.text for s in inside)
        joined = re.sub(r"\s+", " ", joined).strip()
        pure_num = re.fullmatch(r"[⌀Ø]?\d+(?:\.\d+)?", joined.replace(" ", ""))
        if not (is_gdt_frame_text(joined) or (pure_num and r.width <= 120 and r.height <= 24)):
            continue
        key = (round(r.x0), round(r.y0), round(r.x1), round(r.y1))
        if key in seen:
            continue
        seen.add(key)
        frames.append((fitz.Rect(r), joined, inside))
    return frames


def _detect_datums(spans: list, arrows: list, rects: list, segments: list) -> list:
    """基准符号：小矩形内单个字母 + 下方实心小三角。"""
    rects = rects + _rect_from_lines(segments)
    datums = []
    for r in rects:
        if r.width < 5 or r.width > 30 or r.height < 5 or r.height > 22:
            continue
        inside = _spans_in_rect(spans, r, pad=1.0)
        letters = [s for s in inside if re.fullmatch(r"[A-Z]", s.text.strip())]
        if not letters:
            continue
        letter = letters[0].text.strip()
        cy = (r.y0 + r.y1) / 2.0
        has_triangle = False
        for a in arrows:
            if (a.centroid.y - r.y1) > -2.0 and (a.centroid.y - r.y1) < 22.0:
                if abs(a.centroid.x - (r.x0 + r.x1) / 2.0) < 18.0 and a.direction[1] < -0.5:
                    has_triangle = True
                    break
        if has_triangle:
            datums.append((letter, fitz.Rect(r), r))
    return datums


def _title_block_filter(spans: list) -> set:
    """简单标题栏过滤：页面右下角 1/4 区域内密集小号文本（不启用，仅作占位）。"""
    return set()


def _flanking_extension_lines(span: Span, segments: list) -> bool:
    """纯数字被左右两条短竖线（尺寸界线）夹住。"""
    left = right = 0
    for seg in segments:
        if not seg.vertical:
            continue
        b = seg.bbox
        if seg.length < 6 or seg.length > 80:
            continue
        if abs(b.x0 - span.bbox.x0) < 2.0 and abs(b.y0 + b.height / 2 - span.cy) < 40:
            left += 1
        elif abs(b.x0 - span.bbox.x1) < 2.0 and abs(b.y0 + b.height / 2 - span.cy) < 40:
            right += 1
    return left >= 1 and right >= 1


def _inch_decimal_count(s: str) -> int:
    """从英寸标注文本里数出小数位数（按图纸书写的小数点位数）。"""
    m = re.search(r"(\d*\.\d+|\d+)", (s or "").replace(" ", ""))
    if not m or "." not in m.group(1):
        return 0
    return len(m.group(1).split(".")[1])


def _apply_inch_tolerance(item: DimItem, settings) -> None:
    """英寸未注公差：1/2/3 位小数分别 ±0.015/±0.01/±0.005；角度 ±0.5°。"""
    if item.upper is not None or item.lower is not None:
        return
    if item.kind == "angle":
        item.upper, item.lower = 0.5, -0.5
        item.note = "角度公差 ±0.5°"
        return
    if item.kind not in ("linear", "diameter", "radius", "chamfer"):
        return
    if item.nominal is None:
        return
    dec = _inch_decimal_count(item.spec) or _inch_decimal_count(str(item.nominal))
    tol = {1: 0.015, 2: 0.01, 3: 0.005}.get(dec)
    if tol is not None:
        item.upper, item.lower = tol, -tol
        item.note = f"英寸公差 ±{tol}"


def _apply_iso2768(item: DimItem, settings) -> None:
    if item.upper is not None or item.lower is not None:
        return
    if getattr(item, "unit", "") == "英寸":
        _apply_inch_tolerance(item, settings)
        return
    if not settings.apply_iso2768:
        return
    grade = settings.iso2768_grade
    n = item.nominal
    if n is None:
        return
    if item.kind in ("linear", "diameter"):
        tol = linear_tolerance(abs(n), grade)
        if tol is not None:
            item.upper, item.lower, item.iso2768 = tol, -tol, True
            item.note = f"未注公差按 ISO 2768-{grade.upper()}"
    elif item.kind in ("radius", "chamfer"):
        tol = radius_tolerance(abs(n), grade)
        if tol is not None:
            item.upper, item.lower, item.iso2768 = tol, -tol, True
            item.note = f"未注公差按 ISO 2768-{grade.upper()}"
    elif item.kind == "angle":
        item.note = "未注角度公差按 ISO 2768-{} 查短边长度".format(grade.upper())


def _sort_items(items: list, mode: str, reverse: bool) -> list:
    if mode == "position_yx":
        items.sort(key=lambda it: (it.page, round(it.y0), round(it.x0)), reverse=reverse)
    elif mode == "position_xy":
        items.sort(key=lambda it: (it.page, round(it.x0), round(it.y0)), reverse=reverse)
    else:
        items.sort(key=lambda it: it.seq, reverse=reverse)
    for i, it in enumerate(items, 1):
        it.seq = i
    return items


class Extractor:
    """对整个文档执行识别。"""

    def __init__(self, settings):
        self.settings = settings
        self._ocr_cache: dict = {}
        self._frame_cache: dict = {}
        self._span_cache: dict = {}
        self._drawings_cache: dict = {}

    def _spans_for_page(self, page: fitz.Page, pageno: int) -> list:
        if pageno not in self._span_cache:
            self._span_cache[pageno] = extract_spans(page)
        return self._span_cache[pageno]

    def _drawings_for_page(self, page: fitz.Page, pageno: int) -> tuple:
        if pageno not in self._drawings_cache:
            self._drawings_cache[pageno] = analyze_drawings(page)
        return self._drawings_cache[pageno]

    def _frame_text(self, page: fitz.Page, frame: fitz.Rect, pageno: int) -> str:
        """框内矢量文字（按 x 排序拼接）。扫描件/文字转曲线图纸返回空串。"""
        spans = self._spans_for_page(page, pageno)
        inside = [s for s in spans if frame.intersects(s.bbox)]
        inside.sort(key=lambda s: s.bbox.x0)
        return " ".join(norm_text(s.text) for s in inside).strip()

    def _gdt_item_from_frame(self, r: fitz.Rect, joined: str, pageno: int) -> DimItem | None:
        """由形位公差框格文字生成 DimItem（与 extract_page 中框格识别逻辑一致）。"""
        parsed = parse_gdt_frame_text(joined)
        if not parsed["gdt_symbol"] and parsed["nominal"] is None:
            return None
        item = DimItem(
            page=pageno, kind="gdt", spec=parsed["spec"],
            nominal=parsed["nominal"], upper=parsed["upper"], lower=parsed["lower"],
            nominal_text=parsed.get("nominal_text", ""),
            upper_text=parsed.get("upper_text", ""),
            lower_text=parsed.get("lower_text", ""),
            gdt_symbol=parsed["gdt_symbol"], datums=",".join(parsed["datums"]),
            modifier=parsed["modifier"],
            x0=r.x0, y0=r.y0, x1=r.x1, y1=r.y1, source="gdt",
        )
        if item.nominal is not None:
            if self.settings.gdt_tolerance_negative:
                item.upper, item.lower = 0.0, -item.nominal
                item.note = "形位公差按 0/-t 记录"
            elif item.gdt_symbol and item.upper is None and item.lower is None:
                item.upper, item.lower = item.nominal, 0.0
        if item.gdt_symbol:
            item.spec = f"{item.gdt_symbol} {item.spec}".strip()
        if self.settings.apply_iso2768_k and item.gdt_symbol and item.nominal is None:
            item.note = "形位公差按框格标注"
        return item

    def _enrich_gdt(self, page: fitz.Page, item: DimItem, bbox: fitz.Rect) -> None:
        """用矢量文字 + 形状识别修正形位公差符号与数值。

        矢量 PDF 直接从已抽取文字取框内内容（快，无需 OCR）；
        只有文字转曲线/扫描件（框内无文字）才回退高倍 OCR + 形状识别。
        """
        from .gdt_symbol import classify_symbol, find_frames, read_frame_cells
        if item.kind != "gdt":
            return
        frames = find_frames(page, self._frame_cache)
        best, best_d = None, 1e9
        for fr in frames:
            if fr.intersects(bbox) or bbox.intersects(fr):
                best = fr
                break
            dx = max(fr.x0 - bbox.x1, 0.0, bbox.x0 - fr.x1)
            dy = max(fr.y0 - bbox.y1, 0.0, bbox.y0 - fr.y1)
            d = math.hypot(dx, dy)
            if d < best_d:
                best_d, best = d, fr
        if best is None:
            return
        from .gdt_symbol import _split_cells
        cells = _split_cells(page, best)
        cell = cells[0] if cells else fitz.Rect(best.x0, best.y0,
                                                best.x0 + best.height, best.y1)
        # 优先读框内矢量文字；文字转曲线/扫描件才回退高倍 OCR
        frame_text = self._frame_text(page, best, item.page)
        info = read_frame_cells(page, best) if not frame_text else {}
        if not frame_text:
            frame_text = " ".join(info.get("frame_texts") or []).strip()
        parsed = parse_gdt_frame_text(frame_text) if frame_text else {}
        # 符号：文字解析已给符号就保留；否则从文字/矢量形状识别补充
        if not item.gdt_symbol:
            sym = parsed.get("gdt_symbol") or ""
            if not sym:
                sym = classify_symbol(page, cell)
            if sym:
                item.gdt_symbol = sym
                item.spec = f"{sym} {item.spec}".strip()
        if parsed.get("nominal") is not None and info.get("value") is None:
            info["value"] = parsed["nominal"]
        if parsed.get("datums") and not info.get("datums"):
            info["datums"] = parsed["datums"]
        if info.get("value") is not None:
            item.nominal = abs(info["value"])
            if self.settings.gdt_tolerance_negative:
                item.upper, item.lower = 0.0, -item.nominal
                item.note = "形位公差按 0/-t 记录"
            else:
                item.upper, item.lower = item.nominal, 0.0
        if info.get("datums"):
            item.datums = ",".join(info["datums"])

    def _recognize_frame_at(self, page: fitz.Page, x: float, y: float,
                            pageno: int = 1) -> DimItem | None:
        """点击位置若在形位公差框内（或气泡引线指向附近框），按框识别。"""
        from .gdt_symbol import _split_cells, classify_symbol, find_frames, read_frame_cells
        frames = find_frames(page, self._frame_cache)
        pt = fitz.Point(x, y)
        near = []
        for f in frames:
            if fitz.Rect(f.x0 - 3, f.y0 - 3, f.x1 + 3, f.y1 + 3).contains(pt):
                near.append((0.0, f))
            else:
                dx = max(f.x0 - x, 0.0, x - f.x1)
                dy = max(f.y0 - y, 0.0, y - f.y1)
                d = math.hypot(dx, dy)
                if d <= 35.0:
                    near.append((d, f))
        if not near:
            return None
        near.sort(key=lambda t: t[0])
        d0, fr = near[0]
        # 框只“在附近”而非包含点击点时：若有点击点更近的强尺寸文字
        # （带 Ø/R/±/偏差等），优先识别尺寸而不是抢附近的公差框
        if d0 > 0:
            dim_item = self._strong_dim_item_near(page, x, y, pageno, d0)
            if dim_item is not None:
                return dim_item
        cells = _split_cells(page, fr)
        # 优先读框内矢量文字；文字转曲线/扫描件才回退高倍 OCR
        raw_text = self._frame_text(page, fr, pageno)
        info = read_frame_cells(page, fr) if not raw_text else {}
        if not raw_text:
            raw_text = " ".join(info.get("frame_texts") or []).strip()
        # 单格方框 = 基准尺寸（无公差的理论尺寸）
        if len(cells) <= 1:
            from .parser import parse_dimension_text
            parsed = parse_dimension_text(raw_text) if raw_text else {}
            if parsed.get("nominal") is not None:
                item = DimItem(
                    page=pageno, kind="basic", spec=raw_text,
                    nominal=parsed["nominal"], upper=None, lower=None,
                    x0=fr.x0 - 2, y0=fr.y0 - 2, x1=fr.x1 + 2, y1=fr.y1 + 2,
                    source="bubble",
                )
                item.note = "基准尺寸"
                return item
            if info.get("value") is not None:
                item = DimItem(
                    page=pageno, kind="basic", spec=f"{info['value']:g}",
                    nominal=info["value"], upper=None, lower=None,
                    x0=fr.x0 - 2, y0=fr.y0 - 2, x1=fr.x1 + 2, y1=fr.y1 + 2,
                    source="bubble",
                )
                item.note = "基准尺寸"
                return item
            return None
        cell = cells[0] if cells else fitz.Rect(fr.x0, fr.y0,
                                                fr.x0 + fr.height, fr.y1)
        spec = raw_text
        # 符号优先从文字解析（矢量 PDF 的符号常是 Unicode 字符如 ⏊/⏥/⌖）；
        # 文字里没有符号时才退回矢量形状分类（文字转曲线的图纸）。
        from .parser import parse_gdt_frame_text
        parsed = parse_gdt_frame_text(spec) if spec else {}
        sym = parsed.get("gdt_symbol") or ""
        if parsed.get("nominal") is not None and info.get("value") is None:
            info["value"] = parsed["nominal"]
        if parsed.get("datums") and not info.get("datums"):
            info["datums"] = parsed["datums"]
        if not sym:
            sym = classify_symbol(page, cell)
        item = DimItem(
            page=pageno, kind="gdt", spec=spec or "形位公差",
            nominal=info.get("value"), upper=None, lower=None,
            gdt_symbol=sym or "", datums=",".join(info.get("datums", [])),
            x0=fr.x0 - 2, y0=fr.y0 - 2, x1=fr.x1 + 2, y1=fr.y1 + 2,
            source="bubble",
        )
        if item.nominal is not None:
            if self.settings.gdt_tolerance_negative:
                item.upper, item.lower = 0.0, -item.nominal
                item.note = "形位公差按 0/-t 记录"
            else:
                item.upper, item.lower = item.nominal, 0.0
        if item.gdt_symbol:
            item.spec = f"{item.gdt_symbol} {item.spec}".strip()
        if not (item.gdt_symbol or item.nominal is not None or spec):
            return None
        return item

    def _strong_dim_item_near(self, page: fitz.Page, x: float, y: float,
                              pageno: int, max_dist: float) -> DimItem | None:
        """点击点 max_dist 内的“强尺寸文字”（直径/半径/±/显式偏差等）。
        返回识别好的尺寸项；没有则返回 None。"""
        spans = self._spans_for_page(page, pageno)

        def bd(b) -> float:
            dx = max(b.x0 - x, 0.0, x - b.x1)
            dy = max(b.y0 - y, 0.0, y - b.y1)
            return math.hypot(dx, dy)

        from .parser import parse_dimension_text

        def _strong(p) -> bool:
            return (p["kind"] in ("diameter", "radius", "thread", "roughness", "angle")
                    or p.get("upper") is not None or p.get("lower") is not None)

        # 矢量文字优先（无需 OCR，快且精确）
        for s in spans:
            t = norm_text(s.text)
            if not t or len(t) > 40:
                continue
            if bd(s.bbox) > max_dist:
                continue
            p = parse_dimension_text(s.text)
            if not _strong(p):
                continue
            return self._item_from_span(page, s, pageno)

        # 矢量文字没覆盖到（文字转曲线/扫描件）时，用定点高倍 OCR 兜底
        try:
            sp2 = Span(text="", bbox=fitz.Rect(x - 45, y - 35, x + 45, y + 35), size=12)
            for line, bx0, by0, bx1, by1 in self._clip_ocr_lines(page, sp2, scale=6.0):
                if not line or len(line) > 40:
                    continue
                bb = fitz.Rect(bx0, by0, bx1, by1)
                if bd(bb) > max_dist:
                    continue
                if not (looks_like_dimension_text(line)
                        or is_gdt_frame_text_strict(line)):
                    continue
                p = parse_dimension_text(line)
                if not _strong(p):
                    continue
                item = self._item_from_text(line, bx0, by0, bx1, by1, pageno)
                if item is not None:
                    return item
        except Exception:
            pass
        return None

    def _ocr_symbol_item(self, page: fitz.Page, x: float, y: float,
                         pageno: int, vec_item: DimItem) -> DimItem | None:
        """矢量结果缺直径/半径符号或显式公差时，用定点 OCR 得到更完整结果。"""
        if not self.settings.ocr_enabled:
            return None
        for scale in (6, 9, 12):
            try:
                sp2 = Span(text="", bbox=fitz.Rect(x - 90, y - 70, x + 90, y + 70),
                           size=12)
                lines = self._clip_ocr_lines(page, sp2, scale=scale)
            except Exception:
                continue
            for line, bx0, by0, bx1, by1 in lines:
                if not line or len(line) > 40:
                    continue
                p = parse_dimension_text(line)
                if p.get("nominal") is None:
                    continue
                better = False
                if p["kind"] in ("diameter", "radius", "thread") and vec_item.kind == "linear":
                    better = True  # OCR 补出 Ø/R 符号
                elif ((p.get("upper") is not None or p.get("lower") is not None)
                      and vec_item.upper is None and vec_item.lower is None):
                    better = True  # OCR 补出显式公差（矢量只套了 ISO 默认）
                if not better:
                    continue
                item = self._item_from_text(line, bx0, by0, bx1, by1, pageno)
                if item is not None:
                    return item
        return None

    def _has_dia_slash(self, page: fitz.Page, span) -> bool:
        """主值起点附近是否有 Ø 的斜线笔画（CAD 把 Ø 画成圆+斜线，圆在光栅）。"""
        b = span.bbox
        cy0 = (b.y0 + b.y1) / 2
        try:
            for dr in page.get_drawings():
                if dr.get("fill") is not None:
                    continue
                r = dr["rect"]
                if not (2 <= r.width <= 10 and 2 <= r.height <= 12):
                    continue
                if abs(r.x0 - b.x0) > 18:
                    continue
                if abs((r.y0 + r.y1) / 2 - cy0) > 18:
                    continue
                for it in dr.get("items", []):
                    if it[0] == "l" and len(it) >= 3:
                        p1, p2 = it[1], it[2]
                        dx, dy = abs(p2.x - p1.x), abs(p2.y - p1.y)
                        if min(dx, dy) > 1.5 and 0.35 < max(dx, dy) / max(min(dx, dy), 1e-6) < 2.8:
                            return True
        except Exception:
            pass
        return False

    def _recognize_raster_gdt_at(self, page: fitz.Page, x: float, y: float,
                                 pageno: int = 1) -> DimItem | None:
        """扫描/描边图纸：用图像处理找点击点附近的形位公差框并分格识别。"""
        from .gdt_symbol import recognize_raster_frame
        try:
            info = recognize_raster_frame(page, x, y)
        except Exception:
            return None
        if not info or info.get("value") is None:
            return None
        nominal = float(info["value"])
        datums = ",".join(info.get("datums") or [])
        sym = info.get("symbol") or ""
        rect = info.get("rect")
        item = DimItem(
            page=pageno, kind="gdt", spec="", nominal=nominal,
            gdt_symbol=sym, datums=datums,
            x0=rect.x0, y0=rect.y0, x1=rect.x1, y1=rect.y1,
            source="bubble",
        )
        if self.settings.gdt_tolerance_negative:
            item.upper, item.lower = 0.0, -nominal
            item.note = "形位公差按 0/-t 记录"
        else:
            item.upper, item.lower = nominal, 0.0
        spec = f"{sym} {nominal:g}".strip()
        if datums:
            spec += f" {datums}"
        item.spec = spec
        return item

    def extract(self, doc: fitz.Document, progress=None, cancel=None) -> list:
        all_items: list = []
        total = doc.page_count
        for pno in range(total):
            if cancel and cancel():
                break
            page = doc[pno]
            items = self.extract_page(page, pno + 1)
            all_items.extend(items)
            if progress:
                progress(pno + 1, total)
        all_items = self.dedupe(all_items)
        all_items = self._apply_validation(doc, all_items)
        all_items = _sort_items(all_items, self.settings.sort_mode, self.settings.sort_reverse)
        return all_items

    def _apply_validation(self, doc: fitz.Document, items: list) -> list:
        """识别结果几何校验（可选，默认关闭）。失败时原样返回，不影响主流程。"""
        if not self.settings.validate_results:
            return items
        try:
            from .validate import validate_document
            kept, _dropped = validate_document(doc, items, scale=2.0)
            return kept
        except Exception:
            return items

    def extract_with_ocr_fallback(self, doc: fitz.Document, progress=None, cancel=None) -> list:
        """先做矢量文本识别；识别结果太少时自动补一轮 macOS OCR 再合并。"""
        text_items = self.extract(doc, progress=progress, cancel=cancel)
        if len(text_items) >= 5 or not self.settings.ocr_enabled:
            return text_items
        from .ocr_backend import ocr_available
        if not ocr_available():
            return text_items
        ocr_items = self.extract_ocr(doc, progress=progress, cancel=cancel)
        merged = self.dedupe(text_items + ocr_items)
        return _sort_items(merged, self.settings.sort_mode, self.settings.sort_reverse)

    @staticmethod
    def _ocr_span_ok(s, page_rect) -> bool:
        """过滤 OCR 噪音：图纸边框分区号、页边距文字、长零件号。"""
        if s.bbox.x0 < 10 or s.bbox.y0 < 10:
            return False
        if page_rect.width - s.bbox.x1 < 10 or page_rect.height - s.bbox.y1 < 10:
            return False
        t = norm_text(s.text)
        if re.fullmatch(r"\d(?:\.\d+)?", t):
            return False
        if re.fullmatch(r"\d{6,}", t):
            return False
        return True

    @staticmethod
    def _ocr_refine(page: fitz.Page, span, scale: float = 10.0) -> str:
        """对疑似形位公差框的区域做高倍率二次 OCR，提高数值识别率。"""
        from .ocr_backend import ocr_image_bytes
        try:
            pad = max(12.0, span.size * 0.8)
            clip = fitz.Rect(span.bbox.x0 - pad, span.bbox.y0 - pad,
                             span.bbox.x1 + pad, span.bbox.y1 + pad)
            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=clip, alpha=False)
            res = ocr_image_bytes(pix.tobytes("png"))
            texts = [t for t, *_ in res]
            return " ".join(texts).strip()
        except Exception:
            return ""

    def extract_ocr(self, doc: fitz.Document, progress=None, cancel=None) -> list:
        from .ocr_backend import ocr_page
        items: list = []
        total = doc.page_count
        for pno in range(total):
            if cancel and cancel():
                break
            page = doc[pno]
            try:
                spans = ocr_page(page, self.settings.ocr_scale,
                                 preprocess=self.settings.preprocess_ocr)
            except Exception:
                spans = []
            rect = page.rect
            for s in spans:
                if not self._ocr_span_ok(s, rect):
                    continue
                t = norm_text(s.text)
                if is_gdt_frame_text_strict(t) and re.search(r"\d", t):
                    parsed = parse_gdt_frame_text(t)
                    if parsed["nominal"] is None:
                        refined = self._ocr_refine(page, s)
                        if refined and re.search(r"\d", refined) and len(refined) <= 40:
                            rt = norm_text(refined)
                            if is_gdt_frame_text_strict(rt):
                                parsed = parse_gdt_frame_text(rt)
                                t = rt
                    item = DimItem(
                        page=pno + 1, kind="gdt", spec=parsed["spec"],
                        nominal=parsed["nominal"], upper=parsed["upper"], lower=parsed["lower"],
                    nominal_text=parsed.get("nominal_text", ""),
                    upper_text=parsed.get("upper_text", ""),
                    lower_text=parsed.get("lower_text", ""),
                        gdt_symbol=parsed["gdt_symbol"], datums=",".join(parsed["datums"]),
                        modifier=parsed["modifier"],
                        x0=s.bbox.x0, y0=s.bbox.y0, x1=s.bbox.x1, y1=s.bbox.y1,
                        source="ocr",
                    )
                    if item.nominal is not None:
                        if self.settings.gdt_tolerance_negative:
                            item.upper, item.lower = 0.0, -item.nominal
                            item.note = "形位公差按 0/-t 记录"
                        elif item.gdt_symbol and item.upper is None and item.lower is None:
                            item.upper, item.lower = item.nominal, 0.0
                    if item.gdt_symbol:
                        item.spec = f"{item.gdt_symbol} {item.spec}".strip()
                    items.append(item)
                    continue
                if looks_like_dimension_text(t):
                    parsed = parse_dimension_text(t)
                    if parsed["kind"] == "other" and parsed["nominal"] is None:
                        continue
                    item = DimItem(
                        page=pno + 1, kind=parsed["kind"], spec=parsed["spec"],
                        nominal=parsed["nominal"], upper=parsed["upper"], lower=parsed["lower"],
                    nominal_text=parsed.get("nominal_text", ""),
                    upper_text=parsed.get("upper_text", ""),
                    lower_text=parsed.get("lower_text", ""),
                        x0=s.bbox.x0, y0=s.bbox.y0, x1=s.bbox.x1, y1=s.bbox.y1,
                        source="ocr",
                    )
                    if parsed.get("reference"):
                        item.note = "参考尺寸"
                        items.append(item)
                        continue
                    if parsed.get("qty", 1) > 1:
                        item.note = f"数量×{parsed['qty']}"
                    _apply_iso2768(item, self.settings)
                    items.append(item)

            # 斜向尺寸：整页 OCR 对斜向文字读不准，按尺寸线方向转正后定点重读
            cands = []
            if self.settings.raster_diagonal_ocr:
                try:
                    cands = self._raster_line_candidates(page, scale=4.0)
                except Exception:
                    cands = []
            for region, dvec, _length in cands:
                if cancel and cancel():
                    break
                sp = Span(text="", bbox=region, size=12.0, dir=dvec)
                try:
                    lines = self._clip_ocr_lines(page, sp, scale=6.0)
                except Exception:
                    lines = []
                for line, bx0, by0, bx1, by1 in lines:
                    if not line or len(line) > 40:
                        continue
                    item = self._item_from_text(line, bx0, by0, bx1, by1,
                                                pno + 1, source="ocr")
                    if item is not None:
                        items.append(item)

            if progress:
                progress(pno + 1, total)
        items = self.dedupe(items)
        items = self._apply_validation(doc, items)
        items = _sort_items(items, self.settings.sort_mode, self.settings.sort_reverse)
        return items

    def extract_page(self, page: fitz.Page, pageno: int) -> list:
        settings = self.settings
        spans = extract_spans(page)
        segments, arrows, rects = analyze_drawings(page)
        clusters = build_clusters(segments, arrows)
        items: list = []

        used_spans: set = set()

        # 1) 尺寸簇 -> 尺寸标注
        for cluster in clusters:
            primary, spans_used = _cluster_texts(spans, cluster, settings)
            if not primary:
                continue
            if len(spans_used) > 1:
                joined, joined_used = _join_stacked(spans_used[0], spans_used[1:])
            else:
                joined, joined_used = primary, spans_used
            if not looks_like_dimension_text(joined):
                continue
            parsed = parse_dimension_text(joined)
            if parsed["kind"] == "other" and parsed["nominal"] is None:
                continue
            b = cluster.seg.bbox
            item = DimItem(
                page=pageno, kind=parsed["kind"], spec=parsed["spec"],
                nominal=parsed["nominal"], upper=parsed["upper"], lower=parsed["lower"],
                    nominal_text=parsed.get("nominal_text", ""),
                    upper_text=parsed.get("upper_text", ""),
                    lower_text=parsed.get("lower_text", ""),
                x0=b.x0 - 4, y0=b.y0 - 4, x1=b.x1 + 4, y1=b.y1 + 4,
                source="cluster",
            )
            item.note = f"数量×{parsed['qty']}" if parsed.get("qty", 1) > 1 else item.note
            _apply_iso2768(item, settings)
            items.append(item)
            for s in joined_used:
                used_spans.add(id(s))

        # 2) 形位公差框
        for r, joined, inside in _detect_gdt_frames(spans, rects, segments, settings):
            parsed = parse_gdt_frame_text(joined)
            if not parsed["gdt_symbol"] and parsed["nominal"] is None:
                continue
            item = DimItem(
                page=pageno, kind="gdt", spec=parsed["spec"],
                nominal=parsed["nominal"], upper=parsed["upper"], lower=parsed["lower"],
                    nominal_text=parsed.get("nominal_text", ""),
                    upper_text=parsed.get("upper_text", ""),
                    lower_text=parsed.get("lower_text", ""),
                gdt_symbol=parsed["gdt_symbol"], datums=",".join(parsed["datums"]),
                modifier=parsed["modifier"],
                x0=r.x0, y0=r.y0, x1=r.x1, y1=r.y1, source="gdt",
            )
            if item.nominal is not None:
                if self.settings.gdt_tolerance_negative:
                    item.upper, item.lower = 0.0, -item.nominal
                    item.note = "形位公差按 0/-t 记录"
                elif item.gdt_symbol and item.upper is None and item.lower is None:
                    item.upper, item.lower = item.nominal, 0.0
            if item.gdt_symbol:
                item.spec = f"{item.gdt_symbol} {item.spec}".strip()
            if settings.apply_iso2768_k and item.gdt_symbol and item.nominal is None:
                # 框内已有公差值一般不再套 2768-2，此处仅为提示
                item.note = "形位公差按框格标注"
            items.append(item)
            for s in inside:
                used_spans.add(id(s))

        # 3) 基准符号
        for letter, r, _ in _detect_datums(spans, arrows, rects, segments):
            item = DimItem(
                page=pageno, kind="datum", spec=f"基准 {letter}", nominal=None,
                x0=r.x0 - 2, y0=r.y0 - 2, x1=r.x1 + 2, y1=r.y1 + 2, source="datum",
                gdt_symbol="基准",
            )
            items.append(item)

        # 4) 纯文本兜底
        for s in spans:
            if id(s) in used_spans:
                continue
            if s.size < settings.min_font_size or s.size > settings.max_font_size:
                continue
            t = norm_text(s.text)
            strong = any(c in t for c in "Ø⌀±°×") or re.match(r"^[MRS]\d", t) \
                or re.match(r"^[Cc]\d+(?:\.\d+)?$", t)
            if strong and looks_like_dimension_text(t):
                parsed = parse_dimension_text(t)
                if parsed["kind"] != "other" or parsed["nominal"] is not None:
                    item = DimItem(
                        page=pageno, kind=parsed["kind"], spec=parsed["spec"],
                        nominal=parsed["nominal"], upper=parsed["upper"], lower=parsed["lower"],
                    nominal_text=parsed.get("nominal_text", ""),
                    upper_text=parsed.get("upper_text", ""),
                    lower_text=parsed.get("lower_text", ""),
                        x0=s.bbox.x0 - 2, y0=s.bbox.y0 - 2, x1=s.bbox.x1 + 2, y1=s.bbox.y1 + 2,
                        source="text",
                    )
                    item.note = f"数量×{parsed['qty']}" if parsed.get("qty", 1) > 1 else item.note
                    _apply_iso2768(item, settings)
                    items.append(item)
                    used_spans.add(id(s))
                    continue
            # 纯数字 + 左右尺寸界线
            if re.fullmatch(r"\d+(?:\.\d+)?", t) and _flanking_extension_lines(s, segments):
                parsed = parse_dimension_text(t)
                item = DimItem(
                    page=pageno, kind="linear", spec=parsed["spec"],
                    nominal=parsed["nominal"],
                    x0=s.bbox.x0 - 2, y0=s.bbox.y0 - 2, x1=s.bbox.x1 + 2, y1=s.bbox.y1 + 2,
                    source="text",
                )
                _apply_iso2768(item, settings)
                items.append(item)

        return items

    # ------------------------------------------------------------------
    # 定点/框选识别：气泡标注时，同步识别所标位置的尺寸
    # ------------------------------------------------------------------
    def _spans_near(self, spans: list, x: float, y: float, radius: float) -> list:
        scored = []
        for s in spans:
            dx = max(s.bbox.x0 - x, 0.0, x - s.bbox.x1)
            dy = max(s.bbox.y0 - y, 0.0, y - s.bbox.y1)
            d = math.hypot(dx, dy)
            if d <= radius:
                scored.append((d, s))
        scored.sort(key=lambda t: t[0])
        return [s for _, s in scored]

    def _item_from_text(self, text: str, bx0: float, by0: float, bx1: float, by1: float,
                        pageno: int = 1, source: str = "bubble") -> DimItem | None:
        t = norm_text(text)
        if is_gdt_frame_text_strict(t):
            parsed = parse_gdt_frame_text(t)
            item = DimItem(
                page=pageno, kind="gdt", spec=parsed["spec"],
                nominal=parsed["nominal"], upper=parsed["upper"], lower=parsed["lower"],
                    nominal_text=parsed.get("nominal_text", ""),
                    upper_text=parsed.get("upper_text", ""),
                    lower_text=parsed.get("lower_text", ""),
                gdt_symbol=parsed["gdt_symbol"], datums=",".join(parsed["datums"]),
                modifier=parsed["modifier"],
                x0=bx0, y0=by0, x1=bx1, y1=by1, source=source,
            )
            if item.nominal is not None:
                if self.settings.gdt_tolerance_negative:
                    item.upper, item.lower = 0.0, -item.nominal
                    item.note = "形位公差按 0/-t 记录"
                elif item.gdt_symbol and item.upper is None:
                    item.upper, item.lower = item.nominal, 0.0
            if item.gdt_symbol:
                item.spec = f"{item.gdt_symbol} {item.spec}".strip()
            return item
        if not looks_like_dimension_text(t):
            return None
        parsed = parse_dimension_text(t)
        if parsed["kind"] == "other" and parsed["nominal"] is None:
            return None
        # 直径/半径/线性尺寸公称值为 0 且无公差 = OCR 误读（如 "Ø0.0"），丢弃
        if (parsed["nominal"] == 0.0
                and parsed["kind"] in ("diameter", "radius", "linear")
                and parsed["upper"] is None and parsed["lower"] is None):
            return None
        item = DimItem(
            page=pageno, kind=parsed["kind"], spec=parsed["spec"],
            nominal=parsed["nominal"], upper=parsed["upper"], lower=parsed["lower"],
            nominal_text=parsed.get("nominal_text", ""),
            upper_text=parsed.get("upper_text", ""),
            lower_text=parsed.get("lower_text", ""),
            unit=parsed.get("unit", ""),
            x0=bx0, y0=by0, x1=bx1, y1=by1, source=source,
        )
        if parsed.get("reference"):
            item.note = "参考尺寸"
            return item  # 参考尺寸不套 ISO 2768
        if parsed.get("qty", 1) > 1:
            item.note = f"数量×{parsed['qty']}"
        _apply_iso2768(item, self.settings)
        return item

    def _item_from_span(self, page: fitz.Page, span, pageno: int) -> DimItem | None:
        b = span.bbox
        return self._item_from_text(span.text, b.x0 - 4, b.y0 - 4, b.x1 + 4, b.y1 + 4, pageno)

    def _ocr_spans_for_page(self, page: fitz.Page, pageno: int) -> list:
        if pageno not in self._ocr_cache:
            from .ocr_backend import ocr_page
            try:
                self._ocr_cache[pageno] = ocr_page(page, self.settings.ocr_scale,
                                                   preprocess=self.settings.preprocess_ocr)
            except Exception:
                self._ocr_cache[pageno] = []
        return self._ocr_cache[pageno]

    def _raster_line_candidates(self, page: fitz.Page, scale: float = 4.0,
                                max_candidates: int = 40):
        """在扫描页面上用 HoughLinesP 找「斜向尺寸线」候选区域。

        整页 OCR 对水平/垂直文字读得不错，但斜向文字读不准；这里找出
        非水平/非垂直的直线段（尺寸线），返回 (区域bbox, 页面方向向量, 长度)，
        供定点转正 OCR 使用。只保留明显斜向的线，避开水平/垂直（已由整页
        OCR 覆盖），并限制数量避免 OCR 调用过多。
        """
        import math as _math
        try:
            import cv2
            import numpy as np
        except Exception:
            return []
        try:
            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
        except Exception:
            return []
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(
            pix.height, pix.width, pix.n)
        if pix.n == 4:
            img = img[:, :, :3]
        if pix.n == 3:
            img = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
        else:
            img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        edges = cv2.Canny(gray, 50, 150)
        try:
            lines = cv2.HoughLinesP(edges, 1, np.pi / 180, threshold=60,
                                    minLineLength=int(30 * scale),
                                    maxLineGap=int(8 * scale))
        except Exception:
            return []
        if lines is None:
            return []

        page_top = page.rect.y1  # 页面坐标 y 向上，图像 y 向下
        cands: list = []
        for arr in lines:
            x1, y1, x2, y2 = [int(v) for v in arr.reshape(-1).tolist()]
            L = _math.hypot(x2 - x1, y2 - y1)
            if L < 30 * scale or L > 800 * scale:
                continue
            # 图像角度 -> 页面角度（y 翻转），再归一化到 [0,180)
            a_img = _math.degrees(_math.atan2(y2 - y1, x2 - x1))
            a_page = -a_img
            ax = abs(a_page) % 180.0
            ax = min(ax, 180.0 - ax)
            # 只保留明显斜向（偏离水平/垂直轴 10°~80°）
            if ax < 10.0 or ax > 80.0:
                continue
            # 映射回页面坐标
            px0, px1 = x1 / scale, x2 / scale
            py0, py1 = page_top - y1 / scale, page_top - y2 / scale
            cx, cy = (px0 + px1) / 2.0, (py0 + py1) / 2.0
            w = max(abs(px1 - px0), 15.0)
            region = fitz.Rect(cx - w / 2.0 - 20, cy - 40,
                               cx + w / 2.0 + 20, cy + 40)
            dirx = _math.cos(_math.radians(a_page))
            diry = _math.sin(_math.radians(a_page))
            cands.append((region, (dirx, diry), L / scale))

        # 按长度降序，去重（中心接近的合并），限制数量
        cands.sort(key=lambda c: -c[2])
        uniq: list = []
        for c in cands:
            cx = (c[0].x0 + c[0].x1) / 2.0
            cy = (c[0].y0 + c[0].y1) / 2.0
            if any(_math.hypot(cx - (u[0].x0 + u[0].x1) / 2.0,
                               cy - (u[0].y0 + u[0].y1) / 2.0) < 25.0
                   for u in uniq):
                continue
            uniq.append(c)
            if len(uniq) >= max_candidates:
                break
        return uniq

    def _clip_ocr_lines(self, page: fitz.Page, span, scale: float = 8.0) -> list:
        """对单个文字区域做高倍率 OCR；竖排/斜向文字先转正再识别。
        返回 [(text, x0, y0, x1, y1)]，坐标已换算为页面坐标。"""
        try:
            import cv2
            import numpy as np
            from .ocr_backend import ocr_image_bytes
            pad = max(18.0, (span.size or 12) * 1.2)
            clip = fitz.Rect(span.bbox.x0 - pad, span.bbox.y0 - pad,
                             span.bbox.x1 + pad, span.bbox.y1 + pad)
            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=clip, alpha=False)
        except Exception:
            return []

        img = None
        if pix.n in (1, 3, 4):
            img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(
                pix.height, pix.width, pix.n)
            if pix.n == 4:
                img = cv2.cvtColor(img, cv2.COLOR_RGBA2BGR)
            elif pix.n == 3:
                img = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
            else:
                img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)

        def _rotate_arr(arr, angle):
            a = int(round(angle)) % 360
            if a == 0:
                return arr
            if a == 90:
                return cv2.rotate(arr, cv2.ROTATE_90_CLOCKWISE)
            if a == 180:
                return cv2.rotate(arr, cv2.ROTATE_180)
            if a == 270:
                return cv2.rotate(arr, cv2.ROTATE_90_COUNTERCLOCKWISE)
            h, w = arr.shape[:2]
            mat = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), angle, 1.0)
            return cv2.warpAffine(arr, mat, (w, h), flags=cv2.INTER_CUBIC,
                                  borderMode=cv2.BORDER_REPLICATE)

        def _map_back(angle, px, py, W, H):
            """把旋转图上的点映射回原图坐标。"""
            a = int(round(angle)) % 360
            if a == 90:
                return py, H - 1 - px
            if a == 180:
                return W - 1 - px, H - 1 - py
            if a == 270:
                return H - 1 - py, px
            rad = math.radians(angle)
            c, s = math.cos(rad), math.sin(rad)
            cx, cy = W / 2.0, H / 2.0
            dx, dy = px - cx, py - cy
            return cx + dx * c + dy * s, cy - dx * s + dy * c

        def _estimate_angle(arr) -> list:
            """从图像本身估计文字主轴方向，返回一组候选旋转角。
            minAreaRect 只有无向主轴角度，同一轴线存在两种“字面朝上”的旋转，
            因此返回 4 个相隔 90° 的候选，由 OCR 结果自动筛选。"""
            try:
                gray = cv2.cvtColor(arr, cv2.COLOR_BGR2GRAY)
                _, bw = cv2.threshold(gray, 0, 255,
                                     cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
                pts = cv2.findNonZero(bw)
                if pts is None or len(pts) < 30:
                    return []
                r = cv2.minAreaRect(pts)[2]
                return [r, r + 90, r - 90, r + 180]
            except Exception:
                return []

        variants = [(img, 0)]
        if img is not None:
            angles = [90, -90]
            d = getattr(span, "dir", None)
            if d and len(d) == 2 and abs(d[0]) > 0.02:
                pdf_angle = math.degrees(math.atan2(d[1], d[0]))
                rot = (-pdf_angle) % 360
                near_axis = any(abs(rot - a) < 3 for a in (0, 90, 180, 270, 360))
                if not near_axis:
                    # 任意角度斜向标注：按文字方向转正，正反各试一次
                    angles = [rot, rot + 180, 0]
            else:
                # 扫描/描边图纸：从图像本身估计文字主轴方向
                ests = _estimate_angle(img)
                if ests:
                    near_axis = any(
                        any(abs(e % 360 - a) < 5 for a in (0, 90, 180, 270, 360))
                        for e in ests)
                    if not near_axis:
                        angles = ests + [0]
            # 去重（180° 与 0° 等价）
            seen, uniq = set(), []
            for a in angles:
                k = int(round(a)) % 360
                if k == 180:
                    k = 0
                if k in seen:
                    continue
                seen.add(k)
                uniq.append(a)
            angles = uniq
            for a in angles:
                variants.append((_rotate_arr(img, a), a))
        H, W = (img.shape[0], img.shape[1]) if img is not None else (0, 0)
        out = []
        for arr, angle in variants:
            if arr is None:
                continue
            ok, buf = cv2.imencode(".png", arr)
            if not ok:
                continue
            try:
                res = ocr_image_bytes(buf.tobytes())
            except Exception:
                res = []
            for text, x0, y0, x1, y1 in res:
                if angle == 0:
                    ox0, oy0, ox1, oy1 = x0, y0, x1, y1
                elif angle == 90:  # 顺时针旋转后识别
                    ox0, oy0 = y0, H - 1 - x1
                    ox1, oy1 = y1, H - 1 - x0
                elif angle == -90 or angle % 360 == 270:  # 逆时针旋转后识别
                    ox0, oy0 = W - 1 - y1, x0
                    ox1, oy1 = W - 1 - y0, x1
                else:              # 任意角度旋转后识别，逆变换回原图
                    p0 = _map_back(angle, x0, y0, W, H)
                    p1 = _map_back(angle, x1, y1, W, H)
                    ox0, oy0 = min(p0[0], p1[0]), min(p0[1], p1[1])
                    ox1, oy1 = max(p0[0], p1[0]), max(p0[1], p1[1])
                out.append((text,
                            ox0 / scale + clip.x0, oy0 / scale + clip.y0,
                            ox1 / scale + clip.x0, oy1 / scale + clip.y0))
            if out and angle == 0:
                # 水平方向已读出就不再试旋转变体（大幅减少 OCR 调用）
                break
        return out

    def recognize_at(self, page: fitz.Page, x: float, y: float,
                     pageno: int = 1, radius: float = 48.0) -> DimItem | None:
        """识别某点附近的尺寸标注（气泡点击位置）。"""
        spans = self._spans_for_page(page, pageno)
        near = self._spans_near(spans, x, y, radius)
        dims = [s for s in near
                if (looks_like_dimension_text(s.text) or is_gdt_frame_text_strict(s.text))
                and not _is_tolerance_only(s.text)]
        if dims:
            primary = dims[0]
            if is_gdt_frame_text_strict(primary.text):
                item = self._item_from_span(page, primary, pageno)
                if item is not None:
                    self._enrich_gdt(page, item, primary.bbox)
                    return item
            else:
                joined, used = _join_stacked(primary, near)
                if joined and not joined.startswith(("Ø", "⌀")) \
                        and self._has_dia_slash(page, primary):
                    joined = "Ø" + joined  # Ø 的斜线是矢量，圆在光栅里
                if looks_like_dimension_text(joined):
                    item = self._item_from_span(page, primary, pageno)
                    if item is not None:
                        if joined != norm_text(primary.text):
                            parsed = parse_dimension_text(joined)
                            item.nominal = parsed["nominal"]
                            item.upper = parsed["upper"]
                            item.lower = parsed["lower"]
                            item.nominal_text = parsed.get("nominal_text", "")
                            item.upper_text = parsed.get("upper_text", "")
                            item.lower_text = parsed.get("lower_text", "")
                            item.kind = parsed["kind"]
                            _apply_iso2768(item, self.settings)
                        item.spec = joined
                        better = self._ocr_symbol_item(page, x, y, pageno, item)
                        return better if better is not None else item
        # 矢量文字没读到（文字转曲线图纸）时，直接用框内形状识别
        frame_item = self._recognize_frame_at(page, x, y, pageno)
        if frame_item is not None:
            return frame_item
        if self.settings.ocr_enabled:
            raster_item = self._recognize_raster_gdt_at(page, x, y, pageno)
            if raster_item is not None:
                return raster_item
        if self.settings.ocr_enabled:
            # 定点识别点击区域：一次高倍率裁剪即可，不需要整页 OCR
            sp2 = Span(text="", bbox=fitz.Rect(x - 40, y - 34, x + 40, y + 34), size=12)
            for line, bx0, by0, bx1, by1 in self._clip_ocr_lines(page, sp2):
                if not (looks_like_dimension_text(line)
                        or is_gdt_frame_text_strict(line)):
                    continue
                item = self._item_from_text(line, bx0, by0, bx1, by1, pageno)
                if item is not None:
                    return item
        return None

    def recognize_rect(self, page: fitz.Page, rect: fitz.Rect, pageno: int = 1) -> list:
        """识别框选区域内的尺寸标注。"""
        spans = self._spans_for_page(page, pageno)
        segments, _arrows, rects = self._drawings_for_page(page, pageno)
        rr = fitz.Rect(rect.x0 - 6, rect.y0 - 6, rect.x1 + 6, rect.y1 + 6)

        items: list = []
        gdt_span_ids: set = set()

        # 1) 形位公差框格：按矩形框识别，避免把框内公差值（如 0.05）当成独立尺寸
        for r, joined, inside in _detect_gdt_frames(spans, rects, segments, self.settings):
            if not rr.intersects(r):
                continue
            item = self._gdt_item_from_frame(r, joined, pageno)
            if item is not None:
                self._enrich_gdt(page, item, r)
                items.append(item)
                gdt_span_ids.update(id(s) for s in inside)

        # 2) 普通尺寸（排除形位公差框内文字与纯公差碎片）
        cands = [s for s in spans if rr.intersects(s.bbox) and id(s) not in gdt_span_ids
                 and (looks_like_dimension_text(s.text) or is_gdt_frame_text_strict(s.text)
                      or re.match(r"^[+-]\d", norm_text(s.text)))]
        dims = [s for s in cands
                if (looks_like_dimension_text(s.text) or is_gdt_frame_text_strict(s.text))
                and not _is_tolerance_only(s.text)]
        dims.sort(key=lambda s: (round(s.cy), round(s.cx)))
        seen, used_ids = set(), set()
        for s in dims:
            if id(s) in used_ids:
                continue
            if is_gdt_frame_text_strict(s.text):
                joined = s.text
                used_ids.add(id(s))
            else:
                joined, used = _join_stacked(s, cands)
                used_ids.update(id(u) for u in used)
            if joined in seen:
                continue
            seen.add(joined)
            item = self._item_from_span(page, s, pageno)
            if item is not None:
                if not is_gdt_frame_text_strict(s.text):
                    if joined != norm_text(s.text):
                        parsed = parse_dimension_text(joined)
                        item.nominal = parsed["nominal"]
                        item.upper = parsed["upper"]
                        item.lower = parsed["lower"]
                        item.nominal_text = parsed.get("nominal_text", "")
                        item.upper_text = parsed.get("upper_text", "")
                        item.lower_text = parsed.get("lower_text", "")
                        item.kind = parsed["kind"]
                        _apply_iso2768(item, self.settings)
                    item.spec = joined
                else:
                    self._enrich_gdt(page, item, s.bbox)
                items.append(item)

        if not items and self.settings.ocr_enabled:
            spans = self._ocr_spans_for_page(page, pageno)
            rr = fitz.Rect(rect.x0 - 8, rect.y0 - 8, rect.x1 + 8, rect.y1 + 8)
            seen = set()
            for s in spans:
                if not rr.intersects(s.bbox):
                    continue
                if not (looks_like_dimension_text(s.text) or is_gdt_frame_text_strict(s.text)):
                    continue
                if _is_tolerance_only(s.text):
                    continue
                if s.text.strip() in seen:
                    continue
                seen.add(s.text.strip())
                item = self._item_from_text(s.text, s.bbox.x0, s.bbox.y0,
                                            s.bbox.x1, s.bbox.y1, pageno)
                if item is not None:
                    if item.kind == "gdt":
                        self._enrich_gdt(page, item, s.bbox)
                    items.append(item)

        items.sort(key=lambda it: (round(it.y0), round(it.x0)))
        return items

    @staticmethod
    def dedupe(items: list) -> list:
        """去重：同页同类型同规格且位置接近（中心距 < 20pt 或 bbox 重叠过半）
        视为同一标注的重复识别，只保留第一个。"""
        out = []
        for it in items:
            dup = False
            for u in out:
                if u.page != it.page or u.kind != it.kind or u.spec != it.spec:
                    continue
                dc = math.hypot((u.x0 + u.x1) / 2 - (it.x0 + it.x1) / 2,
                                (u.y0 + u.y1) / 2 - (it.y0 + it.y1) / 2)
                if dc < 20.0:
                    dup = True
                    break
                ix0, iy0 = max(u.x0, it.x0), max(u.y0, it.y0)
                ix1, iy1 = min(u.x1, it.x1), min(u.y1, it.y1)
                if ix1 > ix0 and iy1 > iy0:
                    inter = (ix1 - ix0) * (iy1 - iy0)
                    a1 = max((u.x1 - u.x0) * (u.y1 - u.y0), 1e-6)
                    a2 = max((it.x1 - it.x0) * (it.y1 - it.y0), 1e-6)
                    if inter > 0.5 * min(a1, a2):
                        dup = True
                        break
            if not dup:
                out.append(it)
        return out
