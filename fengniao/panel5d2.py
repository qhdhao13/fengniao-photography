#!/usr/bin/env python3
"""风鸟摄影智能体 · 5D2 机背仿真渲染层（纯 PIL，不依赖 Tk）。

gui.py 只管事件和相机会话；"长什么样"全在这里：

  render_chrome()   1120x780 的 5D2 机背底图：液晶黑框 / 机背按键 / 转盘 / 主转盘 / 印字
  render_live()     实时取景屏：3:2 取景帧进 4:3 液晶（上下黑边）+ 5D2 叠层 + 可选 LCD 质感
  render_menu()     5D2 风格菜单（拍摄 / 回放 / 风鸟 / 设置 四个页签）
  render_play()     回放界面：照片 + 信息条 + 放大
  hit_test(dx,dy)   设计坐标下的点击命中：按键 / 转盘 / 主转盘

坐标全部用"设计坐标"（1120x780），窗口缩放由 gui.py 按 s = min(W/1120, H/780) 换算。
所有渲染函数都返回 PIL RGB 图，同尺寸，线程安全（只读 lru_cache 的字体/蒙版）。
"""
from __future__ import annotations

import math
import re
from functools import lru_cache

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFont

_RES = getattr(Image, "Resampling", Image)
BILINEAR = _RES.BILINEAR
LANCZOS = _RES.LANCZOS

# ---------------------------------------------------------------- 设计坐标布局
DESIGN_W, DESIGN_H = 1120, 780

LCD = (44, 112, 672, 504)            # 液晶显示区（4:3），x, y, w, h
BEZEL = (22, 88, 716, 552)           # 液晶黑边框

# 圆形按键：圆心 x, 圆心 y, 半径
ROUND = {
    "menu": (80, 50, 22),
    "info": (146, 50, 22),
    "play": (800, 52, 23),
    "del": (868, 52, 23),
    "zoom": (936, 52, 23),
    "shutter": (1060, 44, 30),
    "set": (934, 452, 62),
}
QCD = (934, 452, 150, 106)           # 快捷转盘：cx, cy, 外半径, 内半径
MAIN_DIAL = (1002, 86, 112, 26)      # 主转盘（快门上面的滚轮条）：x, y, w, h

MENU_VISIBLE = 6                     # 菜单一屏显示 6 行
INFO_LABELS = ("全显", "精简", "关")


# ---------------------------------------------------------------- 字体
FONT_PATHS = {
    "din": "/System/Library/Fonts/Supplemental/DIN Alternate Bold.ttf",
    "din_c": "/System/Library/Fonts/Supplemental/DIN Condensed Bold.ttf",
    "arial": "/System/Library/Fonts/Supplemental/Arial.ttf",
    "arial_b": "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "cjk": "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "cjk_b": "/System/Library/Fonts/STHeiti Medium.ttc",
}


@lru_cache(maxsize=256)
def font(kind: str, size: int):
    size = max(8, int(size))
    for k in (kind, "arial"):
        try:
            return ImageFont.truetype(FONT_PATHS[k], size)
        except Exception:
            continue
    return ImageFont.load_default()


# ---------------------------------------------------------------- 数值格式
def _fmt_ap(v) -> str:
    v = str(v or "").strip()
    if not v:
        return "–"
    s = v.lower().lstrip("f").lstrip("/")
    return "F" + s if s else v


def fmt_shutter(v) -> str:
    """快门：'1/125' 原样；浮点秒数换成 1/N（<=0.3s）或 Ns。"""
    s = str(v if v is not None else "").strip()
    if not s:
        return "–"
    if s.lower() == "bulb":
        return "BULB"
    if "/" in s:
        return s
    try:
        f = float(s)
    except ValueError:
        return s
    if f <= 0:
        return s
    if f >= 0.3:
        return f"{f:g}s"
    den = 1.0 / f
    if abs(den - round(den)) <= 0.02 * den:
        return f"1/{int(round(den))}"
    return s


