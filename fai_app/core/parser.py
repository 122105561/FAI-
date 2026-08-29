# -*- coding: utf-8 -*-
"""尺寸标注文本解析：把 'Ø47±0.025'、'M6×1'、'2×Ø5.2'、'45°' 等解析为数据。"""

from __future__ import annotations

import re

from . import fits


DIAMETER_CHARS = "⌀Øøϕφ∅Φ"
PLUSMINUS = "±"

# 常见 GD&T 符号 unicode -> 中文名
GDT_SYMBOLS = {
    "⊕": "位置度", "⧉": "位置度", "⌖": "位置度", "⨁": "位置度",
    "◎": "同轴度", "○": "圆度", "◯": "圆度", "⌭": "圆柱度", "⌰": "全跳动", "↗": "圆跳动",
    "⊥": "垂直度", "⟂": "垂直度", "⏊": "垂直度", "⏋": "垂直度",
    "∠": "倾斜度", "∡": "倾斜度", "∥": "平行度", "⏥": "平面度", "▱": "平面度", "▭": "平面度",
    "⌒": "线轮廓度", "⌓": "面轮廓度",
    "—": "直线度", "－": "直线度", "⎯": "直线度", "─": "直线度",
}

# 修正符号（圆内字母）
MODIFIERS = {
    "Ⓜ": "最大实体(M)", "Ⓛ": "最小实体(L)", "Ⓔ": "包容要求(E)",
    "Ⓢ": "独立原则(S)", "Ⓟ": "可逆要求(P)", "Ⓣ": "相切平面(T)",
    "Ⓚ": "K", "Ⓝ": "N", "Ⓠ": "Q", "Ⓡ": "R", "Ⓤ": "U",
}

# 一些 CAD 字体里形位公差字符落在 PUA 区，按常见映射归一化
GDT_PUA_MAP = {
    0xE000: "位置度", 0xE001: "同轴度", 0xE002: "对称度", 0xE003: "平行度",
    0xE004: "垂直度", 0xE005: "倾斜度", 0xE006: "圆柱度", 0xE007: "平面度",
    0xE008: "圆度", 0xE009: "直线度", 0xE00A: "线轮廓度", 0xE00B: "面轮廓度",
    0xE00C: "圆跳动", 0xE00D: "全跳动", 0xE00E: "位置度", 0xE00F: "最大实体(M)",
}


def norm_text(s: str, font: str = "") -> str:
    """把常见变体统一为便于解析的形式。"""
    if not s:
        return ""
    s = s.replace("⌀", "Ø").replace("ϕ", "Ø").replace("φ", "Ø").replace("∅", "Ø")
    s = s.replace("Φ", "Ø").replace("ø", "Ø")
    s = s.replace("×", "×").replace("✕", "×").replace("X", "×").replace("x", "×")
    s = s.replace("°", "°").replace("˚", "°").replace("⋅", ".")
    s = s.replace("−", "-").replace("＋", "+")
    s = s.replace(",", ".")
    s = s.replace("‡", "±").replace("±", "±")
    s = s.replace("⑦", "Ø")  # OCR 常把 Ø 读成圈7
    s = s.replace("②", "Ø")  # OCR 常把 Ø 读成圈2
    s = s.replace("¢", "Ø").replace("©", "Ø").replace("$", "Ø")  # OCR 常把 Ø 读成 ¢/©/$
    # 全角字符转半角
    s = s.translate(str.maketrans(
        "０１２３４５６７８９．，（）",
        "0123456789.,()",
    ))
    s = s.replace("，", ",")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def gdt_name_of_char(ch: str) -> str | None:
    if not ch or len(ch) != 1:
        return None
    if ch in GDT_SYMBOLS:
        return GDT_SYMBOLS[ch]
    if ord(ch) in GDT_PUA_MAP:
        return GDT_PUA_MAP[ord(ch)]
    if ch in MODIFIERS:
        return MODIFIERS[ch]
    return None


def _num(s: str) -> float | None:
    s = s.strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _trim_noise_digits(s: str) -> str:
    """清理 OCR 粘连在数值末尾的噪声：
    8.41011→8.410、12.37511→12.375、11.0001→11.000。
    只处理明确模式，避免误伤 1.511、0.0001 这类合法值。"""
    m = re.match(r"^(\d+\.\d+)$", s)
    if not m:
        return s
    int_part, frac = s.split(".")
    if len(frac) <= 3:
        return s
    # 小数部分超过3位且末尾是 "11"，去掉后正好3位
    if frac.endswith("11") and len(frac) - 2 == 3:
        return int_part + "." + frac[:-2]
    # 整数部分≥2位、小数部分4位且末尾是 "1"，去掉后3位
    if len(int_part) >= 2 and len(frac) == 4 and frac.endswith("1"):
        return int_part + "." + frac[:-1]
    return s


def _num_clean(s: str) -> float | None:
    return _num(_trim_noise_digits(s))


