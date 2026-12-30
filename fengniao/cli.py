"""命令行入口：fengniao <command> ..."""
from __future__ import annotations

import argparse
import os
import platform
import shutil
import signal
import sys
import time

from . import __version__
from .gphoto import Camera, GPhotoError, have_ffmpeg, ffmpeg_bin, open_camera
from . import presets, util, exposure, timelapse, video, stack

HOME_OUT = os.path.expanduser("~/Pictures/风鸟摄影")


def _need_cam(cam: Camera):
    cams = cam.detect()
    if not cams:
        print("✗ 没检测到相机。检查：USB 数据线（不是充电线）、相机开机、机身通信设置=PTP、"
              "退出图像捕捉/EOS Utility。跑 `fengniao doctor` 看详细诊断。")
        sys.exit(2)
    return cams


def cmd_detect(cam, args):
    cams = cam.detect()
    if not cams:
        print("未检测到相机")
        return 1
    for c in cams:
        print(f"在线: {c['model']}  {c['port']}")
    return 0


def cmd_info(cam, args):
    cams = _need_cam(cam)
    print(f"型号: {cams[0]['model']}  端口: {cams[0]['port']}")
    info = cam.summary()
    for k, v in info.items():
        print(f"{k}: {v}")
    for name in ("shutterspeed", "aperture", "iso", "autoexposuremode", "exposurecompensation",
                 "whitebalance", "imageformat", "imagequality", "storagespace", "batterylevel"):
        key = cam.find_key(name)
        if not key:
            continue
        try:
            cv = cam.get_config(key)
            print(f"{name}: {cv.current}")
        except GPhotoError:
            pass
    return 0


def cmd_list(cam, args):
    _need_cam(cam)
    paths = cam.list_config()
    if args.filter:
        paths = [p for p in paths if args.filter.lower() in p.lower()]
    for p in paths:
        print(p)
    print(f"\n共 {len(paths)} 项")
    return 0


def cmd_get(cam, args):
    _need_cam(cam)
    key = cam.find_key(args.name) or args.name
    cv = cam.get_config(key)
    print(f"Label: {cv.label}\nType: {cv.type}\nCurrent: {cv.current}")
    if args.choices:
        for i, lab in cv.choices.items():
            print(f"Choice: {i} {lab}")
    return 0


def cmd_set(cam, args):
    _need_cam(cam)
    key = cam.find_key(args.name) or args.name
    cv = cam.get_config(key)
    value = args.value
    labels = {str(l) for l in cv.choices.values()}
    if cv.choices and args.value not in labels:
        if args.value.isdigit() and int(args.value) in cv.choices:
            value = cv.choices[int(args.value)]  # 明确给编号（且不是某个标签）才按编号取
        else:
            choice = presets.resolve_choice(args.kind or "auto", args.value, cv.choices)
            if choice:
                value = choice
    if not cam.set_config(key, value):
        print(f"✗ 写入失败: {key}={value}")
        return 1
    check = cam.get_config(key).current
    ok = str(check) == str(value) or not cv.choices
    print(f"{key} = {value}" + ("" if ok else f"  (回读: {check})"))
    return 0 if ok else 1


def cmd_preset(cam, args):
    if args.list:
        for name, spec in presets.SCENES.items():
            desc = ", ".join(f"{k}={v}" for k, v in spec.items() if k != "notes")
            print(f"{name}: {desc}")
        return 0
    if not args.scene:
        print("场景: " + " | ".join(presets.SCENES))
        return 1
    _need_cam(cam)
    applied, skipped = presets.apply_preset(cam, args.scene, dry_run=args.dry_run)
    for note in presets.SCENES[args.scene].get("notes", []):
        print(f"提示: {note}")
    if skipped:
        print("跳过: " + "; ".join(f"{k}({why})" for k, why in skipped))
    return 0 if applied else 1