def _to_float(v):
    m = re.search(r"[-+]?\d*\.?\d+", str(v or ""))
    try:
        return float(m.group(0)) if m else None
    except ValueError:
        return None


def _battery_pct(v) -> int:
    s = str(v or "").strip().lower()
    m = re.search(r"(\d+)", s)
    if m:
        return max(0, min(100, int(m.group(1))))
    if s in ("full", "已满", "满", "4"):
        return 100
    if s in ("empty", "空", "0"):
        return 0
    return 66 if s else 0


def _mode_short(v) -> str:
    s = str(v or "").strip()
    table = {"manual": "M", "m": "M", "bulb": "B", "av": "Av", "tv": "Tv", "p": "P",
             "auto": "A", "aperture": "Av", "shutter": "Tv"}
    return table.get(s.lower(), s[:4] or "–")


# ---------------------------------------------------------------- 机背底图
def _btn(d, cx, cy, r, label=None, glyph=None, fsize=None, fk="arial_b"):
    d.ellipse([cx - r, cy - r + 2, cx + r, cy + r + 2], fill="#090a0b")
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill="#25282b", outline="#0b0c0d", width=2)
    d.ellipse([cx - r + 4, cy - r + 4, cx + r - 4, cy + r - 4], fill="#2e3236")
    d.arc([cx - r + 4, cy - r + 4, cx + r - 4, cy + r - 4], start=205, end=335, fill="#4f565d", width=2)
    if glyph:
        _glyph(d, glyph, cx, cy, r)
    if label:
        f = font(fk, fsize or max(11, int(r * 0.62)))
        d.text((cx, cy), label, font=f, fill="#dfe3e8", anchor="mm")


def _glyph(d, g, cx, cy, r):
    c = "#dfe3e8"
    if g == "play":
        d.polygon([(cx - r * 0.30, cy - r * 0.44), (cx - r * 0.30, cy + r * 0.44), (cx + r * 0.48, cy)],
                  fill="#8fc1f0")
    elif g == "trash":
        s = r * 0.5
        d.line([(cx - s, cy - s * 0.72), (cx + s, cy - s * 0.72)], fill=c, width=3)
        d.rectangle([cx - s * 0.26, cy - s * 1.08, cx + s * 0.26, cy - s * 0.74], outline=c, width=2)
        d.rectangle([cx - s * 0.78, cy - s * 0.55, cx + s * 0.78, cy + s], outline=c, width=3)
        for k in (-0.34, 0.0, 0.34):
            d.line([(cx + s * k, cy - s * 0.25), (cx + s * k, cy + s * 0.68)], fill=c, width=2)
    elif g == "zoom":
        rr = r * 0.36
        ccx, ccy = cx - r * 0.10, cy - r * 0.10
        d.ellipse([ccx - rr, ccy - rr, ccx + rr, ccy + rr], outline=c, width=3)
        d.line([(ccx + rr * 0.72, ccy + rr * 0.72), (cx + r * 0.56, cy + r * 0.56)], fill=c, width=4)
        k = rr * 0.55
        d.line([(ccx - k, ccy), (ccx + k, ccy)], fill=c, width=2)
        d.line([(ccx, ccy - k), (ccx, ccy + k)], fill=c, width=2)
    elif g == "shutter":
        d.ellipse([cx - r * 0.34, cy - r * 0.34, cx + r * 0.34, cy + r * 0.34], fill="#b3241c",
                  outline="#e2b8b3", width=2)