def _text_clean(s: str) -> str:
    """返回保留图纸小数位的文字（清理尾部噪声）。"""
    out = _trim_noise_digits(str(s).strip())
    if out.startswith("."):
        out = "0" + out  # ".188" → "0.188"
    return out


def _text_upper(s: str) -> str:
    """上偏差显示文字：去掉前导 +。"""
    return _text_clean(s).lstrip("+")


def _text_lower(s: str) -> str:
    """下偏差显示文字：保留符号。"""
    return _text_clean(s)


def _decimals_of(s: str) -> int:
    m = re.search(r"\.(\d+)", str(s))
    return len(m.group(1)) if m else 0


def _clean(s: str) -> str:
    return s.replace(" ", "")


def _tol_from_plusminus(tol: str) -> tuple[float | None, float | None] | None:
    t = _num(tol)
    if t is None:
        return None
    return (t, -t)


def parse_dimension_text(raw: str, font: str = "") -> dict:
    """解析单个标注文本。

    返回 dict: kind, spec(原始), nominal, upper, lower, qty, gdt_symbol, datums, modifier
    """
    text = norm_text(raw, font)
    result = {
        "kind": "other", "spec": raw.strip(), "nominal": None,
        "upper": None, "lower": None, "qty": 1,
        "nominal_text": "", "upper_text": "", "lower_text": "",
        "gdt_symbol": "", "datums": [], "modifier": "", "reference": False,
        "unit": "",
    }
    t = _clean(text)
    if not t:
        return result

    # (×2) / (x2) / (2×) 数量前缀（如 "(x2) Ø10.5"）→ 2×Ø10.5
    m = re.match(r"^\(×(\d+)\)(.*)$", t)
    if not m:
        m = re.match(r"^\((\d+)×\)(.*)$", t)
    if m:
        t = f"{m.group(1)}×{m.group(2)}"

    # ---- 粗糙度符号前缀 "√Ra 3.2" / "√32.4"（OCR 常把符号一并读出）----
    rough_mark = t[0] in "√✓▽▼"
    if rough_mark:
        t = t[1:].strip()
        if not t:
            return result
        m = re.match(r"^(?:R(?:a|z|y|t|ma[x×]|min)\s*)?(\.?\d+(?:\.\d+)?)"
                     r"(?:\s*/\s*(\d+(?:\.\d+)?))?$", t, re.IGNORECASE)
        if m:
            v1 = _num(m.group(1))
            v2 = _num(m.group(2)) if m.group(2) else None
            if v1 is not None:
                n = max(v1, v2) if v2 is not None else v1
                spec = re.sub(r"(?i)ma×", "max", raw.strip())
                result.update(kind="roughness", spec=spec, nominal=n,
                              upper=0.0, lower=-n)
                result["nominal_text"] = _text_clean(m.group(1))
                return result

    # Ø 被 OCR 读成前导 0：仅当整段是（数量×）0数字…时还原为直径
    # （如 013→Ø13、2×09.5→2×Ø9.5），避免误改 DC01 这类文字
    t_noqty = re.sub(r"^(?:-?\d+[×x])?", "", t)
    if re.match(r"^0\d+(?:\.\d+)?", t_noqty):
        t = re.sub(r"(?<!\d)0(?=\d)", "Ø", t)

    if re.fullmatch(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}", t):
        return result  # 日期
    # 参考尺寸：(100) / （170） 等，去掉最外层括号
    if len(t) >= 2 and t[0] == "(" and t[-1] == ")":
        inner = t[1:-1]
        if inner:
            result["reference"] = True
            t = inner

    # ---- 英寸双单位标注 "3.33 [84.5]"：剥离方括号公制换算，按英寸解析 ----
    m = re.match(r"^(.*?)\s*\[(\d+(?:\.\d+)?)\]\s*$", t)
    if m and m.group(1):
        t = m.group(1).strip()
        result["unit"] = "英寸"
    if not result["unit"] and re.match(r"^\.\d", t):
        result["unit"] = "英寸"  # 无前导零小数是英制习惯（.76 / .125×45°）

    # ---- 螺纹 M6×1 / M6×1-6H / M6 ----
    m = re.match(r"^M(\d+(?:\.\d+)?)(?:[×x](\d+(?:\.\d+)?))?(?:[-/](\d+[A-Za-z]{1,2}(?:/\d+[A-Za-z]{1,2})?))?$", t)
    if m:
        result.update(kind="thread", nominal=_num(m.group(1)))
        return result

    # ---- 角度 45° / 45°±0.5° / 30°20′ ----
    m = re.match(r"^(\d+(?:\.\d+)?)°(?:\s*±\s*(\d+(?:\.\d+)?)\s*°?)?$", t)
    if m:
        tol = _tol_from_plusminus(m.group(2)) if m.group(2) else None
        result.update(kind="angle", nominal=_num(m.group(1)),
                      upper=(tol[0] if tol else None), lower=(tol[1] if tol else None))
        result["nominal_text"] = _text_clean(m.group(1))
        if m.group(2):
            result["upper_text"] = _text_upper(m.group(2))
            result["lower_text"] = "-" + _text_clean(m.group(2))
        return result
    m = re.match(r"^(\d+)°(\d+)′$", t)
    if m:
        result.update(kind="angle", nominal=_num(m.group(1)) + _num(m.group(2)) / 60.0)
        result["nominal_text"] = _text_clean(m.group(1)) + "." + _text_clean(m.group(2))
        return result
    # 角度符号被 OCR 误读：45.5o / 45.5O / 45.5°2
    m = re.match(r"^(\d+(?:\.\d+)?)[°oO](\d)?$", t)
    if m:
        result.update(kind="angle", nominal=_num(m.group(1)))
        result["nominal_text"] = _text_clean(m.group(1))
        return result

    # ---- 倒角 C1.5 / 1.5×45° ----
    m = re.match(r"^[cC](\.?\d+(?:\.\d+)?)$", t)
    if m:
        result.update(kind="chamfer", nominal=_num(m.group(1)))
        result["nominal_text"] = _text_clean(m.group(1))
        return result
    m = re.match(r"^(\.?\d+(?:\.\d+)?)[×x]45°$", t)
    if m:
        result.update(kind="chamfer", nominal=_num(m.group(1)), spec=raw.strip())
        result["nominal_text"] = _text_clean(m.group(1))
        return result

    # ---- 表面粗糙度 Ra3.2 / Rz12.5 / Rmax6.3 / Ra 3.2/6.3 ----
    m = re.match(r"^R(?:a|z|y|t|ma[x×]|min)\s*(\d+(?:\.\d+)?)(?:\s*/\s*(\d+(?:\.\d+)?))?$",
                 t, re.IGNORECASE)
    if m:
        v1 = _num(m.group(1))
        v2 = _num(m.group(2)) if m.group(2) else None
        if v1 is not None:
            n = max(v1, v2) if v2 is not None else v1
            # 按用户要求：粗糙度按负公差记录（0/-t）
            spec = re.sub(r"(?i)ma×", "max", raw.strip())
            result.update(kind="roughness", spec=spec, nominal=n, upper=0.0, lower=-n)
            result["nominal_text"] = _text_clean(m.group(1))
            return result

    # ---- 带数量 2×Ø5.2 / 2-Ø5 / 2×R50 / 4×M3 ----
    m = re.match(r"^-?(\d+)(?:[×x](S?R|Ø|M|)|-(S?R|Ø|M))(\.?\d+(?:\.\d+)?)(.*)$", t)
    if m:
        qty = _num(m.group(1))
        prefix = (m.group(2) or m.group(3) or "")
        rest = m.group(5)
        nominal = _num_clean(m.group(4))
        upper = lower = None
        if rest.startswith("±"):
            tol = _num(rest[1:])
            if tol is not None:
                upper, lower = tol, -tol
                result["upper_text"] = _text_upper(rest[1:])
                result["lower_text"] = "-" + _text_clean(rest[1:])
        elif "/" in rest:
            parts = rest.split("/")
            upper = _num(parts[0])
            lower = _num(parts[1]) if len(parts) > 1 else None
            result["upper_text"] = _text_upper(parts[0])
            if len(parts) > 1:
                result["lower_text"] = _text_lower(parts[1])
        elif re.match(r"^[+-]\d", rest):
            dev = _num(rest)
            upper, lower = (dev, 0.0) if dev >= 0 else (0.0, dev)
            result["upper_text"] = _text_upper(rest) if dev >= 0 else "0"
            result["lower_text"] = _text_lower(rest) if dev < 0 else "0"
        elif rest:
            result.update(kind="other", spec=raw.strip(), nominal=nominal, qty=qty)
            result["nominal_text"] = _text_clean(m.group(4))
            return result
        kind = ("thread" if prefix == "M"
                else "diameter" if prefix == "Ø"
                else "radius" if prefix in ("R", "SR")
                else "linear")
        result.update(kind=kind,
                      nominal=nominal, upper=upper, lower=lower, qty=qty)
        result["nominal_text"] = _text_clean(m.group(4))
        return result

    # ---- 最小/最大值范围 "X MIN Y MAX" / "X MAX Y MIN" / "X MIN / Y MAX" ----
    m = re.match(
        r"^(\d+(?:\.\d+)?)\s*(?:MIN\.?)\s*(?:[-/]\s*)?(\d+(?:\.\d+)?)\s*(?:MA[X×]\.?)$",
        t, re.IGNORECASE)
    if not m:
        m = re.match(
            r"^(\d+(?:\.\d+)?)\s*(?:MA[X×]\.?)\s*(?:[-/]\s*)?(\d+(?:\.\d+)?)\s*(?:MIN\.?)$",
            t, re.IGNORECASE)
    if m:
        a, b = _num(m.group(1)), _num(m.group(2))
        if a is not None and b is not None:
            lo, hi = min(a, b), max(a, b)
            dec = max(_decimals_of(m.group(1)), _decimals_of(m.group(2)))
            result.update(kind="linear", nominal=lo,
                          upper=round(hi - lo, 6), lower=0.0)
            result["nominal_text"] = f"{lo:.{dec}f}"
            result["upper_text"] = f"{hi - lo:.{dec}f}"
            result["lower_text"] = "0"
            return result

    # ---- 直径 Ø47 / Ø47±0.025 / Ø47 +0.025/0 ----
    m = re.match(r"^(Ø)(\.?\d+(?:\.\d+)?)(.*)$", t)
    if m:
        nominal = _num_clean(m.group(2))
        rest = m.group(3)
        upper = lower = None
        kind = "diameter"
        if rest.startswith("±"):
            tol = _num(rest[1:])
            if tol is not None:
                upper, lower = tol, -tol
                result["upper_text"] = _text_upper(rest[1:])
                result["lower_text"] = "-" + _text_clean(rest[1:])
        elif "/" in rest:
            parts = rest.split("/")
            upper = _num(parts[0])
            lower = _num(parts[1]) if len(parts) > 1 else None
            result["upper_text"] = _text_upper(parts[0])
            if len(parts) > 1:
                result["lower_text"] = _text_lower(parts[1])
        elif re.match(r"^[+-]\d", rest):
            upper = _num(rest)
            lower = 0.0
            result["upper_text"] = _text_upper(rest) if upper >= 0 else "0"
            result["lower_text"] = "0" if upper >= 0 else _text_lower(rest)
        elif not rest:
            pass
        else:
            # 配合 H7 / H7g6 / f7
            m2 = re.match(r"^([A-Za-z]{1,2}\d{1,2}(?:[/-]?[a-z]{1,2}\d{1,2})?|Js\d{1,2}|js\d{1,2})$", rest)
            if m2 and nominal is not None:
                tol_pair = _fit_tol(nominal, m2.group(1))
                if tol_pair:
                    upper, lower = tol_pair
                    kind = "fit"
            else:
                result.update(kind="other", spec=raw.strip(), nominal=nominal)
                return result
        result.update(kind=kind, nominal=nominal, upper=upper, lower=lower)
        result["nominal_text"] = _text_clean(m.group(2))
        return result

    # ---- 半径 R5 / R5±0.1 / SR10 ----
    m = re.match(r"^(S?R)(\.?\d+(?:\.\d+)?)(.*)$", t)
    if m:
        nominal = _num_clean(m.group(2))
        rest = m.group(3)
        upper = lower = None
        if rest.startswith("±"):
            tol = _num(rest[1:])
            if tol is not None:
                upper, lower = tol, -tol
                result["upper_text"] = _text_upper(rest[1:])
                result["lower_text"] = "-" + _text_clean(rest[1:])
        elif "/" in rest:
            parts = rest.split("/")
            upper = _num(parts[0]); lower = _num(parts[1]) if len(parts) > 1 else None
            result["upper_text"] = _text_upper(parts[0])
            if len(parts) > 1:
                result["lower_text"] = _text_lower(parts[1])
        result.update(kind="radius", nominal=nominal, upper=upper, lower=lower)
        result["nominal_text"] = _text_clean(m.group(2))
        return result

    # ---- 纯数量 + 上下偏差堆叠 "47 +0.025/0" / "47 0/-0.05" ----
    m = re.match(r"^(\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)\s*/\s*([+-]?\d+(?:\.\d+)?)$", t)
    if m:
        result.update(kind="linear", nominal=_num_clean(m.group(1)),
                      upper=_num(m.group(2)), lower=_num(m.group(3)))
        result["nominal_text"] = _text_clean(m.group(1))
        result["upper_text"] = _text_upper(m.group(2))
        result["lower_text"] = _text_lower(m.group(3))
        return result
    # CAD 堆叠无分隔符样式 "12.25+0.000-0.030"（第二个偏差自带符号）
    m = re.match(r"^(\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)$", t)
    if m:
        result.update(kind="linear", nominal=_num_clean(m.group(1)),
                      upper=_num(m.group(2)), lower=_num(m.group(3)))
        result["nominal_text"] = _text_clean(m.group(1))
        result["upper_text"] = _text_upper(m.group(2))
        result["lower_text"] = _text_lower(m.group(3))
        return result
    m = re.match(r"^(\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)$", t)
    if m:
        n = _num_clean(m.group(1))
        dev = _num(m.group(2))
        if n is not None and dev is not None and abs(dev) < abs(n) / 4.0:
            # 47-0.1：单侧偏差
            upper, lower = (dev, 0.0) if dev >= 0 else (0.0, dev)
            result.update(kind="linear", nominal=n, upper=upper, lower=lower)
            result["nominal_text"] = _text_clean(m.group(1))
            result["upper_text"] = _text_upper(m.group(2)) if dev >= 0 else "0"
            result["lower_text"] = "0" if dev >= 0 else _text_lower(m.group(2))
        else:
            # 47.0-47.1：极限尺寸 → 最小值做标准值，差值做上公差
            second = abs(dev)
            lo, hi = min(n, second), max(n, second)
            result.update(kind="linear", nominal=lo,
                          upper=round(hi - lo, 6), lower=0.0)
            result["nominal_text"] = _text_clean(m.group(1)) if lo == n else _text_clean(str(second))
            dec = _decimals_of(m.group(1))
            result["upper_text"] = f"{hi - lo:.{dec}f}"
            result["lower_text"] = "0"
        return result
    m = re.match(r"^(\d+(?:\.\d+)?)±(\d+(?:\.\d+)?)$", t)
    if m:
        tol = _num(m.group(2))
        result.update(kind="linear", nominal=_num_clean(m.group(1)), upper=tol, lower=-tol)
        result["nominal_text"] = _text_clean(m.group(1))
        result["upper_text"] = _text_upper(m.group(2))
        result["lower_text"] = "-" + _text_clean(m.group(2))
        return result
    m = re.match(r"^(\.?\d+(?:\.\d+)?)$", t)
    if m:
        result.update(kind="linear", nominal=_num_clean(m.group(1)))
        result["nominal_text"] = _text_clean(m.group(1))
        return result

    # ---- 极限尺寸 47.0-47.1 ----
    m = re.match(r"^(\d+(?:\.\d+)?)\s*[-~]\s*(\d+(?:\.\d+)?)$", t)
    if m:
        lo = _num(m.group(1)); hi = _num(m.group(2))
        if lo is not None and hi is not None:
            if hi < lo:
                lo, hi = hi, lo
            result.update(kind="linear", nominal=lo, upper=round(hi - lo, 6), lower=0.0)
            result["nominal_text"] = _text_clean(str(lo))
            dec = max(_decimals_of(m.group(1)), _decimals_of(m.group(2)))
            result["upper_text"] = f"{hi - lo:.{dec}f}"
            result["lower_text"] = "0"
        return result

    # ---- 线性配合 47H7 / 20H7g6 / 47 h7 ----
    m = re.match(r"^(\d+(?:\.\d+)?)([A-Za-z]{1,2}\d{1,2}(?:[/-]?[a-z]{1,2}\d{1,2})?|Js\d{1,2}|js\d{1,2})$", t)
    if m:
        nominal = _num(m.group(1))
        tol_pair = _fit_tol(nominal, m.group(2))
        if tol_pair:
            result.update(kind="fit", nominal=nominal, upper=tol_pair[0], lower=tol_pair[1])
            result["nominal_text"] = _text_clean(m.group(1))
            return result

    # ---- 纯公差堆叠 "+0.025-0"（CAD 堆叠样式）----
    m = re.match(r"^([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)$", t)
    if m:
        result.update(kind="other", nominal=None, upper=_num(m.group(1)),
                      lower=0.0 if float(m.group(2)) == 0 else _num(m.group(2)))
        result["upper_text"] = _text_upper(m.group(1))
        result["lower_text"] = _text_lower(m.group(2))
        return result

    # ---- OCR 粘连文本兜底：从中提取尺寸子串 ----
    # 1) ± 公差（如 "7±0.5.1.163MINIMUM THREAD..."）
    m = re.search(r"(\d+(?:\.\d+)?)\s*±\s*(\d+(?:\.\d+)?)", t)
    if m:
        n, tol = _num_clean(m.group(1)), _num(m.group(2))
        result.update(kind="linear", nominal=n, upper=tol, lower=-tol)
        result["nominal_text"] = _text_clean(m.group(1))
        result["upper_text"] = _text_upper(m.group(2))
        result["lower_text"] = "-" + _text_clean(m.group(2))
        return result
    # 2) 堆叠 "24.5+0/-0.4" 混在文本里
    m = re.search(r"(\d+(?:\.\d+)?)\s*([+-]\d+(?:\.\d+)?)\s*/\s*([+-]?\d+(?:\.\d+)?)", t)
    if m:
        result.update(kind="linear", nominal=_num_clean(m.group(1)),
                      upper=_num(m.group(2)), lower=_num(m.group(3)))
        result["nominal_text"] = _text_clean(m.group(1))
        result["upper_text"] = _text_upper(m.group(2))
        result["lower_text"] = _text_lower(m.group(3))
        return result
    # 3) 单一偏差 "24,5-0,4."
    m = re.search(r"(\d+(?:\.\d+)?)\s*([+-]\d+(?:\.\d+)?)", t)
    if m:
        n, dev = _num_clean(m.group(1)), _num(m.group(2))
        if n is not None and dev is not None:
            if abs(dev) < abs(n) / 4:
                upper, lower = (dev, 0.0) if dev >= 0 else (0.0, dev)
                result.update(kind="linear", nominal=n, upper=upper, lower=lower)
                result["nominal_text"] = _text_clean(m.group(1))
                result["upper_text"] = _text_upper(m.group(2)) if dev >= 0 else "0"
                result["lower_text"] = "0" if dev >= 0 else _text_lower(m.group(2))
            else:
                second = abs(dev)
                lo, hi = min(n, second), max(n, second)
                result.update(kind="linear", nominal=lo,
                              upper=round(hi - lo, 6), lower=0.0)
                result["nominal_text"] = _text_clean(str(lo))
                dec = max(_decimals_of(m.group(1)), _decimals_of(m.group(2)))
                result["upper_text"] = f"{hi - lo:.{dec}f}"
                result["lower_text"] = "0"
            return result
    # 4) 数量型混在文本里
    m = re.search(r"(\d+)[×x](S?R|Ø|M|)(\.?\d+(?:\.\d+)?)", t)
    if m:
        prefix = m.group(2)
        kind = "diameter" if prefix == "Ø" else ("radius" if prefix else "linear")
        result.update(kind=kind, nominal=_num_clean(m.group(3)), qty=_num(m.group(1)))
        result["nominal_text"] = _text_clean(m.group(3))
        return result
    # 5) 纯数字
    m = re.search(r"(?<!\d)(\d+(?:\.\d+)?)(?!\d)", t)
    if m:
        result.update(kind="linear", nominal=_num_clean(m.group(1)))
        result["nominal_text"] = _text_clean(m.group(1))
        return result

    return result


