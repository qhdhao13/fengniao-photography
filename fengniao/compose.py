"""构图评分：纯 numpy 的启发式（不依赖 cv2，也不喊视觉大模型），给建议、不自动转相机。

对一帧实时取景或成片给出：
- 主体（显著区质心）落在哪、离三分线交点多远
- 主体占比（显著像素比例）
- 地平线倾斜（梯度方向直方图估主方向）
- 曝光（复用 exposure.analyze）
→ 0-100 分 + 中文建议。5D2 在三脚架上，转相机/挪三脚架还是要你来。
"""
from __future__ import annotations

import math

import numpy as np
from PIL import Image

from . import exposure

W, H = 320, 240  # 分析缩到 320x240，够用且快


def _box_blur(a, k):
    """积分图实现的 k×k 盒式平滑（纯 numpy）。"""
    p = k // 2
    ap = np.pad(a, ((p, p), (p, p)), mode="edge")
    c = np.cumsum(np.cumsum(ap, 0), 1)
    I = np.pad(c, ((1, 0), (1, 0)), mode="constant")
    h, w = a.shape
    return (I[k:k + h, k:k + w] - I[:h, k:k + w] - I[k:k + h, :w] + I[:h, :w]) / (k * k)


def _tilt_deg(a):
    """估地平线倾斜（度）：找近水平的长边（梯度近竖直），取方向直方图峰值。

    返回 (tilt_deg, confidence)。正的 tilt 建议你「顺时针转一点相机」。
    """
    gy, gx = np.gradient(a)
    mag = np.hypot(gx, gy)
    ang = np.degrees(np.arctan2(gy, gx))
    m = (mag > np.percentile(mag, 90))
    if not m.any():
        return 0.0, 0.0
    amod = ((ang[m] + 90.0) % 180.0) - 90.0           # -90..90
    dev = np.where(amod >= 0, amod - 90.0, amod + 90.0)  # 靠近 ±90°（竖直梯度=水平边缘）的偏差 -30..30
    keep = np.abs(dev) <= 30
    if not keep.any():
        return 0.0, 0.0
    w = mag[m][keep]
    hist, edges = np.histogram(dev[keep], bins=60, range=(-30.0, 30.0), weights=w)
    i = int(np.argmax(hist))
    tilt = float((edges[i] + edges[i + 1]) / 2)
    # 图像 y 向下：梯度角偏差为正对应「画面右侧偏低」→ 要顺时针转一点才回正
    return tilt, float(hist[i] / (w.sum() + 1e-9))


def score(path: str) -> dict:
    with Image.open(path) as im:
        a = np.asarray(im.convert("L").resize((W, H)), dtype=float)

    gy, gx = np.gradient(a)
    mag = np.hypot(gx, gy)
    sal = _box_blur(mag ** 2, 21)              # 显著图 ≈ 平滑后的梯度能量
    tot = float(sal.sum()) + 1e-9
    ys, xs = np.mgrid[0:H, 0:W]
    cy = float((sal * ys).sum() / tot) / (H - 1)
    cx = float((sal * xs).sum() / tot) / (W - 1)
    frac = float((sal > sal.max() * 0.35).mean()) if sal.max() > 0 else 0.0

    thirds = [(1 / 3, 1 / 3), (2 / 3, 1 / 3), (1 / 3, 2 / 3), (2 / 3, 2 / 3)]
    d_third = min(math.hypot(cx - tx, cy - ty) for tx, ty in thirds)
    align = max(0.0, 1.0 - d_third / 0.25)

    tilt, conf = _tilt_deg(a)
    expo = exposure.analyze(path)

    s_align = 35.0 * align
    if 0.10 <= frac <= 0.35:
        s_frac = 25.0
    elif frac < 0.10:
        s_frac = 25.0 * max(0.0, frac / 0.10)          # 主体太小
    else:
        s_frac = 25.0 * max(0.0, 1.0 - (frac - 0.35) / 0.30)  # 主体太大/糊满
    if conf < 0.15:
        s_tilt = 12.0                                  # 没找到地平线，给中间分
    else:
        s_tilt = 20.0 * (1.0 if abs(tilt) <= 1.0 else max(0.0, 1.0 - (abs(tilt) - 1.0) / 5.0))
    med, chi = expo["median"], expo["clip_hi"]
    if 0.30 <= med <= 0.58 and chi <= 0.05:
        s_expo = 20.0
    elif chi > 0.05:
        s_expo = 20.0 * max(0.0, 1.0 - chi / 0.30)
    else:
        s_expo = 20.0 * max(0.0, 1.0 - abs(med - 0.44) / 0.30)
    total = int(round(max(0.0, min(100.0, s_align + s_frac + s_tilt + s_expo))))

    suggest = []
    if align < 0.6:
        tx, ty = min(thirds, key=lambda t: math.hypot(cx - t[0], cy - t[1]))
        dx = "左" if cx < tx else "右"
        dy = "上" if cy < ty else "下"
        suggest.append(f"主体偏{dx}偏{dy}：把相机往{dx}{dy}方向带一点"
                       f"（画面里主体会反方向移向最近的三分线交点），或后期裁到三分线交点")
    if frac < 0.10:
        suggest.append("主体太小：走近几步或拉长焦")
    elif frac > 0.35:
        suggest.append("主体占比过大：退后一点或收一点焦距留呼吸空间")
    if conf >= 0.15 and abs(tilt) > 2.0:
        pos = "右低左高" if tilt > 0 else "左低右高"
        suggest.append(f"地平线歪了 {abs(tilt):.1f}°（{pos}）：把相机调平，或后期拉直")
    if chi > 0.05:
        suggest.append(f"高光溢出 {chi * 100:.0f}%：减曝光（更快门/低 ISO）")
    if med < 0.25:
        suggest.append("整体偏暗：提曝光或换亮处拍")
    if not suggest:
        suggest.append("构图与曝光没挑出毛病")
    return {
        "score": total,
        "subject": {"x": round(cx, 3), "y": round(cy, 3), "area": round(frac, 3)},
        "thirds_distance": round(d_third, 3),
        "tilt_deg": round(tilt, 1),
        "tilt_confidence": round(conf, 2),
        "exposure": {k: round(v, 4) for k, v in expo.items()},
        "parts": {"align": round(s_align, 1), "size": round(s_frac, 1),
                  "tilt": round(s_tilt, 1), "exposure": round(s_expo, 1)},
        "suggestions": suggest,
    }


def format_report(r: dict) -> str:
    s = r["subject"]
    lines = [f"构图评分 {r['score']}/100"]
    pos = "三分线交点附近" if r["thirds_distance"] <= 0.06 else f"离最近三分线交点 {r['thirds_distance']:.2f}"
    lines.append(f"主体位置  x={s['x']:.2f} y={s['y']:.2f}  {pos}   占比 {s['area'] * 100:.0f}%")
    if r["tilt_confidence"] >= 0.15:
        t = r["tilt_deg"]
        pos = "右低左高" if t > 0 else "左低右高"
        lines.append(f"地平线    倾斜 {t:+.1f}°（{pos}，置信 {r['tilt_confidence']:.2f}）")
    else:
        lines.append("地平线    没找到明显线条")
    e = r["exposure"]
    lines.append(f"曝光      中位 {e['median']:.3f} 溢出 {e['clip_hi'] * 100:.1f}% 死黑 {e['clip_lo'] * 100:.1f}%")
    lines.append("建议：")
    lines.extend(f"- {x}" for x in r["suggestions"])
    return "\n".join(lines)