def cmd_shoot(cam, args):
    _need_cam(cam)
    outdir = args.out or os.path.join(HOME_OUT, time.strftime("%Y-%m-%d"))
    os.makedirs(outdir, exist_ok=True)
    ok = 0
    for i in range(args.count):
        name = f"IMG_{time.strftime('%Y%m%d_%H%M%S')}_{i + 1}"
        try:
            files = cam.capture(os.path.join(outdir, name + ".%C"), download=not args.no_download)
            ok += 1
            for f in files:
                print(f"OK {f}  ({os.path.getsize(f) / 1e6:.1f}MB)")
            if not files:
                print(f"OK 已拍（未下载）第 {i + 1} 张")
        except GPhotoError as e:
            print(f"✗ 第 {i + 1} 张失败: {e}")
            break
        if i + 1 < args.count:
            time.sleep(args.interval)
    return 0 if ok else 1


def cmd_preview(cam, args):
    _need_cam(cam)
    path = args.file or os.path.join(HOME_OUT, time.strftime("preview_%H%M%S.jpg"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    got = cam.preview(path)
    if got:
        print(f"预览: {got} ({os.path.getsize(got) / 1e3:.0f}KB)")
        return 0
    print("✗ 预览失败（实时取景需要机身支持 PTP 取景）")
    return 1


def cmd_auto(cam, args):
    _need_cam(cam)
    q = getattr(args, "quality", False)
    r = exposure.auto_expose(cam, target=args.target, iters=args.iters, keep_dir=args.out,
                             quality=q, max_iso=getattr(args, "max_iso", 800.0),
                             min_shutter=getattr(args, "min_shutter", 1 / 30),
                             max_shutter=getattr(args, "max_shutter", 1.0))
    if q and r["file"]:
        print(f"画质模式: ISO≤{getattr(args, 'max_iso', 800.0):g}，快门≥1/{1 / max(getattr(args, 'min_shutter', 1 / 30), 1e-6):.0f}s，"
              "光圈优先镜头最锐档")
    return 0 if r["file"] else 1


def cmd_timelapse(cam, args):
    _need_cam(cam)
    outdir = args.out or os.path.join(HOME_OUT, "timelapse", time.strftime("%Y%m%d_%H%M%S"))
    s = timelapse.run(cam, outdir, interval=args.interval, count=args.count, duration=args.duration,
                      until=args.until, card=args.card, resume=not args.no_resume,
                      adapt_every=args.adapt, target=args.target, retries=args.retries)
    return 0 if s["ok"] else 1


def cmd_bulb(cam, args):
    """BULB 长曝光（佳能 EOS 走 eosremoterelease 按下/松开）。"""
    _need_cam(cam)
    rel = cam.find_key("eosremoterelease")
    if not rel:
        print("✗ 这台相机没暴露 eosremoterelease，BULB 只能机身手动（或改长曝降噪/用短门连拍堆栈）")
        return 1
    if not cam._set_choice(rel, ("Press Full MF", "Press Full AF", "Press Full", "4", "2")):
        print("✗ 按不下快门（eosremoterelease 设不进去）")
        return 1
    before_no = 0
    if args.download:
        try:
            before_no = cam._last_file_number()
        except GPhotoError:
            before_no = 0
    print(f"BULB 曝光 {args.seconds}s …")
    time.sleep(args.seconds)
    cam._set_choice(rel, ("Release Full", "Release", "7"))
    print("已松开快门")
    if args.download:
        outdir = args.out or os.path.expanduser(HOME_OUT)
        os.makedirs(outdir, exist_ok=True)
        name = os.path.join(outdir, f"bulb_{time.strftime('%Y%m%d_%H%M%S')}.%C")
        got = cam._fetch_newest(name, before_no=before_no, timeout=180)
        print(f"已取回: {got[0]}" if got else "已松开快门，但没取回文件（看卡上）")
    return 0


def cmd_zoom(cam, args):
    """实时取景放大（5D2: 5x/10x 有效）+ 清晰度读数。"""
    from .eosrpc import EosError, Session, sharpness
    out = args.out or os.path.join(HOME_OUT, time.strftime("zoom_%H%M%S.jpg"))
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    try:
        with Session() as s:
            s.preview(out, zoom=args.level)
    except EosError as e:
        print(f"✗ {e}")
        return 1
    print(f"取景 {args.level}x: {out} ({os.path.getsize(out) / 1e3:.0f}KB) 清晰度 {sharpness(out):.1f}")
    return 0


def cmd_focus(cam, args):
    """放大对焦辅助：每 0.4s 取一帧，打印清晰度（拉普拉斯方差），拧对焦环看数字升。"""
    from .eosrpc import EosError, Session, sharpness
    tmp = os.path.join(HOME_OUT, "_focus_tmp.jpg")
    os.makedirs(HOME_OUT, exist_ok=True)
    best = 0.0
    try:
        with Session() as s:
            print(f"放大 {args.level}x 清晰度读数：拧对焦环，数字越大越清晰（{args.seconds:.0f}s）")
            t0, i = time.time(), 0
            while time.time() - t0 < args.seconds:
                s.preview(tmp, zoom=args.level)
                sc = sharpness(tmp)
                i += 1
                peak = " ★新高" if sc > best else ""
                best = max(best, sc)
                print(f"  #{i} 清晰度 {sc:8.1f}{peak}")
                time.sleep(args.interval)
    except KeyboardInterrupt:
        print("已结束")
    except EosError as e:
        print(f"✗ {e}")
        return 1
    print(f"最高清晰度 {best:.1f}")
    return 0


def cmd_movie(cam, args):
    """录像：机身转盘必须在摄像档（摄像机图标）。"""
    from .eosrpc import EosError, Session
    outdir = args.out or os.path.join(HOME_OUT, "movie")
    print(f"录像 {args.seconds}s …")
    try:
        with Session() as s:
            dest = s.record(args.seconds, outdir)
    except EosError as e:
        print(f"✗ {e}")
        return 1
    print(f"已录: {dest} ({os.path.getsize(dest) / 1e6:.1f}MB)")
    return 0


def cmd_web(cam, args):
    """本地网页控制台（实时取景/放大对焦/拍摄/录像）。"""
    from .eosrpc import EosError
    from .webapp import serve
    try:
        host = args.host or ("0.0.0.0" if getattr(args, "lan", False) else "127.0.0.1")
        pin = getattr(args, "pin", None)
        if pin is None and host in ("0.0.0.0", "::", ""):
            import random
            pin = f"{random.randint(0, 9999):04d}"  # --lan 默认带随机 PIN，防同网段乱拍
        serve(host=host, port=args.port, outdir=args.out or os.path.join(HOME_OUT, "web"),
              allow_movie=not getattr(args, "no_movie", False), pin=pin)
    except EosError as e:
        print(f"✗ {e}")
        return 1
    return 0


def cmd_video(cam, args):
    try:
        video.make_video(args.dir, fps=args.fps, out=args.out, target_seconds=args.target_seconds,
                         height=args.height, crf=args.crf, deflicker=args.deflicker)
    except RuntimeError as e:
        print(f"✗ {e}")
        return 1
    return 0


def cmd_gif(cam, args):
    try:
        video.make_gif(args.dir, fps=args.fps, width=args.width, out=args.out)
    except RuntimeError as e:
        print(f"✗ {e}")
        return 1
    return 0


def cmd_stack(cam, args):
    try:
        if args.mode == "trails":
            stack.stack_trails(args.dir, out=args.out, max_width=args.max_width)
        elif args.mode == "stars":
            stack.stack_stars(args.dir, out=args.out, max_width=args.max_width)
        else:
            stack.deflicker_frames(args.dir, outdir=args.out)
    except RuntimeError as e:
        print(f"✗ {e}")
        return 1
    return 0


def cmd_analyze(cam, args):
    try:
        st = exposure.analyze(args.file)
    except Exception as e:  # noqa: BLE001
        print(f"✗ 分析失败: {e}")
        return 1
    print(f"中位亮度 {st['median']:.3f}  平均 {st['mean']:.3f}  "
          f"高光溢出(≥250) {st['clip_hi']*100:.1f}%  暗部死黑(<8) {st['clip_lo']*100:.1f}%")
    if st["clip_hi"] > 0.1:
        print("建议: 高光溢出偏多，压 1-2 档或改点测")
    elif st["median"] < 0.2:
        print("建议: 整体偏暗，提 1-2 档（注意别把要保留的暗部抹平）")
    else:
        print("建议: 曝光看起来合理")
    return 0


def cmd_compose(cam, args):
    """构图评分：主体位置/占比、地平线倾斜、曝光，只给建议不转相机。"""
    import json as _json
    import tempfile
    try:
        from . import compose
    except ImportError as e:
        print(f"✗ 构图评分需要 numpy（pip install numpy）：{e}")
        return 1
    path = args.file
    if not path:
        _need_cam(cam)
        tmp = tempfile.mkdtemp(prefix="fengniao_compose_")
        path = os.path.join(tmp, "lv.jpg")
        try:
            got = cam.preview(path)
        except GPhotoError as e:
            print(f"✗ {e}")
            return 1
        path = got or path
    if not os.path.exists(path):
        print(f"✗ 找不到文件：{path}")
        return 1
    r = compose.score(path)
    print(_json.dumps(r, ensure_ascii=False, indent=2) if args.json else compose.format_report(r))
    if not args.file:
        print(f"（用的是实时取景帧 {path}）")
    return 0


def cmd_doctor(cam, args):
    print("== 环境 ==")
    print(f"系统: {platform.system()} {platform.release()}   Python {platform.python_version()}")
    problems = []
    print(f"相机后端: {type(cam).__name__}  ({cam.version()})")
    has_py_gphoto = True
    try:
        import gphoto2 as _gp
        print(f"python-gphoto2: ✓ {getattr(_gp, '__version__', '')}".strip())
    except ImportError:
        has_py_gphoto = False
        print("python-gphoto2: 未装（可选：pip install --user gphoto2；装了更快，也是放大取景/录像的前提）")
    cli = shutil.which("gphoto2")
    if isinstance(cam, Camera):
        print(f"gphoto2 CLI: {cli or '✗ 未安装'}")
    else:
        print(f"gphoto2 CLI: {cli or '未安装（已走 python-gphoto2 后端，不影响）'}")
    if not has_py_gphoto and not cli:
        problems.append("装 gphoto2（brew install gphoto2）或 python-gphoto2（pip install --user gphoto2）")
    print(f"ffmpeg: {'✓ ' + ffmpeg_bin() if have_ffmpeg() else '✗ 未安装（延时出片需要）'}")
    if not have_ffmpeg():
        problems.append("装 ffmpeg（brew install ffmpeg / apt install ffmpeg）")
    try:
        from PIL import Image  # noqa: F401
        print("Pillow: ✓")
    except ImportError:
        print("Pillow: ✗（闭环测光/堆栈需要）")
        problems.append("pip install Pillow（或 pip install numpy 加速堆栈）")
    try:
        import numpy  # noqa: F401
        print("numpy: ✓")
    except ImportError:
        print("numpy: 未装（可选，装了堆栈快很多）")

    print("\n== 相机 ==")
    cams = cam.detect()
    if cams:
        for c in cams:
            print(f"✓ {c['model']}  {c['port']}")
        try:
            info = cam.summary()
            for k in ("serial_number", "battery_level"):
                if k in info:
                    print(f"  {k}: {info[k]}")
        except GPhotoError:
            pass
    else:
        print("✗ gphoto2 没看到相机（系统层 USB 有没有认到：见下面）")
        problems.append("接 USB 数据线、开机、机身通信设置改 PTP、退出图像捕捉/EOS Utility/照片")

    sysname = platform.system()
    if sysname == "Darwin":
        import subprocess
        ioreg = subprocess.run(["ioreg", "-p", "IOUSB", "-l", "-w0"], capture_output=True, text=True).stdout
        cand = [l for l in ioreg.splitlines() if "0x4a9" in l or "Canon" in l]
        print("\n== USB 层（macOS ioreg，佳能 VID 0x04a9）==")
        print("✓ 系统看到了佳能设备" if cand else "✗ 系统层没看到佳能设备（换线/换口/相机没开机）")
        if not cand:
            problems.append("换一根 USB 数据线/换个口；确认相机开机")
        ps = subprocess.run(["pgrep", "-lf", "PTPCamera|Image Capture|EOS Utility|Photos"],
                            capture_output=True, text=True).stdout
        ps = "\n".join(l for l in ps.splitlines() if "icdd" not in l).strip()  # icdd 是系统常驻，不算抢占
        if ps:
            print("⚠ 有进程可能抢占相机:\n" + ps)
            problems.append("退出『图像捕捉』『照片』『EOS Utility』（或 `killall PTPCamera`）")
    print("\n== 结论 ==")
    if problems:
        print("需要处理：")
        for i, p in enumerate(problems, 1):
            print(f"  {i}. {p}")
        return 1
    print("环境与相机就绪 ✓")
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="fengniao", description="风鸟摄影 — 老单反 + AI 智能体")
    p.add_argument("--version", action="version", version=f"fengniao {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("detect", help="检测相机").set_defaults(func=cmd_detect)
    sub.add_parser("info", help="相机型号/电量/当前参数").set_defaults(func=cmd_info)

    pl = sub.add_parser("list", help="列出可调参数")
    pl.add_argument("filter", nargs="?")
    pl.set_defaults(func=cmd_list)

    pg = sub.add_parser("get", help="读参数")
    pg.add_argument("name")
    pg.add_argument("--choices", action="store_true")
    pg.set_defaults(func=cmd_get)

    ps = sub.add_parser("set", help="写参数")
    ps.add_argument("name")
    ps.add_argument("value")
    ps.add_argument("--kind", default=None, help="shutter|aperture|iso|ec|mode|wb（用于把 5.6 匹配成标签）")
    ps.set_defaults(func=cmd_set)

    pp = sub.add_parser("preset", help="场景预设")
    pp.add_argument("scene", nargs="?")
    pp.add_argument("--list", action="store_true")
    pp.add_argument("--dry-run", action="store_true")
    pp.set_defaults(func=cmd_preset)

    psh = sub.add_parser("shoot", help="拍摄")
    psh.add_argument("count", nargs="?", type=int, default=1)
    psh.add_argument("--out")
    psh.add_argument("--interval", type=float, default=1.0)
    psh.add_argument("--no-download", action="store_true")
    psh.set_defaults(func=cmd_shoot)

    ppr = sub.add_parser("preview", help="实时取景预览")
    ppr.add_argument("file", nargs="?")
    ppr.set_defaults(func=cmd_preview)

    pa = sub.add_parser("auto", help="闭环自动测光")
    pa.add_argument("--target", type=float, default=0.45)
    pa.add_argument("--iters", type=int, default=5)
    pa.add_argument("--out")
    pa.add_argument("--quality", action="store_true",
                    help="画质优先：光圈拨到最锐档、ISO 先压最低（太亮先降 ISO），太暗先升 ISO（不超 --max-iso）")
    pa.add_argument("--max-iso", type=float, default=800)
    pa.add_argument("--min-shutter", type=float, default=1 / 30, help="手持快门底线（秒），比它还慢就改升 ISO")
    pa.add_argument("--max-shutter", type=float, default=1.0, help="画质模式的快门上限（秒），再长就停不拍")
    pa.set_defaults(func=cmd_auto)

    pt = sub.add_parser("timelapse", help="延时摄影")
    pt.add_argument("interval", type=float)
    pt.add_argument("count", nargs="?", type=int)
    pt.add_argument("--duration", type=float, help="总时长（秒），自动算张数")
    pt.add_argument("--until", help="拍到几点，如 18:30 或 +90（分钟）")
    pt.add_argument("--out")
    pt.add_argument("--card", action="store_true", help="只拍不下载（速度快）")
    pt.add_argument("--no-resume", action="store_true", help="忽略已有帧，重新编号")
    pt.add_argument("--adapt", type=int, default=0, help="每 N 帧重跑一次自动测光（渐变光）")
    pt.add_argument("--target", type=float, default=0.45)
    pt.add_argument("--retries", type=int, default=3)
    pt.set_defaults(func=cmd_timelapse)

    pb = sub.add_parser("bulb", help="BULB 长曝光（佳能 EOS）")
    pb.add_argument("seconds", type=float)
    pb.add_argument("--out")
    pb.add_argument("--no-download", dest="download", action="store_false")
    pb.set_defaults(func=cmd_bulb, download=True)

    pz = sub.add_parser("zoom", help="实时取景放大（5/10 倍）+ 清晰度读数")
    pz.add_argument("level", nargs="?", type=int, default=5, choices=[0, 5, 10])
    pz.add_argument("--out")
    pz.set_defaults(func=cmd_zoom)

    pf = sub.add_parser("focus", help="放大对焦辅助（清晰度实时读数）")
    pf.add_argument("--level", type=int, default=5, choices=[0, 5, 10])
    pf.add_argument("--seconds", type=float, default=20)
    pf.add_argument("--interval", type=float, default=0.4)
    pf.set_defaults(func=cmd_focus)

    pm = sub.add_parser("movie", help="录像（机身转盘需在摄像档）")
    pm.add_argument("seconds", type=float)
    pm.add_argument("--out")
    pm.set_defaults(func=cmd_movie)

    pw = sub.add_parser("web", help="本地网页控制台（实时取景/放大对焦/拍摄/录像）")
    pw.add_argument("--host", default=None)
    pw.add_argument("--lan", action="store_true",
                    help="监听 0.0.0.0，让 iPad/手机在同 Wi-Fi 打开 /monitor 当监视器（打印地址+二维码）")
    pw.add_argument("--pin", help="网页访问 PIN；--lan 时不给就随机 4 位（不设就别放公共 Wi-Fi）")
    pw.add_argument("--port", type=int, default=8000)
    pw.add_argument("--out")
    pw.add_argument("--no-movie", action="store_true", help="页面上不显示录像按钮（也不允许录像）")
    pw.set_defaults(func=cmd_web)

    pv = sub.add_parser("video", help="帧目录 -> mp4")
    pv.add_argument("dir")
    pv.add_argument("--fps", type=float)
    pv.add_argument("--target-seconds", type=float, help="按目标成片时长自动算 fps")
    pv.add_argument("--height", type=int, default=1080)
    pv.add_argument("--crf", type=int, default=18)
    pv.add_argument("--deflicker", action="store_true", help="ffmpeg 去闪烁（渐变光）")
    pv.add_argument("--out")
    pv.set_defaults(func=cmd_video)

    gif_p = sub.add_parser("gif", help="帧目录 -> gif")
    gif_p.add_argument("dir")
    gif_p.add_argument("--fps", type=float, default=12)
    gif_p.add_argument("--width", type=int, default=640)
    gif_p.add_argument("--out")
    gif_p.set_defaults(func=cmd_gif)

    pst = sub.add_parser("stack", help="后期堆栈")
    pst.add_argument("mode", choices=["trails", "stars", "deflicker"])
    pst.add_argument("dir")
    pst.add_argument("--out")
    pst.add_argument("--max-width", type=int, default=3000)
    pst.set_defaults(func=cmd_stack)

    pan = sub.add_parser("analyze", help="分析一张照片的亮度/溢出")
    pan.add_argument("file")
    pan.set_defaults(func=cmd_analyze)

    pco = sub.add_parser("compose", help="构图评分（主体位置/占比、地平线、曝光）——只给建议")
    pco.add_argument("file", nargs="?", help="不给就看实时取景当前这一帧")
    pco.add_argument("--json", action="store_true")
    pco.set_defaults(func=cmd_compose)

    sub.add_parser("doctor", help="环境+相机诊断").set_defaults(func=cmd_doctor)
    return p


def main(argv=None):
    try:
        signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    except Exception:
        pass
    parser = build_parser()
    args = parser.parse_args(argv)
    cam = open_camera()
    try:
        return args.func(cam, args) or 0
    except GPhotoError as e:
        print(f"✗ {e}")
        return 2
    except KeyboardInterrupt:
        print("\n已中断")
        return 130
    finally:
        close = getattr(cam, "close", None)  # 退出前把 PTP 会话干净关掉（被 SIGTERM/超时打断也不留半截）
        if close:
            try:
                close()
            except Exception:
                pass