def _fit_tol(nominal: float, fit_str: str) -> tuple[float, float] | None:
    """解析 'H7'、'H7g6'、'h7' 等，返回 (上偏差, 下偏差)。"""
    f = fit_str.replace("/", "").replace("-", "")
    m = re.match(r"^([A-Za-z]{1,2}\d{1,2})([a-z]{1,2}\d{1,2})?$", f)
    if not m:
        return None
    main = m.group(1)
    mm = re.match(r"^([A-Za-z]{1,2})(\d{1,2})$", main)
    if not mm:
        return None
    letter, it = mm.group(1), mm.group(2)
    if letter.lower() not in fits.SUPPORTED_FIT_LETTERS:
        return None
    try:
        return fits.fit_tolerance(nominal, letter, it)
    except Exception:
        return None


def looks_like_dimension_text(raw: str, font: str = "") -> bool:
    """快速判断文本是否像尺寸标注（用于候选筛选）。"""
    t = norm_text(raw, font).replace(" ", "")
    if not t:
        return False
    if len(t) >= 2 and t[0] == "(" and t[-1] == ")":
        t = t[1:-1]  # 参考尺寸 (100)
    m = re.match(r"^(.*?)\[(\d+(?:\.\d+)?)\]$", t)
    if m and m.group(1):
        t = m.group(1)  # 英寸双单位 "3.33 [84.5]"
    if re.search(r"[+-]\d+(?:\.\d+)?\s*/\s*[+-]?\d+(?:\.\d+)?", t):
        return True  # 堆叠公差 47+0.025/0
    if re.search(r"\d+(?:\.\d+)?[+-]\d+(?:\.\d+)?[+-]\d+(?:\.\d+)?", t):
        return True  # CAD 无分隔符堆叠公差 12.25+0.000-0.030
    if re.search(r"\d+(?:\.\d+)?\s*(?:MIN|MA[X×])", t, re.IGNORECASE):
        return True  # 最小值/最大值标注 166.176 MIN 166.186 MAX
    if re.fullmatch(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}", t):
        return False  # 日期
    if t and t[0] in "√✓▽▼":
        return re.search(r"\d", t) is not None  # 粗糙度符号 + 数值
    if re.match(r"^\d+(?:\.\d+)?[°oO](\d)?$", t):
        return True  # 角度（° 被 OCR 误读成 o/O/数字）
    if re.match(r"^\d+(?:[×x](?:S?R|Ø|M|)|-(?:S?R|Ø|M))\.?\d+(?:\.\d+)?(?:[±+-]\d+(?:\.\d+)?)?$", t):
        return True  # 数量×半径/直径/螺纹
    if any(c in t for c in "⌀Øøϕφ∅Φ±°"):
        return re.search(r"\d", t) is not None
    if re.match(r"^[MRS][\d×.\-±/]+", t):
        return True
    if re.match(r"^R(?:a|z|y|t|ma[x×]|min)\s*\d", t, re.IGNORECASE):
        return True  # 粗糙度 Ra3.2 / Rz12.5
    if re.match(r"^[Cc]\d+(?:\.\d+)?$", t):
        return True
    if re.match(r"^\.?\d[\d.,]*([×\-±][\d.]+)?([/+-][\d.]+)?$", t):
        return True
    if re.match(r"^\.\d+", t) and re.search(r"\d", t):
        return True  # 英寸无前导零小数 .76 / .125×45°
    if re.match(r"^\d[\d.,]*[A-Za-z]{1,2}\d{1,2}$", t):  # 配合
        return True
    return False


