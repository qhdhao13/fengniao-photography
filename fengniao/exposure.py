"""闭环自动测光：试拍 -> 读直方图 -> 调快门(不够就调 ISO) -> 再拍。"""
from __future__ import annotations

import math
import os
import tempfile
from datetime import datetime
from typing import Optional

from .gphoto import Camera, GPhotoError
from . import util

TARGET_DEFAULT = 0.45
CLIP_HI_MAX = 0.05


def analyze(path: str) -> dict:
    """分析一张 JPEG/CR2(不可读会抛异常) 的亮度：mean/median/clip_hi/clip_lo。"""
    from PIL import Image

    with Image.open(path) as im:
        g = im.convert("L").resize((512, 512))  # 缩略图统计，够用且快
        h = g.histogram()
    total = sum(h) or 1
    mean = sum(i * c for i, c in enumerate(h)) / total / 255.0
    acc, med_idx = 0, 128
    for i, c in enumerate(h):
        acc += c
        if acc >= total / 2:
            med_idx = i
            break
    return {
        "mean": mean,
        "median": med_idx / 255.0,
        "clip_hi": sum(h[250:]) / total,
        "clip_lo": sum(h[:8]) / total,
    }


def _shutter_choices(cam: Camera):
    key = cam.find_key("shutterspeed")
    if not key:
        return None, None
    cv = cam.get_config(key)
    items = []
    for idx, label in cv.choices.items():
        sec = util.parse_seconds(label)
        if sec and sec > 0:
            items.append((sec, label))
    items.sort()
    return key, items


def _pick_shutter_for(items, seconds_wanted):
    best = min(items, key=lambda it: abs(math.log2(it[0]) - math.log2(seconds_wanted)))
    return best


def _iso_choices(cam: Camera):
    key = cam.find_key("iso")
    if not key:
        return None, []
    try:
        cv = cam.get_config(key)
    except GPhotoError:
        return None, []
    items = []
    for idx, label in cv.choices.items():
        v = util.parse_number(label)
        if v:
            items.append((v, label))
    items.sort()
    return key, items


def _ensure_manual_mode(cam: Camera, log=print) -> bool:
    """闭环测光要改快门，必须在 M 档；Av/Tv/P 下 5D2 的 shutterspeed 只报 auto 一个选项。"""
    key = cam.find_key("autoexposuremode")
    if not key:
        return False
    try:
        cv = cam.get_config(key)
    except GPhotoError:
        return False
    if cv.current.strip().lower().startswith("manual"):
        return True
    if cam.set_config(key, "Manual"):
        log(f"已切到 Manual 档（原 {cv.current}）")
        return True
    return False


def auto_expose(cam: Camera, target: float = TARGET_DEFAULT, iters: int = 5,
                log=print, keep_dir: Optional[str] = None, name: Optional[str] = None) -> dict:
    """返回 {'file': 最终成片路径, 'iters': 轮数, 'stats': {...}, 'converged': bool}"""
    manual_ok = _ensure_manual_mode(cam, log=log)
    key, items = _shutter_choices(cam)
    if not key or not items:
        hint = ("把机身转盘拧到 M（手动）档再跑 auto：Av/Tv/P 下佳能只给 shutterspeed=auto 一个选项，"
                "PTP 也替不了转盘" if not manual_ok else "读不到快门参数（相机在线吗？）")
        raise GPhotoError(hint)
    iso_key, iso_items = _iso_choices(cam)
    tmp = tempfile.mkdtemp(prefix="fengniao_auto_")
    final = None
    stats = {}
    converged = False
    k = 0
    log(f"闭环测光开始：目标中位亮度 {target:.2f}，最多 {iters} 轮")
    by_label = {}
    for k in range(1, iters + 1):
        probe = os.path.join(tmp, f"probe_{k}.jpg")
        try:
            created = cam.capture(probe)
        except GPhotoError as e:
            log(f"  第{k}轮试拍失败: {e}")
            break
        img = next((p for p in created if p.lower().endswith((".jpg", ".jpeg"))), created[0] if created else probe)
        if not os.path.exists(img):
            log("  试拍没有返回文件")
            break
        stats = analyze(img)
        resid = math.log2(target / max(stats["median"], 0.004))
        log(f"  第{k}轮: 中位 {stats['median']:.3f} 溢出 {stats['clip_hi']*100:.1f}% "
            f"死黑 {stats['clip_lo']*100:.1f}%  差 {resid:+.2f} 档")
        final = img
        raw_resid = resid
        if abs(resid) <= 0.33 and stats["clip_hi"] <= CLIP_HI_MAX:
            converged = True
            log("  亮度已到位")
            break
        # 溢出时测到的亮度被削平了，不能只按测到的差走：按溢出程度给大致步长
        if stats["clip_hi"] > 0.8:
            resid = min(resid, -3.0)
        elif stats["clip_hi"] > 0.25:
            resid = min(resid, -1.5)
        if stats["median"] < 0.02 and stats["clip_lo"] > 0.5:
            resid = max(resid, 3.0)  # 全黑：至少提三档
        cv = cam.get_config(key)
        cur_sec = util.parse_seconds(cv.current)
        if cur_sec is None:
            log("  当前快门值解析不了（BULB?），停")
            break
        wanted = cur_sec * (2 ** resid)
        sec, label = _pick_shutter_for(items, wanted)
        if abs(math.log2(sec / cur_sec)) < 0.05:
            # 没有更近的档位就沿目标方向挪一档（5D2 相邻档之间常是 1/3 档）
            faster = wanted < cur_sec
            cand = [it for it in items
                    if (math.log2(it[0] / cur_sec) < -0.05 if faster else math.log2(it[0] / cur_sec) > 0.05)]
            if cand:
                sec, label = min(cand, key=lambda it: abs(math.log2(it[0] / cur_sec)))
        if abs(math.log2(sec / cur_sec)) < 0.05:
            # 快门到顶或到底，改 ISO
            if iso_key and iso_items and iso_items[0][0] <= 100:
                cur_iso = util.parse_number(cam.get_config(iso_key).current)
                if cur_iso:
                    iso_wanted = cur_iso * (2 ** resid)
                    iso_val, iso_label = min(iso_items, key=lambda it: abs(math.log2(it[0] / max(iso_wanted, 1))))
                    if abs(math.log2(iso_val / cur_iso)) >= 0.05 and cam.set_config(iso_key, iso_label):
                        log(f"  快门到限 -> ISO {iso_label}")
                        continue
            log("  快门已到极限，ISO 也调不动，停")
            break
        cur_label = cv.current
        by_label[cur_label] = {"file": final, "stats": stats, "resid": raw_resid}
        if label in by_label:
            # 要在两档之间来回（高光溢出压不下去），挑更接近目标的那张收工
            a, b = by_label[label], by_label[cur_label]
            pick = a if abs(a["resid"]) < abs(b["resid"]) else b
            final, stats = pick["file"], pick["stats"]
            converged = abs(pick["resid"]) <= 0.33
            log("  两档来回，取更接近目标的一张，停")
            break
        if cam.set_config(key, label):
            log(f"  -> 快门 {label}")
        else:
            log(f"  设快门 {label} 失败，停")
            break
    if final:
        outdir = keep_dir or os.path.expanduser("~/Pictures/风鸟摄影/auto")
        os.makedirs(outdir, exist_ok=True)
        dest = os.path.join(outdir, name or f"auto_{datetime.now():%Y%m%d_%H%M%S}.jpg")
        import shutil
        shutil.copy(final, dest)
        final = dest
        log(f"成片: {dest}")
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)
    return {"file": final, "iters": k if final else 0, "stats": stats, "converged": converged}
