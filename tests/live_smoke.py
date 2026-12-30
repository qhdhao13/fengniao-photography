#!/usr/bin/env python3
"""真机冒烟：一次跑完 detect / info / preview / shoot / analyze / zoom(+清晰度)，
可选 BULB。输出每步耗时和结论，退出码 0 全过、1 有失败。

用法：
  python3 tests/live_smoke.py                  # 默认（不拍 BULB）
  python3 tests/live_smoke.py --bulb 2         # 再测 2 秒 BULB
  python3 tests/live_smoke.py --no-shoot       # 只读不拍（想看参数/取景时）
  python3 tests/live_smoke.py --force          # 转盘在 Green/Bulb 也硬拍（正常情况下会自动跳过拍摄）

直接连真实相机（python-gphoto2 优先，没装自动退回 gphoto2 CLI）。
"""
import argparse
import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from fengniao import exposure  # noqa: E402
from fengniao.gphoto import GPhotoError, open_camera  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="", help="产物目录（默认临时目录）")
    ap.add_argument("--bulb", type=float, default=0, help="额外测 BULB 几秒")
    ap.add_argument("--no-shoot", action="store_true")
    ap.add_argument("--force", action="store_true", help="转盘在 Green/Bulb 也拍")
    args = ap.parse_args()

    out = args.out or tempfile.mkdtemp(prefix="fengniao_smoke_")
    os.makedirs(out, exist_ok=True)
    cam = open_camera()
    state = {}
    results = []

    def step(name, fn):
        t0 = time.time()
        try:
            msg = fn() or ""
            results.append((name, True, time.time() - t0, str(msg)))
        except Exception as e:  # 冒烟脚本：什么错都记下来继续跑
            results.append((name, False, time.time() - t0, f"{type(e).__name__}: {e}"))

    def s_detect():
        cams = cam.detect()
        if not cams:
            raise GPhotoError("没检测到相机（USB 数据线 / 开机 / PTP 设置 / 抢占进程？先跑 fengniao doctor）")
        state["model"] = cams[0]["model"]
        return f"{cams[0]['model']} @ {cams[0]['port']}　后端 {type(cam).__name__}"

    def s_info():
        sm = cam.summary()
        k = cam.find_key("autoexposuremode")
        state["mode"] = cam.get_config(k).current if k else ""
        return (f"{sm.get('model', state.get('model', '?'))}  电池 {sm.get('battery_level', '?')}  "
                f"档位 {state['mode']}")

    def s_preview():
        p = cam.preview(os.path.join(out, "preview.jpg"))
        if not p or not os.path.exists(p):
            raise GPhotoError("取景没产出文件")
        state["preview"] = p
        return f"{os.path.basename(p)} {os.path.getsize(p) / 1e3:.0f}KB"

    def s_shoot():
        if args.no_shoot:
            return "跳过（--no-shoot）"
        if state.get("mode") in ("Green", "Bulb") and not args.force:
            return f"跳过（转盘在 {state['mode']} 档，拍前请拧到 M/Av；要硬拍加 --force）"
        files = cam.capture(os.path.join(out, "shot.%C"), timeout=60)
        if not files:
            raise GPhotoError("拍摄没返回文件")
        state["shot"] = files[0]
        return f"{os.path.basename(files[0])} {os.path.getsize(files[0]) / 1e6:.1f}MB"

    def s_analyze():
        if "shot" not in state:
            return "跳过（没拍成）"
        st = exposure.analyze(state["shot"])
        state["stats"] = st
        return (f"中位 {st['median']:.3f}  高光溢出 {st['clip_hi'] * 100:.1f}%  "
                f"死黑 {st['clip_lo'] * 100:.1f}%")

    def s_zoom():
        """放大取景 + 清晰度（python-gphoto2 会话；先把当前会话关掉）"""
        close = getattr(cam, "close", None)
        if close:
            close()
        try:
            from fengniao.eosrpc import Session, sharpness
        except Exception as e:
            raise GPhotoError(f"放大取景要 python-gphoto2：{e}")
        from PIL import Image
        with Session() as s:
            p0 = s.preview(os.path.join(out, "zoom0.jpg"), zoom=0)
            p5 = s.preview(os.path.join(out, "zoom5.jpg"), zoom=5)
            w0, w5 = Image.open(p0).size[0], Image.open(p5).size[0]
            sc = sharpness(p5)
        if w5 == w0:
            raise GPhotoError(f"5x 放大没生效（宽度都是 {w0}）")
        return f"全幅 {w0}px → 5x {w5}px  清晰度 {sc:.1f}"

    def s_bulb():
        if args.bulb <= 0:
            return "跳过（加 --bulb 秒数才测）"
        if state.get("mode") not in ("Bulb", "Manual") and not args.force:
            return f"跳过（转盘在 {state['mode']} 档，BULB 需要机身 B 或 M 档）"
        rel = cam.find_key("eosremoterelease")
        if not rel or not cam._set_choice(rel, ("Press Full MF", "Press Full AF", "Press Full", "4", "2")):
            raise GPhotoError("没找到 eosremoterelease（非佳能机身？）")
        before = cam._last_file_number()
        try:
            time.sleep(args.bulb)
        finally:
            cam._set_choice(rel, ("Release", "Release Full", "7"))
        time.sleep(0.5)
        files = cam._fetch_newest(os.path.join(out, "bulb.%C"), before_no=before, timeout=30)
        if not files:
            raise GPhotoError("BULB 后没取到文件")
        return f"{os.path.basename(files[0])} {os.path.getsize(files[0]) / 1e6:.1f}MB"

    print(f"产物目录: {out}")
    for name, fn in (("detect", s_detect), ("info", s_info), ("preview", s_preview),
                     ("shoot", s_shoot), ("analyze", s_analyze), ("zoom", s_zoom), ("bulb", s_bulb)):
        step(name, fn)

    ok = sum(1 for r in results if r[1])
    print("\n== 真机冒烟 ==")
    for name, passed, dt, msg in results:
        print(f"{'✓' if passed else '✗'} {name:<8} {dt:5.1f}s  {msg}")
    print(f"\n结论: {ok}/{len(results)} 通过")
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