def parse_gdt_frame_text(raw: str, font: str = "") -> dict:
    """解析形位公差框格文本，如 '⌀0.05 A B'、'⊥0.1 Ⓜ A'。"""
    text = norm_text(raw, font)
    result = {"gdt_symbol": "", "nominal": None, "upper": None, "lower": None,
              "datums": [], "modifier": "", "spec": raw.strip()}
    if not text:
        return result

    # OCR 常见符号误读映射：中→位置度(⧉)，L→垂直度，T→平面度，D→轮廓度，O→Ø
    OCR_SYMBOL_LETTERS = {"L": "垂直度", "T": "平面度", "D": "轮廓度"}
    CN_NAMES = ["面轮廓度", "线轮廓度", "轮廓度", "平面度", "垂直度", "平行度",
                "同轴度", "对称度", "位置度", "圆度", "圆柱度", "圆跳动", "全跳动",
                "直线度", "倾斜度"]

    # ---- 先扫描单字符符号（⊥ ◎ ⌖ Ⓜ 等），从文本中剥离 ----
    sym = None
    modifier = ""
    rest = []
    for ch in text:
        name = gdt_name_of_char(ch)
        if name and sym is None and ch not in MODIFIERS:
            sym = name
            continue
        if ch in MODIFIERS:
            modifier = MODIFIERS[ch]
            continue
        rest.append(ch)
    text = "".join(rest)

    # ---- 中文标注的形位公差名称：轮廓度 0.2 A ----
    if not sym:
        for name in CN_NAMES:
            if text.startswith(name):
                sym = name
                text = text[len(name):]
                break

    # ---- 展开粘连 token：L0.1A / D1AB / 0.1A / O1 ----
    tokens: list = []
    for tk in text.split():
        tk = tk.strip(".,;:")
        tk = tk.replace("%", "").replace("&", "")
        # Ø 后接数字: Ø0.1
        m = re.match(r"^([Ø⌀])(\d+(?:\.\d+)?)$", tk)
        if m:
            tokens += ["Ø", m.group(2)]
            continue
        # 字母+数值+字母: L0.1A
        m = re.match(r"^([A-Z])([±-]?\d+(?:\.\d+)?)([A-Z]{1,3})$", tk)
        if m:
            tokens += [m.group(1), m.group(2), m.group(3)]
            continue
        # O 后接数字: O1 → Ø1
        m = re.match(r"^O(\d+(?:\.\d+)?)$", tk)
        if m:
            tokens += ["Ø", m.group(1)]
            continue
        # 字母+数值: L0.1 / A3
        m = re.match(r"^([A-Z])([±-]?\d+(?:\.\d+)?)$", tk)
        if m:
            tokens += [m.group(1), m.group(2)]
            continue
        # 数值+字母: 0.1A / 0.1AB
        m = re.match(r"^([±-]?\d+(?:\.\d+)?)([A-Z]{1,3})$", tk)
        if m:
            tokens += [m.group(1), m.group(2)]
            continue
        tokens.append(tk)

    value = None
    datum_tokens: list = []
    pending_diameter = False
    for tk in tokens:
        if not tk:
            continue
        name = gdt_name_of_char(tk)
        if name and sym is None:
            if tk in MODIFIERS:
                modifier = MODIFIERS.get(tk, tk)
            else:
                sym = name
            continue
        if len(tk) == 1 and tk in OCR_SYMBOL_LETTERS and sym is None:
            sym = OCR_SYMBOL_LETTERS[tk]
            continue
        if tk in ("Ø", "⌀"):
            pending_diameter = True
            continue
        if tk in "ⓂⓁⒺⓈⓅⓉⓀⓃⓆⓇⓊ":
            modifier = MODIFIERS.get(tk, tk)
            continue
        if tk in ("—", "－") and sym is None:
            sym = "直线度"
            continue
        m = re.match(r"^([—－])(\d+(?:\.\d+)?)$", tk)
        if m and sym is None:
            sym = "直线度"
            value = _num(m.group(2))
            continue
        m = re.match(r"^([±-])?(\d+(?:\.\d+)?)$", tk)
        if m and value is None:
            sign = m.group(1)
            val = _num(m.group(2))
            if sign == "-":
                val = -val
            value = val
            continue
        # 基准字母（单个或多个连写）
        if re.match(r"^[A-Z]{1,3}$", tk):
            for ch in tk:
                if ch not in datum_tokens:
                    datum_tokens.append(ch)
            continue
        if value is None and re.match(r"^\d+(?:\.\d+)?$", tk):
            value = _num(tk)
            continue

    if not sym and pending_diameter and value is not None and datum_tokens:
        sym = "位置度"

    if value is not None:
        result["nominal"] = abs(value)
        if value >= 0:
            result["upper"], result["lower"] = value, 0.0
        else:
            result["upper"], result["lower"] = 0.0, value
    if sym:
        result["gdt_symbol"] = sym
    result["datums"] = datum_tokens
    result["modifier"] = modifier
    return result