@lru_cache(maxsize=4)
def render_chrome() -> Image.Image:
    """1120x780 的 5D2 机背底图（缓存，不随帧变）。"""
    W, H = DESIGN_W, DESIGN_H
    im = Image.new("RGB", (W, H), "#17191c")
    # 上亮下暗一点 + 镁合金蒙皮细噪点
    grad = Image.linear_gradient("L").resize((W, H)).point(lambda v: 255 - int(v * 0.20))
    im = ImageChops.multiply(im, Image.merge("RGB", [grad] * 3))
    im = Image.blend(im, Image.effect_noise((W, H), 10).convert("RGB"), 0.035)
    d = ImageDraw.Draw(im)

    d.rounded_rectangle([4, 4, W - 5, H - 5], radius=26, outline="#2e3236", width=3)

    # 液晶黑边
    bx, by, bw, bh = BEZEL
    d.rounded_rectangle([bx, by, bx + bw, by + bh], radius=16, fill="#040506", outline="#343a40", width=2)
    sx, sy, sw, sh = LCD
    d.rectangle([sx - 1, sy - 1, sx + sw, sy + sh], fill="#000000")

    # 左上：MENU / INFO.
    _btn(d, *ROUND["menu"], label="MENU", fsize=15)
    _btn(d, *ROUND["info"], label="INFO.", fsize=15)

    # 右上：回放 / 删除 / 放大
    _btn(d, *ROUND["play"], glyph="play")
    _btn(d, *ROUND["del"], glyph="trash")
    _btn(d, *ROUND["zoom"], glyph="zoom")
    for key, cap in (("play", "回放"), ("del", "删除"), ("zoom", "放大")):
        cx, cy, r = ROUND[key]
        d.text((cx, cy + r + 18), cap, font=font("cjk", 14), fill="#7c838b", anchor="mm")

    # 右上角：快门按钮 + 主转盘
    _btn(d, *ROUND["shutter"], glyph="shutter")
    cx, cy, r = ROUND["shutter"]
    d.text((cx - r - 14, cy), "快门", font=font("cjk", 14), fill="#7c838b", anchor="rm")
    mx, my, mw, mh = MAIN_DIAL
    d.rounded_rectangle([mx, my + 3, mx + mw, my + mh + 3], radius=mh // 2, fill="#090a0b")
    d.rounded_rectangle([mx, my, mx + mw, my + mh], radius=mh // 2, fill="#272b2f", outline="#0c0d0e", width=2)
    for i in range(mx + 9, mx + mw - 7, 7):
        d.line([(i, my + 4), (i, my + mh - 4)], fill="#3b4146", width=2)
    d.text((mx + mw / 2, my + mh + 16), "主转盘", font=font("cjk", 13), fill="#6b7178", anchor="mm")

    # 右侧中部：快捷转盘 + SET
    cx, cy, ro, ri = QCD
    d.ellipse([cx - ro, cy - ro + 3, cx + ro, cy + ro + 3], fill="#090a0b")
    d.ellipse([cx - ro, cy - ro, cx + ro, cy + ro], fill="#24272a", outline="#0b0c0d", width=2)
    for i in range(60):
        a = math.radians(i * 6)
        x1, y1 = cx + (ri + 8) * math.cos(a), cy + (ri + 8) * math.sin(a)
        x2, y2 = cx + (ro - 6) * math.cos(a), cy + (ro - 6) * math.sin(a)
        d.line([(x1, y1), (x2, y2)], fill="#33383d", width=2)
    d.arc([cx - ro + 3, cy - ro + 3, cx + ro - 3, cy + ro - 3], start=205, end=335, fill="#565e66", width=3)
    d.ellipse([cx - ri, cy - ri, cx + ri, cy + ri], fill="#1b1d20", outline="#0e0f10", width=2)
    d.line([(cx, cy - ro + 6), (cx, cy - ri - 6)], fill="#8b929a", width=3)
    _btn(d, *ROUND["set"], label="SET", fsize=20)
    d.text((cx, cy + ro + 20), "转盘", font=font("cjk", 14), fill="#7c838b", anchor="mm")

    # 机身印字
    d.text((60, 690), "EOS 5D Mark II", font=font("din", 28), fill="#c6cbd1", anchor="lm")
    d.text((60, 728), "风鸟摄影智能体 · 机背仿真", font=font("cjk", 15), fill="#6b7178", anchor="lm")
    hint = ("空格 快门 · INFO 显示 · 转盘 −/+ · SET 确认\n"
            "F9 仅液晶 · F11 全屏 · +/− 放大")
    d.multiline_text((W - 26, H - 46), hint, font=font("cjk", 13), fill="#5c6268", anchor="rd", align="right",
                     spacing=6)
    return im


def hit_test(dx: float, dy: float):
    """设计坐标命中的控件：menu/info/play/del/zoom/shutter/set/ring+/ring-/dial+/dial-，否则 None。"""
    for name, (cx, cy, r) in ROUND.items():
        if (dx - cx) ** 2 + (dy - cy) ** 2 <= (r + 5) ** 2:
            return name
    cx, cy, ro, ri = QCD
    d2 = (dx - cx) ** 2 + (dy - cy) ** 2
    if ri * ri <= d2 <= ro * ro:
        return "ring+" if dx >= cx else "ring-"
    x, y, w, h = MAIN_DIAL
    if x <= dx <= x + w and y <= dy <= y + h:
        return "dial+" if dx >= x + w / 2 else "dial-"
    return None


# ---------------------------------------------------------------- LCD 质感
@lru_cache(maxsize=8)
def _vignette(size):
    w, h = size
    import numpy as np
    yy, xx = np.mgrid[0:h, 0:w].astype("float32")
    nx = (xx - (w - 1) / 2.0) / max(1.0, (w - 1) / 2.0)
    ny = (yy - (h - 1) / 2.0) / max(1.0, (h - 1) / 2.0)
    r2 = np.clip(nx * nx + ny * ny, 0, 2) ** 1.2
    f = np.clip(1.0 - 0.055 * r2, 0, 1) * 255.0
    a = f.astype("uint8")
    return Image.fromarray(a).convert("RGB")


def lcd_grade(im: Image.Image) -> Image.Image:
    """轻微 5D2 LCD 质感：略暖 + 对比略降 + 黑位微抬 + 轻微暗角（只是"像那块屏"，不夸张）。"""
    r, g, b = im.split()
    r = r.point(lambda v: min(255, int(v * 1.02 + 3)))
    g = g.point(lambda v: min(255, int(v * 0.985 + 2)))
    b = b.point(lambda v: int(v * 0.95 + 1))
    im = Image.merge("RGB", (r, g, b))
    im = ImageEnhance.Contrast(im).enhance(0.97)
    im = ImageEnhance.Color(im).enhance(0.95)
    return ImageChops.multiply(im, _vignette(im.size))


# ---------------------------------------------------------------- 实时取景屏
def _overlay(w, h):
    ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    return ov, ImageDraw.Draw(ov)


def _draw_battery(d, x, y, s, pct):
    c = (235, 235, 235, 255)
    bw, bh = 30 * s, 15 * s
    d.rectangle([x, y, x + bw, y + bh], outline=c, width=max(1, int(2 * s)))
    d.rectangle([x + bw + 1, y + bh * 0.3, x + bw + 5 * s, y + bh * 0.7], fill=c)
    seg = int(round(max(0, min(100, pct)) / 25.0))
    sw = (bw - 6 * s) / 4.0
    for i in range(seg):
        x0 = x + 3 * s + i * sw
        d.rectangle([x0, y + 3 * s, x0 + sw - 2 * s, y + bh - 3 * s], fill=c)


def _draw_top_bar(d, w, h, s, snap):
    st = snap.get("status") or {}
    d.rectangle([0, 0, w, 40 * s], fill=(0, 0, 0, 140))
    x = 10 * s
    # 画质徽标
    q = str(st.get("imageformat") or st.get("imagequality") or "–").replace(" ", "")
    qf = font("din", int(17 * s))
    tw = d.textlength(q, font=qf)
    d.rounded_rectangle([x, 8 * s, x + tw + 16 * s, 32 * s], radius=4 * s, outline=(235, 235, 235, 255),
                        width=max(1, int(2 * s)))
    d.text((x + 8 * s, 20 * s), q, font=qf, fill=(240, 240, 240, 255), anchor="lm")
    x += tw + 28 * s
    _draw_battery(d, x, 12.5 * s, s, _battery_pct(st.get("batterylevel")))
    x += 44 * s
    shots = str(st.get("availableshots") or "–")
    d.text((x, 20 * s), shots, font=font("din", int(17 * s)), fill=(235, 235, 235, 255), anchor="lm")
    z = int(snap.get("zoom") or 0)
    if z in (5, 10):
        d.text((w - 12 * s, 20 * s), f"{z}x", font=font("din", int(20 * s)), fill=(245, 245, 245, 255), anchor="rm")


def _draw_grid(d, w, h, s):
    col = (240, 240, 240, 70)
    lw = max(1, int(1 * s))
    for i in (1, 2):
        x = w * i / 3.0
        y = h * i / 3.0
        d.line([(x, 0), (x, h)], fill=col, width=lw)
        d.line([(0, y), (w, y)], fill=col, width=lw)


def _draw_af_frame(d, w, h, s, snap):
    if int(snap.get("zoom") or 0) != 0:
        return
    cx, cy = w / 2.0, h / 2.0
    bw, bh = 56 * s, 36 * s          # 半宽 / 半高
    L = 15 * s
    col = (245, 245, 245, 235)
    lw = max(2, int(2.5 * s))
    for sx in (-1, 1):
        for sy in (-1, 1):
            x0, y0 = cx + sx * bw, cy + sy * bh
            d.line([(x0, y0), (x0 - sx * L, y0)], fill=col, width=lw)
            d.line([(x0, y0), (x0, y0 - sy * L)], fill=col, width=lw)


def _draw_exposure_bar(d, x0, x1, y, s, ev):
    col = (225, 225, 225, 220)
    lw = max(1, int(1.5 * s))
    d.line([(x0, y), (x1, y)], fill=col, width=lw)
    span = x1 - x0
    for k in range(-3, 4):
        x = x0 + span * (k + 3) / 6.0
        tall = 6 * s if k == 0 else 4 * s
        d.line([(x, y - tall), (x, y + tall)], fill=col, width=lw)
    if ev is not None:
        v = max(-3.0, min(3.0, ev))
        mx = x0 + span * (v + 3) / 6.0
        d.polygon([(mx, y - 12 * s), (mx - 5 * s, y - 20 * s), (mx + 5 * s, y - 20 * s)], fill=(245, 245, 245, 255))


def _draw_bottom_bar(d, w, h, s, snap, extra=None):
    st = snap.get("status") or {}
    band_h = 66 * s
    d.rectangle([0, h - band_h, w, h], fill=(0, 0, 0, 150))
    ym = h - 44 * s
    x = 12 * s
    # 拍摄模式小标
    ms = _mode_short(st.get("autoexposuremode"))
    mf = font("din", int(17 * s))
    mw = d.textlength(ms, font=mf)
    d.rounded_rectangle([x, ym - 14 * s, x + mw + 14 * s, ym + 14 * s], radius=3 * s, outline=(220, 220, 220, 230),
                        width=max(1, int(1.5 * s)))
    d.text((x + 7 * s, ym), ms, font=mf, fill=(240, 240, 240, 255), anchor="lm")
    x += mw + 26 * s
    fv = font("din", int(26 * s))
    for txt in (fmt_shutter(st.get("shutterspeed", "")), _fmt_ap(st.get("aperture", "")),
                "ISO " + str(st.get("iso", "–") or "–")):
        d.text((x, ym), txt, font=fv, fill=(245, 245, 245, 255), anchor="lm")
        x += d.textlength(txt, font=fv) + 22 * s
    _draw_exposure_bar(d, w - 224 * s, w - 16 * s, h - 18 * s, s, _to_float(st.get("exposurecompensation")))
    if extra and extra.get("sharp") is not None:
        d.text((w - 16 * s, ym - 30 * s + 2 * s),
               f"清晰度 {extra['sharp']:.0f} · {extra.get('fps', 0):.0f}fps",
               font=font("cjk", int(13 * s)), fill=(245, 226, 107, 255), anchor="rm")


def _draw_no_camera(d, w, h, s, snap):
    st = snap.get("status") or {}
    model = str(st.get("cameramodel") or "")
    lines = [("相机未连接", 30 * s, (240, 240, 240, 255)),
             ("开机 · USB 数据线 · 机身菜单 → 通信设置 → PTP · 退出 EOS Utility", 15 * s, (200, 200, 200, 255)),
             ("MENU → 风鸟 → 诊断 看四层排查", 15 * s, (160, 160, 160, 255))]
    if model:
        lines.insert(1, (model, 18 * s, (190, 195, 200, 255)))
    y = h / 2.0
    for txt, size, col in lines:
        d.text((w / 2.0, y), txt, font=font("cjk", int(size)), fill=col, anchor="mm")
        y += size * 1.9


def render_live(w, h, snap, frame=None, extra=None) -> Image.Image:
    """实时取景屏（4:3 液晶）。frame = PIL RGB 取景帧（3:2，可 None = 未连相机）。"""
    base = Image.new("RGB", (w, h), "#000000")
    if frame is not None:
        fr = frame.convert("RGB") if frame.mode != "RGB" else frame
        iw, ih = fr.size
        fh = int(round(w * ih / iw))
        if fh <= h:
            fr = fr.resize((w, max(1, fh)), BILINEAR)
            ox, oy = 0, (h - fh) // 2
        else:
            fw = int(round(h * iw / ih))
            fr = fr.resize((max(1, fw), h), BILINEAR)
            ox, oy = (w - fw) // 2, 0
        if snap.get("lcd_filter", True):
            fr = lcd_grade(fr)
        base.paste(fr, (ox, oy))
    s = h / 504.0
    ov, d = _overlay(w, h)
    lvl = int(snap.get("info_level", 0) or 0)
    if frame is None:
        _draw_no_camera(d, w, h, s, snap)
    if lvl == 0:
        if snap.get("grid"):
            _draw_grid(d, w, h, s)
        _draw_top_bar(d, w, h, s, snap)
        _draw_af_frame(d, w, h, s, snap)
        _draw_bottom_bar(d, w, h, s, snap, extra)
    elif lvl == 1:
        _draw_bottom_bar(d, w, h, s, snap, None)
    return Image.alpha_composite(base.convert("RGBA"), ov).convert("RGB")


# ---------------------------------------------------------------- 菜单
def menu_metrics(w: int, h: int, n_pages: int) -> dict:
    """菜单布局（render_menu 和 menu_hit 共用一套，免得点到的位置和画的对不上）。"""
    s = h / 504.0
    tab_y0, tab_h = 8 * s, 42 * s
    gap = 6 * s
    tab_w = min(150 * s, (w - 24 * s - gap * (max(1, n_pages) - 1)) / max(1, n_pages))
    top = tab_y0 + tab_h + 10 * s
    footer_h = 64 * s
    rowh = (h - footer_h - top) / MENU_VISIBLE
    return {"s": s, "tab_y0": tab_y0, "tab_h": tab_h, "gap": gap, "tab_w": tab_w,
            "top": top, "footer_h": footer_h, "rowh": rowh}


def menu_hit(dx: float, dy: float, n_pages: int, w: int = 672, h: int = 504):
    """菜单屏上的点击命中（坐标相对液晶左上角）：("tab", i) / ("row", k 可见行号) / None。"""
    m = menu_metrics(w, h, n_pages)
    if m["tab_y0"] <= dy <= m["tab_y0"] + m["tab_h"]:
        if dx >= 12 * m["s"]:
            i = int((dx - 12 * m["s"]) // (m["tab_w"] + m["gap"]))
            if 0 <= i < n_pages and dx <= 12 * m["s"] + i * (m["tab_w"] + m["gap"]) + m["tab_w"]:
                return ("tab", i)
        return None
    if m["top"] <= dy < h - m["footer_h"]:
        k = int((dy - m["top"]) // m["rowh"])
        if 0 <= k < MENU_VISIBLE:
            return ("row", k)
    return None


def render_menu(w, h, snap) -> Image.Image:
    pages = snap.get("pages") or []
    m = snap.get("menu") or {}
    img = Image.new("RGB", (w, h), "#0c0d0f")
    d = ImageDraw.Draw(img)
    s = h / 504.0
    if not pages:
        d.text((w / 2, h / 2), "（没有菜单项）", font=font("cjk", int(18 * s)), fill="#888888", anchor="mm")
        return img
    pi = min(max(int(m.get("page", 0)), 0), len(pages) - 1)
    page = pages[pi]
    rows = page.get("rows") or []

    n = len(pages)
    mm = menu_metrics(w, h, n)
    tab_y0, tab_h, gap, tab_w = mm["tab_y0"], mm["tab_h"], mm["gap"], mm["tab_w"]
    for i, pg in enumerate(pages):
        x0 = 12 * s + i * (tab_w + gap)
        sel = (i == pi)
        d.rounded_rectangle([x0, tab_y0, x0 + tab_w, tab_y0 + tab_h], radius=6 * s,
                            fill="#e7e7e7" if sel else "#24262a", outline="#4a4d52", width=1)
        d.text((x0 + tab_w / 2, tab_y0 + tab_h / 2), str(pg.get("title", "")),
               font=font("cjk_b", int(19 * s)), fill="#101112" if sel else "#c4c8cd", anchor="mm")
    d.text((w - 14 * s, tab_y0 + tab_h / 2), f"{pi + 1}/{len(pages)}", font=font("din", int(17 * s)),
           fill="#8a9096", anchor="rm")

    top, footer_h, rowh = mm["top"], mm["footer_h"], mm["rowh"]
    sel_i = int(m.get("sel", 0) or 0)
    sel_i = max(0, min(sel_i, max(0, len(rows) - 1)))
    scroll = int(m.get("scroll", 0) or 0)
    scroll = max(0, min(scroll, max(0, len(rows) - MENU_VISIBLE)))
    if sel_i < scroll:
        scroll = sel_i
    if sel_i > scroll + MENU_VISIBLE - 1:
        scroll = sel_i - MENU_VISIBLE + 1
    edit = bool(m.get("edit"))
    f_row = font("cjk_b", int(20 * s))
    f_val = font("cjk", int(19 * s))
    for k in range(MENU_VISIBLE):
        idx = scroll + k
        if idx >= len(rows):
            break
        r = rows[idx]
        y0 = top + k * rowh
        ym = y0 + rowh / 2
        if idx == sel_i:
            d.rectangle([10 * s, y0 + 2 * s, w - 10 * s, y0 + rowh - 2 * s], fill="#3b3f45")
            d.polygon([(17 * s, ym - 7 * s), (17 * s, ym + 7 * s), (27 * s, ym)], fill="#f0f0f0")
        d.text((36 * s, ym), str(r.get("label", "")), font=f_row,
               fill="#f4f4f4" if idx == sel_i else "#cfd3d8", anchor="lm")
        val = str(r.get("value", "") or "")
        if val:
            if idx == sel_i and edit:
                tw = d.textlength(val, font=f_val)
                bx0 = w - 20 * s - tw - 12 * s
                d.rounded_rectangle([bx0, ym - 15 * s, w - 14 * s, ym + 15 * s], radius=4 * s, fill="#e8e8e8")
                d.text((w - 20 * s, ym), val, font=f_val, fill="#101112", anchor="rm")
            else:
                d.text((w - 20 * s, ym), val, font=f_val, fill="#aeb4bb", anchor="rm")
        d.line([(10 * s, y0 + rowh), (w - 10 * s, y0 + rowh)], fill="#1e2124", width=1)

    if len(rows) > MENU_VISIBLE:
        bx1 = w - 5 * s
        t0, t1 = top, h - footer_h
        d.rectangle([bx1 - 2 * s, t0, bx1, t1], fill="#1b1e21")
        kh = (t1 - t0) * MENU_VISIBLE / float(len(rows))
        ky = t0 + (t1 - t0) * scroll / float(len(rows))
        d.rectangle([bx1 - 2 * s, ky, bx1, ky + kh], fill="#5a6068")

    cur = rows[sel_i] if 0 <= sel_i < len(rows) else {}
    if cur.get("help"):
        d.text((16 * s, h - 46 * s), str(cur["help"]), font=font("cjk", int(15 * s)), fill="#9aa0a7", anchor="lm")
    d.text((16 * s, h - 22 * s), "转盘 移动/改值 · SET 确认/进入 · 直接点某一行也能选/改 · MENU 返回",
           font=font("cjk", int(14 * s)), fill="#666c73", anchor="lm")
    return img


# ---------------------------------------------------------------- 回放
def render_play(w, h, snap, play_im=None) -> Image.Image:
    p = snap.get("play") or {}
    s = h / 504.0
    img = Image.new("RGB", (w, h), "#000000")
    d = ImageDraw.Draw(img)
    z = int(snap.get("zoom") or 0)
    if play_im is not None:
        im = play_im.convert("RGB")
        iw, ih = im.size
        k = min(w / float(iw), h / float(ih))
        im = im.resize((max(1, int(iw * k)), max(1, int(ih * k))), BILINEAR)
        if z in (5, 10):
            iw2, ih2 = im.size
            cw, ch = max(1, iw2 // z), max(1, ih2 // z)
            x0, y0 = (iw2 - cw) // 2, (ih2 - ch) // 2
            im = im.crop((x0, y0, x0 + cw, y0 + ch)).resize((iw2, ih2), BILINEAR)
        img.paste(im, ((w - im.size[0]) // 2, (h - im.size[1]) // 2))
        d = ImageDraw.Draw(img)
    else:
        d.text((w / 2, h / 2), "没有可回放的照片", font=font("cjk", int(20 * s)), fill="#8c8c8c", anchor="mm")

    ov, od = _overlay(w, h)
    cnt = int(p.get("count") or 0)
    if cnt:
        od.text((12 * s, 26 * s), f"{int(p.get('index', 0)) + 1}/{cnt}", font=font("din", int(20 * s)),
                fill=(235, 235, 235, 255), anchor="lm")
    if z in (5, 10):
        od.text((w - 14 * s, 26 * s), f"{z}x", font=font("din", int(22 * s)), fill=(235, 235, 235, 255), anchor="rm")
    if int(p.get("info", 0) or 0) == 0:
        bh = 66 * s
        od.rectangle([0, h - bh, w, h], fill=(0, 0, 0, 165))
        od.text((14 * s, h - 44 * s), str(p.get("name", "")), font=font("cjk", int(17 * s)),
                fill=(240, 240, 240, 255), anchor="lm")
        ex = p.get("exif") or {}
        line2 = " · ".join(x for x in (ex.get("model", ""), ex.get("shutter", ""), ex.get("aperture", ""),
                                       ex.get("iso", ""), ex.get("date", "")) if x)
        if line2:
            od.text((14 * s, h - 18 * s), line2, font=font("cjk", int(15 * s)), fill=(200, 205, 210, 255), anchor="lm")
    return Image.alpha_composite(img.convert("RGBA"), ov).convert("RGB")


def render_screen(w, h, snap, frame=None, play_im=None, extra=None) -> Image.Image:
    """按 snap['mode'] 分发：live / menu / play。"""
    mode = snap.get("mode", "live")
    if mode == "menu":
        return render_menu(w, h, snap)
    if mode == "play":
        return render_play(w, h, snap, play_im)
    return render_live(w, h, snap, frame, extra)
