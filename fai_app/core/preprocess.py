# -*- coding: utf-8 -*-
"""扫描图纸图像预处理：纠偏、去噪、对比度增强。

移植自 Dimension_Extractor（github.com/atharvayeole2023ainds-boop/Dimension_Extractor）
的 ``ImagePreprocessor``，改成适配 PyMuPDF 页面渲染出来的 BGR 图像。

用途：扫描版 / 拍照版图纸在 OCR 之前先跑一遍，能明显改善
macOS Vision / Windows OCR 的识别率，尤其是有轻微倾斜或灰蒙蒙的图纸。

注意：
- ``fastNlMeansDenoisingColored`` 对大图较慢，整页使用时建议把
  ``denoise_enabled`` 置 False，或只对局部裁剪区域开启。
- 这些函数都返回新图像，不修改原数组。
"""

from __future__ import annotations


def _cv():
    """惰性导入 cv2 / numpy，避免无 GUI 环境启动即报错。"""
    import cv2
    import numpy as np
    return cv2, np


def render_page(page, scale: float = 2.0):
    """把 PDF 页面渲染成 OpenCV 用的 BGR numpy 数组。

    返回 ``(bgr, scale)``。PyMuPDF 的 get_pixmap 默认输出 RGB，
    这里统一转成 BGR 供 cv2 使用。
    """
    import fitz
    import numpy as np

    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(
        pix.height, pix.width, pix.n
    )
    if pix.n == 4:
        img = img[:, :, :3]
    if pix.n == 3:
        img = img[:, :, ::-1].copy()  # RGB -> BGR
    elif pix.n == 1:
        cv2, _ = _cv()
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    return img, scale


def deskew(img, max_angle: float = 45.0):
    """用 HoughLines 估计倾斜角并转正。

    返回 ``(img, angle)``。倾斜角 |angle| < 0.5° 时不处理（避免无谓旋转）。
    """
    cv2, np = _cv()
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 50, 150, apertureSize=3)
    lines = cv2.HoughLines(edges, 1, np.pi / 180, 200)
    if lines is None:
        return img, 0.0

    angles = []
    for rho, theta in lines[:, 0]:
        deg = float(np.degrees(theta)) - 90.0
        if abs(deg) < max_angle:
            angles.append(deg)
    if not angles:
        return img, 0.0

    angle = float(np.median(angles))
    if abs(angle) < 0.5:
        return img, 0.0

    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w // 2, h // 2), angle, 1.0)
    return cv2.warpAffine(img, m, (w, h), borderMode=cv2.BORDER_REPLICATE), angle


def enhance(img, denoise: bool = True, clahe_clip: float = 3.0):
    """去噪 + CLAHE 对比度增强（LAB 空间只增强亮度通道，不偏色）。"""
    cv2, _ = _cv()
    if denoise:
        # 参数参考 OpenCV 官方文档示例；大图耗时较长。
        img = cv2.fastNlMeansDenoisingColored(img, None, 10, 10, 7, 21)
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=clahe_clip, tileGridSize=(8, 8))
    return cv2.cvtColor(cv2.merge((clahe.apply(l), a, b)), cv2.COLOR_LAB2BGR)


def preprocess(img, deskew_enabled: bool = True, denoise_enabled: bool = True,
               clahe_clip: float = 3.0):
    """完整预处理流水线：纠偏 -> 去噪 -> CLAHE。"""
    if deskew_enabled:
        img, _ = deskew(img)
    if denoise_enabled:
        img = enhance(img, denoise=True, clahe_clip=clahe_clip)
    else:
        # 只做 CLAHE，跳过慢速去噪
        cv2, _ = _cv()
        lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
        l, a, b = cv2.split(lab)
        clahe = cv2.createCLAHE(clipLimit=clahe_clip, tileGridSize=(8, 8))
        img = cv2.cvtColor(cv2.merge((clahe.apply(l), a, b)), cv2.COLOR_LAB2BGR)
    return img


def preprocess_page(page, scale: float = 2.0, deskew_enabled: bool = True,
                    denoise_enabled: bool = False):
    """渲染页面并预处理，返回 BGR 图像。整页默认跳过慢速去噪。"""
    img, _ = render_page(page, scale)
    return preprocess(img, deskew_enabled=deskew_enabled,
                      denoise_enabled=denoise_enabled)


def preprocess_png_bytes(png_bytes, deskew_enabled: bool = True,
                         denoise_enabled: bool = False) -> bytes:
    """预处理 PNG 字节（解码 -> 纠偏/增强 -> 重新编码 PNG）。

    用于在 OCR 前对整页/区域图像做增强；解码失败时原样返回。
    """
    if not png_bytes:
        return png_bytes
    cv2, np = _cv()
    arr = np.frombuffer(png_bytes, np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)  # BGR
    if img is None:
        return png_bytes
    img = preprocess(img, deskew_enabled=deskew_enabled,
                     denoise_enabled=denoise_enabled)
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        return png_bytes
    return buf.tobytes()