def _looks_like_fit(text: str) -> bool:
    """判断是否像配合尺寸标注（如 6 F7 / Ø47H7 / Ø20H7g6 / 25f7）。"""
    t = (text or "").replace(" ", "").replace("⌀", "Ø")
    return bool(re.match(
        r"^Ø?\d+(?:\.\d+)?[A-Za-z]{1,2}\d{1,2}(?:[/-]?[A-Za-z]{1,2}\d{1,2})?$", t))


def is_gdt_frame_text(raw: str, font: str = "") -> bool:
    """判断一段文本是否为形位公差框格内容。"""
    t = norm_text(raw, font)
    if not t:
        return False
    if _looks_like_fit(t):
        return False  # 配合尺寸（6 F7 / Ø47H7）不是形位公差框
    if any(c in t for c in GDT_SYMBOLS):
        return True
    if any(ord(c) in GDT_PUA_MAP for c in t):
        return True
    if any(c in t for c in "ⓂⓁⒺⓈⓅⓉ"):
        return True
    # "0.05 A B" 型：数字 + 基准字母
    body = t.replace("Ø", "").replace("⌀", "")
    body = re.sub(r"^[LTD中]", "", body)  # OCR 把符号读成单字母
    tokens = body.replace(",", " ").split()
    flat = "".join(tokens)
    has_num = bool(re.search(r"\d", flat))
    has_datum = bool(re.search(r"[A-Z]", flat))
    return has_num and has_datum and len(tokens) <= 6


