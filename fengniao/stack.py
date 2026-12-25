"""后期堆栈：星轨(max/lighten)、星空降噪(mean)、闪烁归一（渐变光）。"""
from __future__ import annotations

import os
from typing import Optional

from .timelapse import frames_in
from .video import video_frames

try:  # numpy 可选：没有也能跑（慢一点）
    import numpy as np
except ImportError:  # pragma: no cover
    np = None


def _frames(directory):
    frames = video_frames(directory)
    if not frames:
        raise RuntimeError(f"{directory} 里没有 jpg 帧")
    return frames


def _open(path, max_width=None):
    from PIL import Image
    im = Image.open(path).convert("RGB")
    if max_width and im.width > max_width:
        h = int(im.height * max_width / im.width)
        im = im.resize((max_width, h))
    return im


def stack_trails(directory: str, out: Optional[str] = None, max_width: Optional[int] = 3000, log=print) -> dict:
    """星轨：逐像素取最大值（ImageChops.lighter / np.maximum）。"""
    frames = _frames(directory)
    out = out or os.path.join(directory, "startrails.jpg")
    if np is not None:
        acc = None
        for i, f in enumerate(frames, 1):
            arr = np.asarray(_open(f, max_width), dtype=np.uint8)
            acc = arr.copy() if acc is None else np.maximum(acc, arr)
            if i % 25 == 0:
                log(f"  堆栈 {i}/{len(frames)}")
        from PIL import Image
        assert acc is not None
        Image.fromarray(acc).save(out, quality=95)
    else:
        from PIL import Image, ImageChops
        acc = _open(frames[0], max_width)
        for i, f in enumerate(frames[1:], 2):
            im = _open(f, max_width).resize(acc.size)
            acc = ImageChops.lighter(acc, im)
            if i % 25 == 0:
                log(f"  堆栈 {i}/{len(frames)}")
        acc.save(out, quality=95)
    log(f"星轨: {len(frames)} 帧 -> {out}")
    return {"file": out, "frames": len(frames)}


def stack_stars(directory: str, out: Optional[str] = None, max_width: Optional[int] = 3000, log=print) -> dict:
    """星空降噪：逐像素求平均（信噪比随帧数 √N 提升）。"""
    frames = _frames(directory)
    out = out or os.path.join(directory, "starstack.jpg")
    if np is not None:
        acc = None
        for i, f in enumerate(frames, 1):
            arr = np.asarray(_open(f, max_width), dtype=np.float32)
            acc = arr.copy() if acc is None else acc + arr
            if i % 25 == 0:
                log(f"  平均 {i}/{len(frames)}")
        from PIL import Image
        assert acc is not None
        Image.fromarray(np.clip(acc / len(frames), 0, 255).astype("uint8")).save(out, quality=95)
    else:
        from PIL import Image
        acc = _open(frames[0], max_width).convert("RGB")
        for i, f in enumerate(frames[1:], 2):
            im = _open(f, max_width).resize(acc.size)
            acc = Image.blend(acc, im, 1.0 / i)
        acc.save(out, quality=95)
    log(f"星空堆栈: {len(frames)} 帧 -> {out}")
    return {"file": out, "frames": len(frames)}


def deflicker_frames(directory: str, outdir: Optional[str] = None, log=print) -> dict:
    """亮度归一：把每帧中位亮度拉到所有帧的中位，压昼夜渐变的闪烁。
    输出到 <目录>/deflickered/（原图不动），再对该目录出片。"""
    from PIL import Image

    frames = _frames(directory)
    outdir = outdir or os.path.join(directory, "deflickered")
    os.makedirs(outdir, exist_ok=True)
    medians = []
    for f in frames:
        with Image.open(f) as im:
            h = im.convert("L").resize((128, 128)).histogram()
        total = sum(h) or 1
        acc, med = 0, 128
        for i, c in enumerate(h):
            acc += c
            if acc >= total / 2:
                med = i
                break
        medians.append(med)
    target = sorted(medians)[len(medians) // 2]
    for f, m in zip(frames, medians):
        if m == 0 or target == m:
            ratio = 1.0
        else:
            ratio = min(2.0, max(0.5, target / m))
        with Image.open(f) as im:
            lut = [min(255, int(round(i * ratio))) for i in range(256)]
            out_im = im.point(lut * len(im.getbands()))
            out_im.save(os.path.join(outdir, os.path.basename(f)), quality=95)
    log(f"亮度归一: {len(frames)} 帧（基准中位 {target}/255）-> {outdir}")
    return {"outdir": outdir, "frames": len(frames), "target": target}
