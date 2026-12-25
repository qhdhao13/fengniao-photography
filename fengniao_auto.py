#!/usr/bin/env python3
"""Canon 5D2 自动曝光闭环：试拍 -> 读直方图 -> 调快门/ISO -> 再拍，直到亮度进目标区间。
用法:
  fengniao_auto.py analyze <图片>              只分析一张图的亮度/过曝比例
  fengniao_auto.py auto [--target 0.45] [--iters 5] [--out 目录]
     最终成片存到 out 目录（默认 ~/Pictures/风鸟摄影/auto/），临时文件自动删。
依赖: gphoto2（/opt/homebrew/bin）、Pillow（~/.hermes/hermes-agent/venv/bin/python）
"""
import argparse, os, re, subprocess, sys, tempfile, math, shutil
from datetime import datetime

GP = "/opt/homebrew/bin/gphoto2"

def gphoto(*args):
    p = subprocess.run([GP, *args], capture_output=True, text=True, timeout=120)
    return p.returncode, (p.stdout or "") + (p.stderr or "")

def get_cfg(name):
    rc, out = gphoto("--get-config", name)
    cur, choices, label = None, {}, ""
    for line in out.splitlines():
        m = re.match(r"Label:\s*(.*)", line)
        if m: label = m.group(1).strip()
        m = re.match(r"Current:\s*(.*)", line)
        if m: cur = m.group(1).strip()
        m = re.match(r"Choice:\s*(\d+)\s+(.*)", line)
        if m: choices[int(m.group(1))] = m.group(2).strip()
    return cur, choices, label

def set_cfg(name, value):
    rc, out = gphoto("--set-config", f"{name}={value}")
    if rc != 0:
        print(f"  设定 {name}={value} 失败: {out.strip()[:200]}", file=sys.stderr)
        return False
    return True

def parse_exposure(label):
    """把 '1/125' '0.5' '2.5s' 解析成秒"""
    s = label.lower().replace("sec", "").replace("s", "").strip()
    if "bulb" in s or s in ("", "auto"):
        return None
    if "/" in s:
        a, b = s.split("/")
        return float(a) / float(b)
    try:
        return float(s)
    except ValueError:
        return None

def analyze(path):
    from PIL import Image, ImageStat
    im = Image.open(path).convert("L")
    hist = im.histogram()
    total = sum(hist)
    mean = sum(i * c for i, c in enumerate(hist)) / total / 255.0
    # 中位亮度：累计 50% 像素
    acc, med = 0, 128
    for i, c in enumerate(hist):
        acc += c
        if acc >= total / 2:
            med = i; break
    med = med / 255.0
    hi = sum(hist[250:]) / total          # 高光溢出（接近死白）
    lo = sum(hist[:8]) / total            # 暗部死黑
    return {"mean": mean, "median": med, "clip_hi": hi, "clip_lo": lo}

def current_shutter_index(choices, cur_label):
    for i, lab in choices.items():
        if lab == cur_label:
            return i
    return None

def auto_loop(target, iters, outdir, use_iso=False):
    cur, choices, label = get_cfg("/main/capturesettings/shutterspeed")
    if cur is None:
        rc, out = gphoto("--list-config")
        print("读不到快门参数，先看相机是否在线:\n", out[:500])
        return 1
    idx = current_shutter_index(choices, cur)
    print(f"初始快门: {cur}  (index {idx})  目标亮度: {target:.2f}")
    os.makedirs(outdir, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="canon_auto_")
    final = None
    for k in range(1, iters + 1):
        f = os.path.join(tmp, f"probe_{k}.jpg")
        rc, out = gphoto("--capture-image-and-download", "--filename", f, "--force-overwrite")
        if rc != 0 or not os.path.exists(f):
            print("试拍失败:", out.strip()[:300]); return 1
        st = analyze(f)
        resid = math.log2(target / max(st["median"], 0.004)) if st["median"] > 0.01 else 3.0
        print(f"第{k}轮 {label}: 中位亮度 {st['median']:.3f} 溢出 {st['clip_hi']*100:.1f}% 死黑 {st['clip_lo']*100:.1f}%  差 {resid:+.2f} 档")
        final = f
        if abs(resid) <= 0.33 and st["clip_hi"] < 0.05:
            print("亮度已到位。")
            break
        if st["clip_hi"] > 0.25:
            resid = min(resid, -1.0)   # 大量溢出时至少压一档
        # 折算成快门档位（Canon 1/3 档步进 -> 每步 = 1/3 档）
        steps = int(round(resid * 3))
        if steps == 0:
            steps = 1 if resid > 0 else -1
        new_idx = (idx or 0) + steps
        new_idx = max(0, min(len(choices) - 1, new_idx))
        if new_idx == idx:
            print("已到快门极限，改 ISO 也无解，停下。" if use_iso else "已到快门极限，停下。")
            break
        idx = new_idx
        label = choices[idx]
        print(f"  -> 设快门 {label}")
        set_cfg("/main/capturesettings/shutterspeed", label)
    if final:
        dest = os.path.join(outdir, f"auto_{datetime.now():%Y%m%d_%H%M%S}.jpg")
        shutil.copy(final, dest)
        print("成片:", dest)
    shutil.rmtree(tmp, ignore_errors=True)
    return 0

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["analyze", "auto"])
    ap.add_argument("img", nargs="?")
    ap.add_argument("--target", type=float, default=0.45)
    ap.add_argument("--iters", type=int, default=5)
    ap.add_argument("--out", default=os.path.expanduser("~/Pictures/风鸟摄影/auto"))
    a = ap.parse_args()
    if a.mode == "analyze":
        if not a.img: ap.error("需要图片路径")
        print(analyze(a.img))
    else:
        sys.exit(auto_loop(a.target, a.iters, a.out))
