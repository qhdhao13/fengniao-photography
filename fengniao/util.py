"""小工具：数值/曝光/快门字符串解析与格式化。"""
from __future__ import annotations

import re


def parse_seconds(label: str):
    """把快门标签解析成秒：'1/125' -> 0.008, '0.5' -> 0.5, '2.5s' -> 2.5, 'BULB' -> None"""
    s = str(label).strip().lower().replace("sec", "").replace("s", "").strip()
    if not s or "bulb" in s or "auto" in s:
        return None
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)", s)
    if m:
        a, b = float(m.group(1)), float(m.group(2))
        return a / b if b else None
    m = re.search(r"\d+(?:\.\d+)?", s)
    if m:
        try:
            return float(m.group(0))
        except ValueError:
            return None
    return None


def parse_ev(label: str):
    """曝光补偿标签解析成 EV：'+1 1/3' -> 1.333, '-2/3' -> -0.667, '0' -> 0.0"""
    s = str(label).strip().lower().replace("ev", "").strip()
    if s in ("", "auto"):
        return None
    sign = -1.0 if s.startswith("-") else 1.0
    body = s.lstrip("+-").replace("+", " ").replace("-", " ")
    total = 0.0
    for tok in body.split():
        try:
            if "/" in tok:
                a, b = tok.split("/")[:2]
                total += float(a) / float(b)
            else:
                total += float(tok)
        except (ValueError, ZeroDivisionError):
            return None
    return sign * total


def parse_number(label: str):
    """光圈/ISO 解析：'f/5.6' -> 5.6, '5.6 (1/3)' -> 5.6, 'ISO 400' -> 400"""
    s = str(label).strip().lower().replace("f/", "").replace("iso", "").strip()
    m = re.search(r"\d+(?:\.\d+)?", s)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def normalize(text: str) -> str:
    return re.sub(r"[\s_/()-]+", "", str(text).strip().lower())


def fmt_duration(seconds: float) -> str:
    seconds = int(round(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h{m:02d}m{s:02d}s"
    if m:
        return f"{m}m{s:02d}s"
    return f"{s}s"
