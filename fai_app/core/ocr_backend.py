# -*- coding: utf-8 -*-
"""跨平台 OCR 后端。

- macOS：Vision 框架（ocr_mac）
- Windows：Windows.Media.Ocr（winocr 包，系统自带引擎，离线可用）
- 其他：返回空
"""

from __future__ import annotations

import sys


def ocr_available() -> bool:
    if sys.platform == "darwin":
        try:
            from .ocr_mac import ocr_available as a
            return a()
        except Exception:
            return False
    if sys.platform in ("win32", "cygwin"):
        try:
            import winocr  # noqa
            return True
        except Exception:
            return False
    return False


def ocr_image_bytes(png_bytes: bytes, languages=("zh-Hans", "en")) -> list:
    """识别 PNG 字节，返回 [(text, x0, y0, x1, y1)]，坐标为图像像素（原点左上）。"""
    if not png_bytes:
        return []
    if sys.platform == "darwin":
        from .ocr_mac import ocr_image_bytes as impl
        return impl(png_bytes, languages)
    if sys.platform in ("win32", "cygwin"):
        return _win_ocr(png_bytes, languages)
    return []


def ocr_page(page, scale: float = 3.0, preprocess: bool = False) -> list:
    """渲染页面并识别，返回与 extractor.Span 兼容的对象列表。

    ``preprocess=True`` 时在 OCR 前先做纠偏 + 对比度增强（实验性）。
    """
    if sys.platform == "darwin":
        from .ocr_mac import ocr_page as impl
        return impl(page, scale, preprocess=preprocess)
    import fitz
    from .extractor import Span
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
    png = pix.tobytes("png")
    if preprocess:
        try:
            from .preprocess import preprocess_png_bytes
            png = preprocess_png_bytes(png, deskew_enabled=True, denoise_enabled=False)
        except Exception:
            pass
    res = ocr_image_bytes(png)
    out = []
    for text, x0, y0, x1, y1 in res:
        r = fitz.Rect(x0 / scale, y0 / scale, x1 / scale, y1 / scale)
        out.append(Span(text=text, bbox=r, font="ocr", size=max(4.0, r.height)))
    return out


def _win_ocr(png_bytes: bytes, languages=("zh-Hans", "en")) -> list:
    """Windows.Media.Ocr（winocr 0.0.15+，底层为 winrt-windows-media-ocr）。

    中文识别依赖 Windows 已安装的 OCR 语言包；坐标原点在左上，与 PDF 页面一致。
    """
    try:
        import asyncio
        import winocr
        from winrt.windows.globalization import Language
        from winrt.windows.media.ocr import OcrEngine
    except Exception:
        return []

    # 解码 PNG -> RGBA8 原始字节（用 pymupdf，避免额外依赖 Pillow）
    try:
        import fitz
        pix = fitz.Pixmap(png_bytes)
        if pix.n != 4 or not pix.alpha:
            pix = fitz.Pixmap(fitz.csRGBA, pix)
        raw = pix.samples
        w, h = pix.width, pix.height
    except Exception:
        return []

    # 选择已安装的 OCR 语言（优先简体中文，其次英文）
    lang = None
    for cand in languages:
        try:
            if OcrEngine.is_language_supported(Language(cand)):
                lang = cand
                break
        except Exception:
            continue
    if lang is None:
        try:
            avail = list(OcrEngine.available_recognizer_languages)
            if avail:
                lang = avail[0].language_tag
        except Exception:
            return []
    if not lang:
        return []

    try:
        async def _await_result(awaitable):
            return await awaitable

        result = asyncio.run(_await_result(winocr.recognize_bytes(raw, w, h, lang)))
        out = []
        for line in getattr(result, "lines", None) or []:
            try:
                text = str(getattr(line, "text", "")).strip()
                if not text:
                    continue
                br = getattr(line, "bounding_rect", None)
                if br is None:
                    words = list(getattr(line, "words", None) or [])
                    if not words:
                        continue
                    xs, ys, xe, ye = [], [], [], []
                    for wd in words:
                        r = wd.bounding_rect
                        xs.append(float(r.x))
                        ys.append(float(r.y))
                        xe.append(float(r.x + r.width))
                        ye.append(float(r.y + r.height))
                    x0, y0, x1, y1 = min(xs), min(ys), max(xe), max(ye)
                else:
                    x0, y0 = float(br.x), float(br.y)
                    x1, y1 = float(br.x + br.width), float(br.y + br.height)
                out.append((text, x0, y0, x1, y1))
            except Exception:
                continue
        return out
    except Exception:
        return []
