#!/usr/bin/env python3
"""风鸟摄影助手 · 图形界面（Tkinter + 常驻 python-gphoto2 会话）。

和网页控制台同一个数据层（fengniao.eosrpc.Session / webapp.Console）：
- 实时取景 1.5-2fps（同一 PTP 会话里连续取帧，不是每条命令重开相机）
- 拍摄 / 放大 / 改参数 / 画质优先测光 / 构图评分 都在这个会话里做
- 只吃文件的工具（分析/出片/堆栈/诊断）照样走 CLI 子进程
- 需要独占相机的长任务（延时/BULB/对焦辅助/真机冒烟/网页控制台/终端菜单）：
  先把 GUI 会话释放，再开终端窗口跑，跑完点「重连相机」

启动：`python3 fengniao/gui.py`；冒烟：FENGNIAO_GUI_TEST=8 python3 fengniao/gui.py
"""
from __future__ import annotations

import io
import os
import queue
import signal
from collections import deque
import subprocess
import sys
import tempfile
import threading
import time

import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

try:
    from PIL import Image, ImageTk
except Exception:  # pragma: no cover
    Image = None

HOME_OUT = os.path.expanduser("~/Pictures/风鸟摄影")
BG, PANEL, FG, MUTED, ACCENT, OK, WARN = "#14171c", "#1d2229", "#e6e6e6", "#98a2b3", "#2b6cb0", "#2f855a", "#b7791f"