def is_gdt_frame_text_strict(raw: str, font: str = "") -> bool:
    """严格判定形位公差框文本：符号/数值/基准结构，且无多余内容。
    用于 OCR 场景，避免标题栏等噪音混入。"""
    text = norm_text(raw, font)
    if not text:
        return False
    if _looks_like_fit(text):
        return False  # 配合尺寸（6 F7 / Ø47H7）不是形位公差框
    if any(c in GDT_SYMBOLS or ord(c) in GDT_PUA_MAP or c in "ⓂⓁⒺⓈⓅⓉ" for c in text):
        return True

    OCR_LETTERS = set("LTD中")
    CN_NAMES = ["面轮廓度", "线轮廓度", "轮廓度", "平面度", "垂直度", "平行度",
                "同轴度", "对称度", "位置度", "圆度", "圆柱度", "圆跳动", "全跳动",
                "直线度", "倾斜度"]
    cn_symbol = False
    for name in CN_NAMES:
        if text.startswith(name):
            text = text[len(name):]
            cn_symbol = True
            break
    raw_tokens = [tk.strip(".,;:").replace("%", "").replace("&", "")
                  for tk in text.replace(",", " ").split() if tk.strip()]
    tokens: list = []
    for tk in raw_tokens:
        m = re.match(r"^([Ø⌀])(\d+(?:\.\d+)?)$", tk)  # Ø0.1
        if m:
            tokens += ["Ø", m.group(2)]
            continue
        m = re.match(r"^O(\d+(?:\.\d+)?)$", tk)  # O1 → Ø1
        if m:
            tokens += ["Ø", m.group(1)]
            continue
        m = re.match(r"^([A-Z])(\d+(?:\.\d+)?)([A-Z]{1,3})$", tk)  # L0.1A / D1AB
        if m:
            tokens += [m.group(1), m.group(2)] + list(m.group(3))
            continue
        m = re.match(r"^([A-Z])(\d+(?:\.\d+)?)$", tk)  # L0.1 / D1
        if m:
            tokens += [m.group(1), m.group(2)]
            continue
        m = re.match(r"^([±-]?\d+(?:\.\d+)?)([A-F]{1,3})$", tk)  # 0.1A / 0.1AB
        if m:
            tokens += [m.group(1)] + list(m.group(2))
            continue
        tokens.append(tk)
    if len(tokens) > 5:
        return False

    # 首 token 必须是符号字母/Ø/数值/修正符号，否则是"A3"这类非框内容
    first = tokens[0] if tokens else ""
    if not (first in OCR_LETTERS or first in ("Ø", "⌀")
            or first in "ⓂⓁⒺⓈⓅⓉ"
            or re.match(r"^[±-]?\d+(?:\.\d+)?$", first)
            or first in GDT_SYMBOLS):
        return False

    accounted = 0
    datums_found = False
    symbol_found = False
    for tk in tokens:
        if tk in OCR_LETTERS:
            accounted += 1
            symbol_found = True
            continue
        if tk in ("Ø", "⌀"):
            accounted += 1
            continue
        if re.match(r"^[±-]?\d+(?:\.\d+)?$", tk):
            accounted += 1
            continue
        if tk in "ⓂⓁⒺⓈⓅⓉ":
            accounted += 1
            continue
        if re.match(r"^[A-F]{1,3}$", tk):  # 基准字母常见 A~F
            accounted += 1
            datums_found = True
            continue
        return False
    if cn_symbol:
        return accounted >= 1
    if accounted >= 2 and (symbol_found or datums_found):
        return True
    return False
