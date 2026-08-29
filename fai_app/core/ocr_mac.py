# -*- coding: utf-8 -*-
"""macOS Vision 框架 OCR（用于扫描版图纸）。

依赖 pyobjc-framework-Vision / Quartz；仅在 macOS 上可用。
"""

from __future__ import annotations

import os
import tempfile
import threading

_VISION_LOCK = threading.Lock()  # 串行化 Vision 调用，避免并发触发系统节流


def _import_vision():
    try:
        import Vision  # noqa
        from Foundation import NSURL  # noqa
        from Quartz import (  # noqa
            CGImageSourceCreateImageAtIndex,
            CGImageSourceCreateWithURL,
        )
        return Vision, NSURL, CGImageSourceCreateWithURL, CGImageSourceCreateImageAtIndex
    except Exception:
        return None


def ocr_available() -> bool:
    return _import_vision() is not None


def ocr_image_bytes(png_bytes: bytes, languages=("zh-Hans", "en")) -> list:
    """识别 PNG 字节，返回 [(text, x0, y0, x1, y1)]，坐标已换算为图像像素（原点左上）。"""
    mods = _import_vision()
    if mods is None:
        return []
    Vision, NSURL, create_src, create_img = mods
    fd, path = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    try:
        with open(path, "wb") as f:
            f.write(png_bytes)
        url = NSURL.fileURLWithPath_(path)
        src = create_src(url, None)
        if src is None:
            return []
        img = create_img(src, 0, None)
        if img is None:
            return []
        w = img.width if hasattr(img, "width") else None
        h = img.height if hasattr(img, "height") else None
        import Quartz
        w = Quartz.CGImageGetWidth(img)
        h = Quartz.CGImageGetHeight(img)

        with _VISION_LOCK:
            req = Vision.VNRecognizeTextRequest.alloc().init()
            req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
            req.setRecognitionLanguages_(list(languages))
            req.setUsesLanguageCorrection_(True)
            handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(img, None)
            ok, err = handler.performRequests_error_([req], None)
            if not ok:
                return []
            out = []
            for obs in req.results() or []:
                cand = obs.topCandidates_(1)
                if not cand or len(cand) == 0:
                    continue
                text = str(cand[0].string())
                bb = obs.boundingBox()
                bx, by, bw, bh = bb.origin.x, bb.origin.y, bb.size.width, bb.size.height
                x0 = bx * w
                y0 = (1.0 - by - bh) * h
                x1 = (bx + bw) * w
                y1 = (1.0 - by) * h
                out.append((text, x0, y0, x1, y1))
            return out
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def ocr_page(page, scale: float = 3.0, preprocess: bool = False) -> list:
    """渲染页面并用 OCR 识别，返回与 extractor.Span 兼容的结构。"""
    mat = fitz_matrix(scale)
    pix = page.get_pixmap(matrix=mat, alpha=False)
    png = pix.tobytes("png")
    if preprocess:
        try:
            from .preprocess import preprocess_png_bytes
            png = preprocess_png_bytes(png, deskew_enabled=True, denoise_enabled=False)
        except Exception:
            pass
    items = ocr_image_bytes(png)
    out = []
    from .extractor import Span
    import fitz
    for text, x0, y0, x1, y1 in items:
        r = fitz.Rect(x0 / scale, y0 / scale, x1 / scale, y1 / scale)
        size = max(4.0, r.height)
        out.append(Span(text=text, bbox=r, font="ocr", size=size))
    return out


def fitz_matrix(scale: float):
    import fitz
    return fitz.Matrix(scale, scale)