def sharp_of(im) -> float:
    """拉普拉斯方差（越大越清晰）：在内存 PIL 图上算，只取中心 1/2 区。"""
    import numpy as np
    a = np.asarray(im.convert("L"), dtype=float)
    h, w = a.shape
    c = a[h // 4: 3 * h // 4, w // 4: 3 * w // 4]
    lap = c[:-2, 1:-1] + c[2:, 1:-1] + c[1:-1, :-2] + c[1:-1, 2:] - 4 * c[1:-1, 1:-1]
    return float(lap.var())


def find_project() -> str:
    """仓库路径：FENGNIAO_HOME > gui.py 上一级（app 内置副本）> ~/projects/fengniao-photography。"""
    env = os.environ.get("FENGNIAO_HOME")
    this = os.path.dirname(os.path.abspath(__file__))
    for p in (env, os.path.dirname(this), os.path.expanduser("~/projects/fengniao-photography")):
        if p and os.path.exists(os.path.join(p, "bin", "fengniao")):
            return p
    return os.path.dirname(this)


PROJ = find_project()
if PROJ not in sys.path:
    sys.path.insert(0, PROJ)  # 直接 python3 fengniao/gui.py 时 sys.path[0] 是 fengniao/，要补上仓库根

PY = sys.executable
FN = [PY, os.path.join(PROJ, "bin", "fengniao")]

from fengniao import compose as compose_mod
from fengniao import exposure as exposure_mod
from fengniao import presets as presets_mod
from fengniao.eosrpc import ZOOM_LEVELS, Session
from fengniao.gphoto import ConfigValue
from fengniao.webapp import Console


class SessionCamera:
    """把 eosrpc.Session 适配成 exposure/presets 要的 Camera 接口（同一会话，不抢相机）。"""

    def __init__(self, session):
        self.s = session

    def find_key(self, name):
        try:
            self.s.get(name)
            return name
        except Exception:
            return None

    def get_config(self, key):
        cur = self.s.get(key)
        ch = self.s.choices(key)
        return ConfigValue(key=key, current=cur, choices={i: v for i, v in enumerate(ch)})

    def set_config(self, key, value):
        self.s.set(key, value)
        return True

    def capture(self, path, download=True, timeout=None):
        return self.s.capture(path)

    def preview(self, path, zoom=None):
        return self.s.preview(path, zoom)

    def summary(self):
        return self.s.status()


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("风鸟摄影助手")
        root.geometry("1240x800")
        root.minsize(980, 640)
        root.configure(bg=BG)
        self.jobs: queue.Queue = queue.Queue()
        self._ui_q: queue.Queue = queue.Queue()  # Tk 不是线程安全的：worker 只往这里塞，主线程 _pump 里执行
        self.live_on = True
        self.zoom = 0
        self.console = None
        self.tmpdir = tempfile.mkdtemp(prefix="fengniao_gui_")
        self._photo = None
        self._frame_n = 0
        self._last_status_ts = 0.0
        self._closing = False
        self._latest = None          # {"im": PIL, "seq": int, "sharp": float|None, "t": float, "zoom": int}
        self._shown_seq = 0
        self._drawn_sharp = None
        self._ft = deque(maxlen=60)  # 最近 60 帧的抓取时间戳，算 fps
        self._last_sharp = None
        self._disp_size = (860, 560)
        self._build_ui()
        threading.Thread(target=self._worker, daemon=True).start()
        self.root.after(150, self._pump)
        root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ---------------- UI ----------------
    def _btn(self, parent, text, cmd, bg=ACCENT):
        return tk.Button(parent, text=text, command=cmd, bg=bg, fg="white", activebackground="#3b82f6",
                         activeforeground="white", relief="flat", bd=0, padx=8, pady=5, cursor="hand2")

    def _build_ui(self):
        r = self.root
        top = tk.Frame(r, bg=PANEL)
        top.pack(side="top", fill="x")
        self.lbl = {}
        for key, w in (("model", 22), ("mode", 7), ("aperture", 6), ("iso", 8), ("shutter", 10),
                       ("battery", 7), ("lens", 26)):
            f = tk.Frame(top, bg=PANEL)
            f.pack(side="left", padx=10, pady=6)
            self.lbl[key] = tk.Label(f, text="–", bg=PANEL, fg=FG, font=("Helvetica", 12, "bold"), width=w, anchor="w")
            self.lbl[key].pack(anchor="w")
        self.lbl["badge"] = tk.Label(top, text="正在连接相机…", bg=PANEL, fg=WARN, font=("Helvetica", 11))
        self.lbl["badge"].pack(side="right", padx=12)

        body = tk.Frame(r, bg=BG)
        body.pack(fill="both", expand=True)

        left = tk.Frame(body, bg="#000")
        left.pack(side="left", fill="both", expand=True, padx=(10, 6), pady=8)
        self.canvas = tk.Label(left, bg="#000", fg="#666", text="正在连接相机…", font=("Helvetica", 15))
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self._on_canvas_resize)
        bar = tk.Frame(left, bg="#000")
        bar.pack(fill="x")
        for lvl, txt in ((0, "全幅"), (5, "5x 放大"), (10, "10x 放大")):
            self._btn(bar, txt, lambda l=lvl: self.set_zoom(l), bg=("#2d3748" if lvl else ACCENT)).pack(
                side="left", padx=4, pady=4)
        self.lbl["sharp"] = tk.Label(bar, text="清晰度 –", bg="#000", fg="#f6e05e", font=("Helvetica", 13, "bold"))
        self.lbl["sharp"].pack(side="left", padx=12)
        self.lbl["live_info"] = tk.Label(bar, text="", bg="#000", fg=MUTED, font=("Helvetica", 11))
        self.lbl["live_info"].pack(side="right", padx=10)

        right = tk.Frame(body, bg=PANEL, width=330)
        right.pack(side="right", fill="y", padx=(0, 10), pady=8)
        right.pack_propagate(False)
        self.right_panel = right

        def section(title):
            f = tk.Frame(right, bg=PANEL)
            f.pack(fill="x", padx=12, pady=(10, 0))
            tk.Label(f, text=title, bg=PANEL, fg=MUTED, font=("Helvetica", 10)).pack(anchor="w")
            row = tk.Frame(right, bg=PANEL)
            row.pack(fill="x", padx=8, pady=(2, 0))
            return row

        row = section("拍摄")
        self._btn(row, "拍一张", self.shoot, OK).pack(side="left", padx=2, pady=2)
        self._btn(row, "连拍…", self.shoot_burst).pack(side="left", padx=2)
        self._btn(row, "构图评分", self.compose).pack(side="left", padx=2)

        row = section("测光")
        self._btn(row, "画质优先测光", self.auto_quality, OK).pack(side="left", padx=2)
        self._btn(row, "普通测光", self.auto_plain).pack(side="left", padx=2)

        row = section("参数（改完点应用）")
        self.vars = {}
        for i, (name, label) in enumerate((("aperture", "光圈"), ("iso", "ISO"), ("shutterspeed", "快门"))):
            tk.Label(row, text=label, bg=PANEL, fg=FG, width=4, anchor="e").grid(row=i, column=0, pady=2)
            v = tk.StringVar()
            cb = ttk.Combobox(row, textvariable=v, width=16, state="readonly")
            cb.grid(row=i, column=1, padx=4, pady=2)
            self.vars[name] = (cb, v)
        self._btn(row, "应用", self.apply_params, OK).grid(row=0, column=2, rowspan=2, padx=4, sticky="ns")
        self._btn(row, "刷新", lambda: self._enqueue("refresh")).grid(row=2, column=2, padx=4)

        row = section("预设")
        self.preset_var = tk.StringVar()
        self.preset_cb = ttk.Combobox(row, textvariable=self.preset_var, width=14, state="readonly")
        self.preset_cb.pack(side="left", padx=2)
        self.preset_cb["values"] = ["bird", "moon", "stars", "snow", "portrait", "traffic"]
        self._btn(row, "套用", self.apply_preset).pack(side="left", padx=2)

        row = section("长曝光 / 延时 / 对焦（终端窗口跑，先释放相机）")
        self._btn(row, "BULB…", self.bulb, WARN).pack(side="left", padx=2)
        self._btn(row, "延时…", self.timelapse).pack(side="left", padx=2)
        self._btn(row, "对焦…", self.focus_assist).pack(side="left", padx=2)

        row = section("文件工具（不吃相机）")
        self._btn(row, "存预览", self.save_preview).pack(side="left", padx=2)
        self._btn(row, "曝光分析…", self.analyze).pack(side="left", padx=2)
        self._btn(row, "出片…", self.make_video).pack(side="left", padx=2)
        self._btn(row, "堆栈…", self.stack).pack(side="left", padx=2)

        row = section("其它")
        self._btn(row, "诊断", self.doctor, bg="#4a5568").pack(side="left", padx=2)
        self._btn(row, "真机冒烟", self.smoke, bg="#4a5568").pack(side="left", padx=2)
        self._btn(row, "网页控制台", self.open_web, bg="#4a5568").pack(side="left", padx=2)
        row = tk.Frame(right, bg=PANEL)
        row.pack(fill="x", padx=8, pady=(2, 0))
        self._btn(row, "终端菜单", self.open_menu, bg="#4a5568").pack(side="left", padx=2)
        self._btn(row, "重连相机", lambda: self._enqueue("reopen"), bg="#4a5568").pack(side="left", padx=2)

        bottom = tk.Frame(self.root, bg=BG)
        bottom.pack(fill="x", padx=10, pady=(0, 8))
        self.log = tk.Text(bottom, height=7, bg="#0d1014", fg="#cfd8e3", insertbackground="#fff",
                           relief="flat", font=("Menlo", 11), wrap="word")
        sb = tk.Scrollbar(bottom, command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set)
        self.log.pack(side="left", fill="x", expand=True)
        sb.pack(side="right", fill="y")
        self.root.bind("<space>", lambda e: self.shoot())
        self.root.bind("<plus>", lambda e: self._zoom_step(1))
        self.root.bind("<equal>", lambda e: self._zoom_step(1))
        self.root.bind("<minus>", lambda e: self._zoom_step(-1))
        self.root.bind("<Key-0>", lambda e: self.set_zoom(0))
        self.root.bind("<F11>", lambda e: self._toggle_fullscreen())
        self.root.bind("<Escape>", lambda e: self._set_fullscreen(False))
        self.root.bind("<F9>", lambda e: self._toggle_panel())
        self.say("就绪。左侧实时取景，右侧直接操作；日志在下面。快捷键：空格拍 · +/-/0 缩放 · F11 全屏 · F9 隐藏面板")

    # ---------------- 日志 / 调度 ----------------
    def say(self, text: str):
        line = text.rstrip()
        self.log.insert("end", line + "\n")
        self.log.see("end")
        # 同时落一份到 /tmp（LaunchServices 起的 app 看不到 stdout，排障用）
        try:
            with open("/tmp/fengniao-gui.log", "a", encoding="utf-8") as fh:
                fh.write(time.strftime("%H:%M:%S ") + line + "\n")
        except Exception:
            pass

    def ui(self, fn, *a):
        """worker 线程 → 主线程：塞队列，由 _pump 在 Tk 主循环里执行（不能直接 root.after）。"""
        self._ui_q.put((fn, a))

    def _enqueue(self, kind, **kw):
        self.jobs.put((kind, kw))

    def _worker(self):
        if not self._open_session():
            time.sleep(1.0)
            self._open_session()
        while not self._closing:
            try:
                kind, kw = self.jobs.get(timeout=0.02 if self.live_on else 0.2)
            except queue.Empty:
                if self.live_on and self.console is not None:
                    self._do_live()
                else:
                    time.sleep(0.1)
                continue
            try:
                if kind == "call":
                    kw["fn"]()
                elif kind == "cli":
                    self._run_cli(kw["args"])
                elif kind == "refresh":
                    self._refresh_status()
                elif kind == "release":
                    self._release_session(kw.get("then"))
                elif kind == "reopen":
                    self._open_session()
            except Exception as e:
                self.ui(self.say, f"✗ {e}")

    def _open_session(self) -> bool:
        try:
            s = Session()
            self.console = Console(s, os.path.join(HOME_OUT, "gui"), allow_movie=False)
            self.ui(self._badge, "")
            self.ui(self.say, "✓ 相机会话已连接（常驻 PTP，内存取帧实时取景）")
            self._refresh_status()
            return True
        except Exception as e:
            self.console = None
            self.ui(self._badge, "相机未连接/被占用")
            self.ui(self.say, f"✗ 打不开相机：{str(e)[:200]}")
            return False

    def _release_session(self, then=None):
        c = self.console
        self.console = None
        if c is not None:
            try:
                with c.lock:
                    c.s.close()
            except Exception:
                pass
            self.ui(self.say, "相机已释放（给终端任务用）；跑完点「重连相机」")
        if then:
            self._spawn_terminal(then[0], then[1])

    def _refresh_status(self):
        c = self.console
        if c is None:
            return
        try:
            st = c.status()  # Console.status() 自己拿锁（threading.Lock 不可重入，外面不能再套）
            self._last_status_ts = time.time()
            self.ui(self._show_status, st)
        except Exception as e:
            self.ui(self.say, f"⚠ 读状态失败：{str(e)[:160]}")
            if "Timeout" in str(e) or "I/O" in str(e):
                self._release_session()

    def _show_status(self, st: dict):
        self.lbl["model"].configure(text=st.get("cameramodel", "–"))
        self.lbl["mode"].configure(text=st.get("autoexposuremode", "–"))
        self.lbl["aperture"].configure(text="f/" + str(st.get("aperture", "–")))
        self.lbl["iso"].configure(text="ISO " + str(st.get("iso", "–")))
        self.lbl["shutter"].configure(text=str(st.get("shutterspeed", "–")))
        self.lbl["battery"].configure(text="电 " + str(st.get("batterylevel", "–")))
        self.lbl["lens"].configure(text=st.get("lensname", ""))
        self._badge("")
        for name, (cb, v) in self.vars.items():
            vals = st.get("choices_" + name) or []
            if vals and list(cb["values"]) != list(vals):
                cb["values"] = vals
            cur = str(st.get(name, ""))
            if cur and (not v.get() or not vals or cur in vals):
                v.set(cur)

    def _badge(self, text):
        self.lbl["badge"].configure(text=text)

    # ---------------- 取景（worker 线程：抓帧→解码→缩放；主线程只负责贴图） ----------------
    def _do_live(self):
        c = self.console
        try:
            with c.lock:
                data = c.s.grab(zoom=c.zoom)  # 内存取帧，不落盘（落盘那路只有 2-4fps）
        except Exception as e:
            self.ui(self.say, f"⚠ 取景失败：{str(e)[:160]}")
            time.sleep(1.5)
            return
        t_grab = time.time()
        self._frame_n += 1
        try:
            im = Image.open(io.BytesIO(data))
            im.load()
            im = im.convert("RGB")
            tw, th = self._disp_size
            if im.size[0] > tw or im.size[1] > th:
                im.thumbnail((tw, th), Image.BILINEAR)
        except Exception:
            return
        if self._frame_n % 6 == 0 or self._last_sharp is None:
            try:
                self._last_sharp = round(sharp_of(im), 1)
            except Exception:
                pass
        self._latest = {"im": im, "seq": self._frame_n, "sharp": self._last_sharp, "t": t_grab, "zoom": c.zoom}
        self._ft.append(t_grab)
        if t_grab - self._last_status_ts > 2.0:  # 状态条 2 秒刷一次，别占取景时间
            self._last_status_ts = t_grab
            self._refresh_status()

    def _on_canvas_resize(self, e):
        self._disp_size = (max(e.width - 4, 200), max(e.height - 4, 160))

    def _draw_latest(self):
        """主线程：有新帧才贴（ImageTk.PhotoImage 必须在主线程建）。"""
        lat = self._latest
        if lat is None or lat["seq"] == self._shown_seq or Image is None or ImageTk is None:
            return
        self._shown_seq = lat["seq"]
        im = lat["im"]
        try:
            self._photo = ImageTk.PhotoImage(im)
        except Exception:
            return
        self.canvas.configure(image=self._photo, text="")
        if lat.get("sharp") is not None and lat["sharp"] != self._drawn_sharp:
            self._drawn_sharp = lat["sharp"]
            self.lbl["sharp"].configure(text=f"清晰度 {lat['sharp']}")
        ft = list(self._ft)
        fps = (len(ft) - 1) / (ft[-1] - ft[0]) if len(ft) >= 2 and ft[-1] > ft[0] else 0.0
        lag = (time.time() - lat["t"]) * 1000
        z = lat.get("zoom", 0)
        self.lbl["live_info"].configure(
            text=f"{'全幅' if z == 0 else str(z) + 'x'} · {im.size[0]}x{im.size[1]} · 帧率 {fps:.1f} fps · 延迟 {lag:.0f} ms")

    def _zoom_step(self, d):
        lv = list(ZOOM_LEVELS)
        i = lv.index(self.zoom) if self.zoom in lv else 0
        self.set_zoom(lv[min(max(i + d, 0), len(lv) - 1)])

    def _set_fullscreen(self, on):
        try:
            self.root.attributes("-fullscreen", bool(on))
        except Exception:
            pass

    def _toggle_fullscreen(self):
        try:
            self._set_fullscreen(not bool(self.root.attributes("-fullscreen")))
        except Exception:
            pass

    def _toggle_panel(self):
        if self.right_panel.winfo_ismapped():
            self.right_panel.pack_forget()
        else:
            self.right_panel.pack(side="right", fill="y", padx=(0, 10), pady=8)

    def _run_cli(self, args, timeout=600):
        t0 = time.time()
        try:
            p = subprocess.run(FN + args, capture_output=True, text=True, timeout=timeout)
            out = (p.stdout or "") + (p.stderr or "")
            rc = p.returncode
        except Exception as e:
            rc, out = 1, str(e)
        block = f"$ fengniao {' '.join(args)}  ({time.time() - t0:.1f}s)\n{out.strip()}"
        self.ui(self.say, block + ("\n✗ 失败" if rc else ""))

    # ---------------- 按钮动作（主线程） ----------------
    def _need_session(self) -> bool:
        if self.console is None:
            self.say("✗ 相机会话没连上：等几秒或点「重连相机」（别被别的程序占着相机）")
            return False
        return True

    def set_zoom(self, lvl):
        if not self._need_session():
            return
        c = self.console
        self.zoom = lvl

        def go():
            c.set_zoom(lvl)
            self.ui(self.say, f"放大 → {'全幅' if lvl == 0 else str(lvl) + 'x'}")
        self._enqueue("call", fn=go)

    def shoot(self):
        if not self._need_session():
            return
        c = self.console

        def go():
            for attempt in range(2):
                try:
                    p = c.shoot()
                    break
                except Exception:
                    if attempt == 1:
                        raise
                    time.sleep(0.8)
            self.ui(self.say, f"✓ 已拍：{p}")
            self._refresh_status()
        self._enqueue("call", fn=go)

    def shoot_burst(self):
        if not self._need_session():
            return
        n = simpledialog.askinteger("连拍", "拍几张？", initialvalue=3, minvalue=1, maxvalue=99, parent=self.root)
        if not n:
            return
        iv = simpledialog.askfloat("连拍", "间隔秒？", initialvalue=1, minvalue=0, maxvalue=60, parent=self.root) or 0
        c = self.console

        def go():
            for i in range(n):
                p = c.shoot()
                self.ui(self.say, f"✓ 第 {i + 1}/{n} 张：{p}")
                if i + 1 < n:
                    time.sleep(iv)
            self._refresh_status()
        self._enqueue("call", fn=go)

    def auto_quality(self):
        if not self._need_session():
            return
        target = simpledialog.askfloat("画质优先测光", "目标中位亮度 (0-1)", initialvalue=0.45,
                                       minvalue=0.05, maxvalue=0.95, parent=self.root)
        if target is None:
            return
        iters = simpledialog.askinteger("画质优先测光", "最多几轮？", initialvalue=5, minvalue=1, maxvalue=9,
                                        parent=self.root) or 5
        self._do_auto(target, iters, quality=True)

    def auto_plain(self):
        if not self._need_session():
            return
        target = simpledialog.askfloat("自动测光", "目标中位亮度 (0-1)", initialvalue=0.45,
                                       minvalue=0.05, maxvalue=0.95, parent=self.root)
        if target is None:
            return
        self._do_auto(target, 5, quality=False)

    def _do_auto(self, target, iters, quality):
        c = self.console
        cam = SessionCamera(c.s)

        def go():
            def log(msg):
                self.ui(self.say, str(msg))
            self.ui(self.say, f"开始测光（{'画质优先' if quality else '普通'}，目标 {target}，最多 {iters} 轮）…")
            with c.lock:
                r = exposure_mod.auto_expose(cam, target=target, iters=iters, log=log,
                                             keep_dir=os.path.join(HOME_OUT, "auto"), quality=quality,
                                             max_iso=800)
            self.ui(self.say, f"测光完成，成片：{r.get('file')}")
            self._refresh_status()
        self._enqueue("call", fn=go)

    def compose(self):
        if not self._need_session():
            return
        c = self.console

        def go():
            data = c.preview_bytes()  # 内部已拿锁
            p = os.path.join(self.tmpdir, "compose.jpg")
            with open(p, "wb") as fh:
                fh.write(data)
            r = compose_mod.score(p)
            self.ui(self.say, compose_mod.format_report(r))
        self._enqueue("call", fn=go)

    def apply_params(self):
        if not self._need_session():
            return
        c = self.console
        pairs = [(n, v.get().strip()) for n, (cb, v) in self.vars.items() if v.get().strip()]

        def go():
            for name, val in pairs:
                try:
                    now = c.set_param(name, val)
                    self.ui(self.say, f"✓ {name} = {now}")
                except Exception as e:
                    self.ui(self.say, f"✗ {name} = {val} 失败：{e}")
            self._refresh_status()
        self._enqueue("call", fn=go)

    def apply_preset(self):
        if not self._need_session():
            return
        name = self.preset_var.get().strip()
        if not name:
            return
        c = self.console
        cam = SessionCamera(c.s)

        def go():
            def log(msg):
                self.ui(self.say, str(msg))
            try:
                with c.lock:
                    presets_mod.apply_preset(cam, name, log=log)
            except Exception as e:
                self.ui(self.say, f"✗ 预设 {name} 失败：{e}")
            self._refresh_status()
        self._enqueue("call", fn=go)

    def save_preview(self):
        if not self._need_session():
            return
        c = self.console
        os.makedirs(HOME_OUT, exist_ok=True)
        out = os.path.join(HOME_OUT, "preview_" + time.strftime("%Y%m%d_%H%M%S") + ".jpg")

        def go():
            with c.lock:
                c.s.preview(out, zoom=self.zoom)
            self.ui(self.say, f"✓ 存好了：{out}")
        self._enqueue("call", fn=go)

    def analyze(self):
        p = filedialog.askopenfilename(title="选一张照片", initialdir=HOME_OUT,
                                       filetypes=[("图片", "*.jpg *.jpeg *.png"), ("所有", "*")], parent=self.root)
        if p:
            self._enqueue("cli", args=["analyze", p])

    def make_video(self):
        d = filedialog.askdirectory(title="选帧目录", initialdir=HOME_OUT, parent=self.root)
        if not d:
            return
        kind = messagebox.askquestion("出片", "要不要做成 GIF？（选否 = 视频 mp4）", parent=self.root)
        fps = simpledialog.askstring("出片", "fps（留空用默认 25/12）", parent=self.root) or ""
        args = ["gif" if kind == "yes" else "video", d]
        if fps.strip():
            args += ["--fps", fps.strip()]
        self._enqueue("cli", args=args)

    def stack(self):
        d = filedialog.askdirectory(title="选照片目录", initialdir=HOME_OUT, parent=self.root)
        if not d:
            return
        m = simpledialog.askstring("堆栈", "类型：trails=星轨 / stars=星空降噪 / deflicker=去闪烁",
                                   initialvalue="trails", parent=self.root)
        if m:
            self._enqueue("cli", args=["stack", m.strip(), d])

    def doctor(self):
        self._enqueue("cli", args=["doctor"])

    # ---- 需要独占相机的：释放 GUI 会话 → 开终端窗口跑 ----
    def _terminal_job(self, args, what):
        script = " ".join("'%s'" % a.replace("'", "'\\''") for a in FN + args)
        self._enqueue("release", then=(script, what))

    def bulb(self):
        s = simpledialog.askstring("BULB", "曝光秒数（如 30、2.5）：", parent=self.root)
        if s:
            self._terminal_job(["bulb", s.strip()], f"BULB {s.strip()}s")

    def timelapse(self):
        iv = simpledialog.askfloat("延时摄影", "间隔秒？", initialvalue=10, minvalue=0.5, maxvalue=3600, parent=self.root)
        if iv is None:
            return
        n = simpledialog.askstring("延时摄影", "拍多少张？（留空 = 一直拍，终端里 Ctrl-C 停）", parent=self.root)
        name = "timelapse_" + time.strftime("%Y%m%d_%H%M%S")
        args = ["timelapse", str(iv)]
        if n and n.strip().isdigit():
            args.append(n.strip())
        args += ["--out", os.path.join(HOME_OUT, name)]
        self._terminal_job(args, f"延时摄影 → {name}")

    def focus_assist(self):
        lvl = simpledialog.askinteger("对焦辅助", "放大倍数（5 或 10）", initialvalue=5, minvalue=5, maxvalue=10,
                                      parent=self.root) or 5
        secs = simpledialog.askinteger("对焦辅助", "持续秒数", initialvalue=20, minvalue=3, maxvalue=300,
                                       parent=self.root) or 20
        self._terminal_job(["focus", "--level", str(lvl), "--seconds", str(secs)], "对焦辅助")

    def smoke(self):
        script = " ".join("'%s'" % a.replace("'", "'\\''")
                          for a in [PY, os.path.join(PROJ, "tests", "live_smoke.py"), "--out",
                                    os.path.join(HOME_OUT, "smoke_" + time.strftime("%Y%m%d_%H%M%S"))])
        self._enqueue("release", then=(script, "真机冒烟检查"))

    def open_web(self):
        self._terminal_job(["web", "--lan", "--no-movie", "--port", "8001"],
                           "网页控制台 http://127.0.0.1:8001 （终端里有 PIN 和二维码）")

    def open_menu(self):
        menu = os.path.join(PROJ, "scripts", "fengniao_menu.sh")
        if os.path.exists(menu):
            script = "bash '%s'" % menu.replace("'", "'\\''")
            self._enqueue("release", then=(script, "终端菜单"))
        else:
            self.say("✗ 找不到 scripts/fengniao_menu.sh")

    def _spawn_terminal(self, script: str, what: str):
        try:
            subprocess.run(["/usr/bin/osascript", "-e",
                            'tell application "Terminal" to do script "%s"' % script.replace('"', '\\"'),
                            "-e", 'tell application "Terminal" to activate'], check=False, timeout=10)
            self.say(f"已在终端窗口启动：{what}")
        except Exception as e:
            self.say(f"✗ 开终端失败：{e}")

    # ---------------- 主循环 ----------------
    def _pump(self):
        self._ticks = getattr(self, "_ticks", 0) + 1
        if self._closing:
            return
        for _ in range(50):  # 每轮最多处理 50 个 UI 回调，别把主循环堵死
            try:
                fn, a = self._ui_q.get_nowait()
            except queue.Empty:
                break
            try:
                fn(*a)
            except Exception as e:
                try:
                    self.say(f"✗ UI 回调出错：{e}")
                except Exception:
                    pass
        try:
            self._draw_latest()
        except Exception as e:
            if not getattr(self, "_draw_err", None):
                self._draw_err = True
                self.say(f"✗ 贴图出错：{type(e).__name__}: {e}")
        self.root.after(12, self._pump)

    def on_close(self):
        self._closing = True
        self.live_on = False
        try:
            if self.console is not None:
                with self.console.lock:
                    self.console.s.close()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass


def _become_foreground_app(root):
    """让 python 进程像个真 app 一样到前台，并关掉 App Nap（后台计时器限流会让取景看着像卡住）。"""
    try:
        from AppKit import NSApplication
        ns = NSApplication.sharedApplication()
        ns.setActivationPolicy_(0)  # NSApplicationActivationPolicyRegular
        ns.activateIgnoringOtherApps_(True)
    except Exception:
        pass
    try:
        root.lift()
        root.focus_force()
        root.attributes("-topmost", True)
        root.after(400, lambda: root.attributes("-topmost", False))
    except Exception:
        pass


def main():
    root = tk.Tk()
    try:
        root.tk.call("tk", "scaling", 1.4)
    except Exception:
        pass
    _become_foreground_app(root)
    app = App(root)
    try:  # 持有这个 token，macOS 就不会对窗口做 App Nap 限流
        from Foundation import NSProcessInfo
        app._nap_token = NSProcessInfo.processInfo().beginActivityWithOptions_reason_(
            0x00FFFFFF | 0x00100000, "fengniao camera live view")
    except Exception:
        pass
    try:
        signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(SystemExit(0)))
    except Exception:
        pass
    test_s = os.environ.get("FENGNIAO_GUI_TEST")
    if test_s:
        try:
            secs = float(test_s)
        except ValueError:
            secs = 8.0

        def shoot_test():
            app.shoot()

        def done():
            ok = app._frame_n > 0
            print("GUI_SMOKE", "OK" if ok else "NO_LIVE_FRAMES", "frames=", app._frame_n,
                  "shown=", app._shown_seq, "ticks=", getattr(app, "_ticks", 0),
                  "qlen=", app._ui_q.qsize(), "latest=", bool(app._latest),
                  "sharp=", app.lbl["sharp"].cget("text"), "info=", app.lbl["live_info"].cget("text"),
                  "model=", app.lbl["model"].cget("text"))
            print("LOG_TAIL:", app.log.get("end-5l", "end").strip()[-400:])
            sys.stdout.flush()
            app.on_close()
        root.after(3000, shoot_test)
        root.after(int(secs * 1000), done)
    try:
        root.mainloop()
    finally:
        if not app._closing:
            app.on_close()


if __name__ == "__main__":
    main()
