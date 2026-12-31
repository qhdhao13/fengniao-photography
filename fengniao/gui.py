#!/usr/bin/env python3
"""风鸟摄影智能体 · 5D2 机背仿真图形界面（Tkinter + 常驻 python-gphoto2 会话）。

窗口就是一台 EOS 5D Mark II 的机背：左边 4:3 液晶屏，右边机背按键。按键都能用：

  MENU    菜单（拍摄 / 回放 / 风鸟 / 设置 四个页签）
  INFO.   取景叠层：全显 → 精简 → 关（回放里是信息条开关）
  ▶       回放最近的照片（再按回实时取景）
  🗑       回放里删当前照片（先问一句）；菜单里也能删最新一张
  🔍      放大：全幅 → 5x → 10x（回放里也是放大）
  SET     确认 / 进入编辑；动作项直接执行
  转盘    菜单：移动；编辑：改值；实时取景：光圈 ±1 档；回放：翻页
  主转盘  实时取景：快门 ±1 档；菜单：翻页签；编辑：改值
  快门    拍一张（空格键同）

渲染全在 fengniao/panel5d2.py（纯 PIL：机背底图 / 取景叠层 / 菜单 / 回放 / LCD 质感）；
本文件只管事件、状态机、相机会话和线程。

启动：python3 fengniao/gui.py；冒烟：FENGNIAO_GUI_TEST=8 python3 fengniao/gui.py
"""
from __future__ import annotations

import io
import os
import queue
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque

import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

try:
    from PIL import Image, ImageTk
except Exception:  # pragma: no cover
    Image = None

HOME_OUT = os.path.expanduser("~/Pictures/风鸟摄影")
OUTDIR = os.path.join(HOME_OUT, "gui")          # Console.shoot() 存这里（和网页控制台一致）
BG = "#0b0c0d"
SIDEBAR_W = 420                                  # 右侧「风鸟 AI」对话栏宽度（pixel）
GUI_PY = os.environ.get("FENGNIAO_GUI_PY") or os.path.expanduser("~/.hermes/venvs/fengniao-gui/bin/python")  # 装了 Tk≥8.6 的 venv


def sharp_of(im) -> float:
    """拉普拉斯方差（越大越清晰）：在内存 PIL 图上算，只取中心 1/2 区。"""
    import numpy as np
    a = np.asarray(im.convert("L"), dtype=float)
    h, w = a.shape
    c = a[h // 4: 3 * h // 4, w // 4: 3 * w // 4]
    lap = c[:-2, 1:-1] + c[2:, 1:-1] + c[1:-1, :-2] + c[1:-1, 2:] - 4 * c[1:-1, 1:-1]
    return float(lap.var())


def shot_sort_key(name: str, mtime: float = 0.0) -> str:
    """回放排序键：优先文件名里的时间（shot_20261231_154936）。

    坑：5D2 回传的文件 mtime 会被机身时钟带成 2000-01-01（机身没对时的话），
    按 mtime 排序会把刚拍的照片排到最后 → 回放看到的是旧照片。
    """
    m = re.search(r"(20\d{6})_(\d{6})", name)
    if m:
        return m.group(1) + m.group(2)
    try:
        return time.strftime("%Y%m%d%H%M%S", time.localtime(mtime or 0))
    except Exception:
        return ""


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

from fengniao import panel5d2 as p5
from fengniao import ai as ai_mod
from fengniao import compose as compose_mod
from fengniao import exposure as exposure_mod
from fengniao import presets as presets_mod
from fengniao.eosrpc import ZOOM_LEVELS, Session
from fengniao.gphoto import ConfigValue
from fengniao.webapp import Console

PRESET_NAMES = ("bird", "moon", "stars", "snow", "portrait", "traffic")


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
        root.title("风鸟摄影智能体 · EOS 5D Mark II")
        try:
            sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        except Exception:
            sw, sh = 1920, 1080
        win_w = max(1100, min(1640, sw - 40))
        win_h = max(640, min(860, sh - 90))
        root.geometry(f"{win_w}x{win_h}")
        root.minsize(1080, 640)
        root.configure(bg=BG)
        self.jobs: queue.Queue = queue.Queue()
        self._ui_q: queue.Queue = queue.Queue()   # Tk 不是线程安全：worker 只往这里塞，主线程 _pump 执行
        self.live_on = True
        self.console = None
        self.tmpdir = tempfile.mkdtemp(prefix="fengniao_gui_")
        self._closing = False
        self._seq = 0
        self._grab_n = 0
        self._latest = None
        self._shown_seq = 0
        self._last_render = 0.0
        self._last_status_ts = 0.0
        self._ft: deque = deque(maxlen=60)
        self._last_sharp = None
        self._extra = {"sharp": None, "fps": 0.0, "lag_ms": 0}
        self.status: dict = {}
        self._files_cache = ([], 0.0)

        # 界面状态（UI 线程改，worker 只读 self.snap 快照）
        self.mode = "live"                 # live | menu | play
        self.info_level = 0                # 0 全显 / 1 精简 / 2 关
        self.grid = False
        self.lcd_filter = True             # 5D2 LCD 质感（可关）
        self.chrome = True                 # False = 仅液晶（F9）
        self.zoom = 0
        self.menu = {"page": 0, "sel": 0, "edit": False, "pending": None, "scroll": 0}
        self.play = {"files": [], "index": 0, "info": 0, "im": None, "name": "", "exif": {}}
        self.pages: list = []
        self.snap: dict = {}
        self._dirty = True
        self._press = None
        self._draw_n = 0
        self._draw_t = 0.0
        self._grab_t = 0.0
        self._rend_t = 0.0

        # 窗口布局（设计坐标 → 窗口坐标）
        self._win_px = (1160, 812)
        self._chrome_base = None
        self._chrome_px = None
        self._s, self._ox, self._oy = 1.0, 0.0, 0.0
        self._screen_origin = (0, 0)
        self._screen_px = (672, 504)
        self._bg_photo = None
        self._lcd_photo = None

        self._log_lines: deque = deque(maxlen=400)
        self._log_win = None
        self._log_text = None

        # AI 对话 / 最近成片 / 图像确认
        self.last_shot = None            # {"path": str, "metrics": {...}, "ts": float}
        self.review = None               # 拍完在液晶上"图像确认"：{"im": PIL, "until": ts, "name": ...}
        self._review_im = None
        self._thumb_photo = None
        self.chat_lines: deque = deque(maxlen=200)
        self._ai_cfg = None

        self._build_ui()
        self._rebuild_pages()
        self._publish_snap()
        threading.Thread(target=self._worker, daemon=True).start()
        self.root.after(150, self._pump)
        root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ================================================================ UI 骨架
    def _build_ui(self):
        r = self.root
        self.main = tk.Frame(r, bg=BG)
        self.main.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(self.main, bg=BG, highlightthickness=0, bd=0)
        self.canvas.pack(side="left", fill="both", expand=True)
        self._bg_item = self.canvas.create_image(0, 0, anchor="nw")
        self._lcd_item = self.canvas.create_image(0, 0, anchor="nw")
        self.canvas.bind("<Configure>", self._on_configure)
        self.canvas.bind("<Button-1>", self._on_press)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<MouseWheel>", self._on_wheel)

        def key(fn):
            # 在输入框里打字时不要让快捷键抢键（空格/回车/方向键/M/I/P 都是输入要用到的）
            def h(e):
                try:
                    if self.root.focus_get() is getattr(self, "entry", None):
                        return None
                except Exception:
                    pass
                fn()
                return None
            return h

        r.bind("<space>", key(lambda: self._press_action("shutter")))
        r.bind("<Key-m>", key(self.toggle_menu))
        r.bind("<Key-i>", key(self.cycle_info))
        r.bind("<Key-p>", key(self.toggle_play))
        r.bind("<Return>", key(lambda: self._press_action("set")))
        r.bind("<Left>", key(lambda: self._rotate(-1)))
        r.bind("<Right>", key(lambda: self._rotate(1)))
        r.bind("<Up>", key(lambda: self._rotate(-1)))
        r.bind("<Down>", key(lambda: self._rotate(1)))
        r.bind("<plus>", key(self.cycle_zoom))
        r.bind("<equal>", key(self.cycle_zoom))
        r.bind("<minus>", key(lambda: self.cycle_zoom(-1)))
        r.bind("<Key-0>", key(lambda: self.set_zoom(0)))
        r.bind("<F11>", lambda e: self._set_fullscreen(not self._is_fs()))
        r.bind("<Escape>", lambda e: self._set_fullscreen(False))
        r.bind("<F9>", lambda e: self.toggle_chrome())
        self._build_sidebar(self.main)
        self.say("就绪：窗口是 5D2 机背。MENU 菜单 · INFO. 显示 · ▶ 回放 · 🔍 放大 · 转盘 光圈 · 主转盘 快门 · 空格 拍")

    # ================================================================ 右侧「风鸟 AI」栏
    def _flat_btn(self, parent, text, cmd, bg="#22262b", fg="#cfd5db", font=("Hiragino Sans GB", 12), padx=8, pady=4):
        """macOS 上 tk.Button 会套原生样式（白底），机背风格的小按钮用 Label + 点击绑。"""
        b = tk.Label(parent, text=text, bg=bg, fg=fg, font=font, padx=padx, pady=pady, cursor="hand2")
        b.bind("<Button-1>", lambda e: cmd())
        b.bind("<Enter>", lambda e: b.configure(bg="#2f353c"))
        b.bind("<Leave>", lambda e: b.configure(bg=bg))
        return b

    def _build_sidebar(self, parent):
        side = tk.Frame(parent, bg="#111316", width=SIDEBAR_W, highlightbackground="#24282d", highlightthickness=1)
        side.pack(side="right", fill="y")
        side.pack_propagate(False)
        self.side = side
        head = tk.Frame(side, bg="#111316")
        head.pack(fill="x", padx=12, pady=(10, 2))
        tk.Label(head, text="风鸟 AI", bg="#111316", fg="#e8edf2",
                 font=("Hiragino Sans GB", 16, "bold")).pack(side="left")
        self._ai_cfg = ai_mod.load_llm_config()
        self._flat_btn(head, "设置", self._open_ai_settings, font=("Hiragino Sans GB", 11),
                       padx=6, pady=2).pack(side="right")
        self.lbl_brain = tk.Label(head, text=ai_mod.llm_brain_name(self._ai_cfg), bg="#111316", fg="#7c838b",
                                  font=("Hiragino Sans GB", 11))
        self.lbl_brain.pack(side="right", padx=(0, 6))
        self.lbl_conn = tk.Label(side, text="相机：连接中…", bg="#111316", fg="#98a2b3", anchor="w",
                                 font=("Hiragino Sans GB", 11))
        self.lbl_conn.pack(fill="x", padx=12)

        tk.Label(side, text="最近拍摄", bg="#111316", fg="#7c838b", font=("Hiragino Sans GB", 11),
                 anchor="w").pack(fill="x", padx=12, pady=(8, 2))
        self.thumb = tk.Label(side, bg="#08090b", fg="#5d6268", text="还没有照片", height=5,
                              font=("Hiragino Sans GB", 11), cursor="hand2")
        self.thumb.pack(padx=12, pady=(0, 2))
        self.thumb.bind("<Button-1>", lambda e: self.enter_play())
        self.lbl_thumb = tk.Label(side, text="", bg="#111316", fg="#7c838b", anchor="w",
                                  font=("Hiragino Sans GB", 10))
        self.lbl_thumb.pack(fill="x", padx=12)

        # 输入框和快捷词先 pack 到底部（side="bottom"），最后再 pack 会话区去撑满中间：
        # 否则会话区（Text 默认 24 行）会把后面 pack 的输入框挤成 1 像素高（就是"对话窗不见了"）
        chips = tk.Frame(side, bg="#111316")
        chips.pack(side="bottom", fill="x", padx=10, pady=(0, 10))
        for label in ("亮一点", "太亮了", "有点糊", "重拍", "满意"):
            self._flat_btn(chips, label, lambda t=label: self.ai_submit(t),
                           font=("Hiragino Sans GB", 11), padx=5, pady=3).pack(side="left", padx=2)

        row = tk.Frame(side, bg="#111316")
        row.pack(side="bottom", fill="x", padx=10, pady=(0, 4))
        self.entry = tk.Entry(row, bg="#1b1f24", fg="#e8edf2", insertbackground="#ffffff", relief="flat",
                              font=("Hiragino Sans GB", 13))
        self.entry.pack(side="left", fill="x", expand=True, ipady=6)
        self.entry.bind("<Return>", self._on_entry_return)
        self._flat_btn(row, "发送", self.ai_submit, bg="#2b6cb0", fg="#ffffff").pack(side="left", padx=(6, 0), ipady=4)

        self.chat = tk.Text(side, bg="#0c0d0f", fg="#d6dbe1", relief="flat", wrap="word", state="disabled",
                            font=("Hiragino Sans GB", 13), padx=10, pady=8, insertbackground="#ffffff",
                            spacing1=2, spacing3=6, highlightthickness=1, highlightbackground="#1c2024",
                            height=6, takefocus=0)
        self.chat.pack(side="top", fill="both", expand=True, padx=10, pady=(8, 4))
        self.chat.bind("<Button-1>", lambda e: "break")
        self.chat.tag_configure("you", foreground="#8fc1f0")
        self.chat.tag_configure("ai", foreground="#d6dbe1")
        self.chat.tag_configure("sys", foreground="#7c838b")

        self._chat_add("sys", "可以打字，也可以点下面的快捷词。例：这张有点暗 / 有点糊 / 调整参数再拍… / 满意了")
        self._update_thumb()

    # ---------------- AI 智能体 / 模型 设置 ----------------
    def _ai_refresh_brain(self):
        try:
            self._ai_cfg = ai_mod.load_llm_config()
            self.lbl_brain.configure(text=ai_mod.llm_brain_name(self._ai_cfg))
        except Exception:
            pass

    def _open_ai_settings(self):
        win = getattr(self, "_ai_win", None)
        try:
            if win is not None and win.winfo_exists():
                win.lift()
                return
        except Exception:
            pass
        win = tk.Toplevel(self.root)
        win.title("风鸟 AI · 智能体与模型")
        win.geometry("720x660")
        win.configure(bg="#111316")
        self._ai_win = win
        self._ai_cfg_edit = ai_mod.load_agents_config()
        try:
            win.protocol("WM_DELETE_WINDOW", self._ai_close_win)
        except Exception:
            pass

        left = tk.Frame(win, bg="#111316")
        left.pack(side="left", fill="y", padx=(12, 6), pady=12)
        tk.Label(left, text="智能体（agent）", bg="#111316", fg="#7c838b",
                 font=("Hiragino Sans GB", 11)).pack(anchor="w")
        lb = tk.Listbox(left, width=20, height=18, bg="#0c0d0f", fg="#d6dbe1", selectbackground="#2b6cb0",
                        selectforeground="#ffffff", relief="flat", highlightthickness=0,
                        font=("Hiragino Sans GB", 12), activestyle="none", exportselection=False)
        lb.pack(fill="y", expand=True, pady=(4, 6))
        self._ai_lb = lb
        row = tk.Frame(left, bg="#111316")
        row.pack(fill="x")
        self._flat_btn(row, "新建", self._ai_new_agent, font=("Hiragino Sans GB", 11)).pack(side="left")
        self._flat_btn(row, "删除", self._ai_del_agent, font=("Hiragino Sans GB", 11)).pack(side="left", padx=4)
        tk.Label(left, text="★ = 当前正在用", bg="#111316", fg="#5d6268",
                 font=("Hiragino Sans GB", 10)).pack(anchor="w", pady=(6, 0))

        right = tk.Frame(win, bg="#111316")
        right.pack(side="left", fill="both", expand=True, padx=(6, 12), pady=12)

        def add_label(txt):
            tk.Label(right, text=txt, bg="#111316", fg="#98a2b3", font=("Hiragino Sans GB", 11),
                     anchor="w", justify="left", wraplength=440).pack(fill="x", pady=(8, 2))

        add_label("名字")
        e_name = tk.Entry(right, bg="#1b1f24", fg="#e8edf2", insertbackground="#ffffff", relief="flat",
                          font=("Hiragino Sans GB", 12))
        e_name.pack(fill="x", ipady=4)
        add_label("类型（这个智能体用哪个大脑）")
        cb_prov = ttk.Combobox(right, state="readonly", font=("Hiragino Sans GB", 12),
                               values=[ai_mod.PROVIDER_LABELS[p] for p in ai_mod.PROVIDERS])
        cb_prov.pack(fill="x")
        add_label("模型（ollama：qwen2.5:7b / qwen3:14b…；deepseek：deepseek-chat；openai 兼容：接口上的模型名）")
        rowm = tk.Frame(right, bg="#111316")
        rowm.pack(fill="x")
        cb_model = ttk.Combobox(rowm, font=("Hiragino Sans GB", 12))
        cb_model.pack(side="left", fill="x", expand=True)
        self._flat_btn(rowm, "列出本机 ollama 模型", self._ai_list_models,
                       font=("Hiragino Sans GB", 11), padx=6, pady=2).pack(side="left", padx=(6, 0))
        add_label("接口地址 Base URL（ollama 留空 = http://127.0.0.1:11434；deepseek 留空 = 官方；openai 兼容写到 /v1）")
        e_base = tk.Entry(right, bg="#1b1f24", fg="#e8edf2", insertbackground="#ffffff", relief="flat",
                          font=("Hiragino Sans GB", 12))
        e_base.pack(fill="x", ipady=4)
        add_label("API Key（本机 ollama 不用填；存在 ~/.config/fengniao/ai.json，文件权限 600）")
        e_key = tk.Entry(right, bg="#1b1f24", fg="#e8edf2", insertbackground="#ffffff", relief="flat", show="●",
                         font=("Hiragino Sans GB", 12))
        e_key.pack(fill="x", ipady=4)
        add_label("人格 / 额外系统提示（可选。例：只关心曝光；说话简短）")
        t_per = tk.Text(right, height=3, bg="#1b1f24", fg="#e8edf2", insertbackground="#ffffff", relief="flat",
                        font=("Hiragino Sans GB", 12), wrap="word")
        t_per.pack(fill="x")

        brow = tk.Frame(right, bg="#111316")
        brow.pack(fill="x", pady=(12, 4))
        self._flat_btn(brow, "保存", self._ai_save_agent, bg="#2b6cb0", fg="#ffffff",
                       font=("Hiragino Sans GB", 12)).pack(side="left", padx=(0, 6), ipady=3)
        self._flat_btn(brow, "保存并设为当前", self._ai_set_active, bg="#2f855a", fg="#ffffff",
                       font=("Hiragino Sans GB", 12)).pack(side="left", padx=(0, 6), ipady=3)
        self._flat_btn(brow, "测试连接", self._ai_test_agent,
                       font=("Hiragino Sans GB", 12)).pack(side="left", padx=(0, 6), ipady=3)
        self._flat_btn(brow, "关闭", self._ai_close_win, font=("Hiragino Sans GB", 12)).pack(side="left", ipady=3)
        lbl_res = tk.Label(right, text="", bg="#111316", fg="#7c838b", font=("Hiragino Sans GB", 11),
                           anchor="w", justify="left", wraplength=440)
        lbl_res.pack(fill="x", pady=(8, 0))
        self._ai_fields = {"name": e_name, "prov": cb_prov, "model": cb_model, "base": e_base,
                           "key": e_key, "persona": t_per}
        self._ai_res = lbl_res
        lb.bind("<<ListboxSelect>>", lambda e: self._ai_on_select())
        self._ai_refresh_list(select_id=self._ai_cfg_edit["active_agent"])

    def _ai_close_win(self):
        try:
            self._ai_win.destroy()
        except Exception:
            pass
        self._ai_win = None

    def _ai_refresh_list(self, select_id=None):
        cfg = self._ai_cfg_edit
        lb = self._ai_lb
        lb.delete(0, "end")
        self._ai_ids = []
        for a in cfg["agents"]:
            star = "★ " if a["id"] == cfg["active_agent"] else "    "
            lb.insert("end", star + a["name"])
            self._ai_ids.append(a["id"])
        idx = self._ai_ids.index(select_id) if select_id in self._ai_ids else 0
        lb.selection_clear(0, "end")
        lb.selection_set(idx)
        lb.see(idx)
        self._ai_load_agent(self._ai_ids[idx])

    def _ai_on_select(self):
        sel = self._ai_lb.curselection()
        if sel and sel[0] < len(self._ai_ids):
            self._ai_load_agent(self._ai_ids[sel[0]])

    def _ai_load_agent(self, agent_id):
        a = next((x for x in self._ai_cfg_edit["agents"] if x["id"] == agent_id), None)
        if not a:
            return
        self._ai_cur_id = agent_id
        f = self._ai_fields
        for key, name in (("name", "name"), ("model", "model"), ("base", "base_url"), ("key", "api_key")):
            w = f[key]
            w.delete(0, "end")
            w.insert(0, a.get(name, ""))
        f["prov"].set(ai_mod.PROVIDER_LABELS.get(a.get("provider", "auto"), ai_mod.PROVIDER_LABELS["auto"]))
        f["persona"].delete("1.0", "end")
        f["persona"].insert("1.0", a.get("persona", ""))
        active = "● 当前正在用这个智能体" if agent_id == self._ai_cfg_edit["active_agent"] else ""
        self._ai_res.configure(text=active)

    def _ai_agent_from_form(self):
        f = self._ai_fields
        label = f["prov"].get()
        prov = "auto"
        for code, lab in ai_mod.PROVIDER_LABELS.items():
            if lab == label:
                prov = code
                break
        return {"id": getattr(self, "_ai_cur_id", "agent"), "name": f["name"].get().strip() or "未命名",
                "provider": prov, "model": f["model"].get().strip(), "base_url": f["base"].get().strip(),
                "api_key": f["key"].get().strip(), "persona": f["persona"].get("1.0", "end").strip()}

    def _ai_save_agent(self):
        a = self._ai_agent_from_form()
        self._ai_cfg_edit = ai_mod.upsert_agent(a, self._ai_cfg_edit)
        self._ai_refresh_list(select_id=a["id"])
        self._ai_refresh_brain()
        self._ai_res.configure(text=f"已保存：{a['name']}")

    def _ai_set_active(self):
        a = self._ai_agent_from_form()
        self._ai_cfg_edit = ai_mod.upsert_agent(a, self._ai_cfg_edit)
        self._ai_cfg_edit = ai_mod.set_active_agent(a["id"], self._ai_cfg_edit)
        self._ai_refresh_list(select_id=a["id"])
        self._ai_refresh_brain()
        self._ai_res.configure(text=f"当前智能体已切到：{a['name']}")
        self._chat_add("sys", f"（已切换智能体：{a['name']}）")

    def _ai_new_agent(self):
        a = ai_mod.new_agent([x["id"] for x in self._ai_cfg_edit["agents"]])
        self._ai_cfg_edit["agents"].append(a)
        self._ai_refresh_list(select_id=a["id"])
        self._ai_res.configure(text="新建了智能体，填好模型点「保存」或「保存并设为当前」")

    def _ai_del_agent(self):
        cur = getattr(self, "_ai_cur_id", None)
        if not cur or len(self._ai_cfg_edit["agents"]) <= 1:
            self._ai_res.configure(text="至少留一个智能体")
            return
        self._ai_cfg_edit = ai_mod.delete_agent(cur, self._ai_cfg_edit)
        self._ai_refresh_list(select_id=self._ai_cfg_edit["active_agent"])
        self._ai_refresh_brain()
        self._ai_res.configure(text="已删除")

    def _ai_list_models(self):
        names = ai_mod.ollama_models()
        if names:
            self._ai_fields["model"]["values"] = names
            self._ai_res.configure(text="本机 ollama 模型：" + "、".join(names[:8]))
        else:
            self._ai_res.configure(text="没连上本机 ollama（或没装模型）")

    def _ai_test_agent(self):
        a = self._ai_agent_from_form()
        cfg = ai_mod.resolve_agent(a)
        if cfg.get("provider") == "none":
            self._ai_res.configure(text="这个智能体是「规则」模式，不调大模型，不用测")
            return
        self._ai_res.configure(text="正在测试连接…")

        def work():
            out = ai_mod.llm_chat(cfg, '只输出 JSON：{"intent":"help","amount":"normal","reply":"ok"}',
                                  "你好，测试一下", timeout=20)

            def show():
                try:
                    if out:
                        self._ai_res.configure(text="✓ 通了：" + str(out).replace("\n", " ")[:160])
                    else:
                        self._ai_res.configure(text="✗ 没通（看模型名 / 地址 / key / 网络）")
                except Exception:
                    pass
            self.ui(show)
        threading.Thread(target=work, daemon=True).start()

    def _on_entry_return(self, e):
        self.ai_submit()
        return "break"

    def _chat_add(self, who, text):
        try:
            t = self.chat
        except Exception:
            return
        t.configure(state="normal")
        if who == "你":
            t.insert("end", f"你：{text}\n", "you")
        elif who == "风鸟":
            t.insert("end", f"风鸟：{text}\n", "ai")
        else:
            t.insert("end", f"{text}\n", "sys")
        try:
            if int(t.index("end-1c").split(".")[0]) > 400:
                t.delete("1.0", "100.0")
        except Exception:
            pass
        t.configure(state="disabled")
        t.see("end")
        self.chat_lines.append((who, text))

    def _update_thumb(self, path=None):
        """侧栏「最近拍摄」缩略图。"""
        path = path or (self.last_shot or {}).get("path")
        if not path or not os.path.exists(path):
            files = self._shot_files()
            path = files[0] if files else None
        if not path or Image is None or ImageTk is None:
            return
        try:
            with Image.open(path) as im0:
                try:
                    im0.draft("RGB", (800, 600))
                except Exception:
                    pass
                im = im0.convert("RGB")
                im.thumbnail((SIDEBAR_W - 28, 240), p5.BILINEAR)
            self._thumb_photo = ImageTk.PhotoImage(im)
            # 有图之后 height/width 是像素不是行数了：不归零的话缩略图会被压成几像素高的一条
            self.thumb.configure(image=self._thumb_photo, text="", height=0, width=0)
        except Exception:
            return
        try:
            self.lbl_thumb.configure(text=f"{os.path.basename(path)} · {len(self._shot_files())} 张 · 点图回放")
        except Exception:
            pass

    # ================================================================ AI 对话
    def ai_submit(self, text=None):
        """输入框 / 快捷词 / 回车都走这里。解析意图在 worker 线程里做（可能调大模型，不卡 UI）。"""
        if text is None:
            try:
                text = self.entry.get()
                self.entry.delete(0, "end")
            except Exception:
                text = ""
        text = str(text or "").strip()
        if not text:
            return
        self._chat_add("你", text)
        ctx = {"status": dict(self.status), "last": (self.last_shot or {}).get("metrics"),
               "last_path": (self.last_shot or {}).get("path")}

        def go():
            try:
                cfg = ai_mod.load_llm_config()
                self._ai_cfg = cfg
                r = ai_mod.interpret(text, ctx, cfg=cfg)
                if r.get("reply"):
                    self.ui(self._chat_add, "风鸟", r["reply"])
                self._ai_run(r)
            except Exception as e:
                self.ui(self._chat_add, "风鸟", f"✗ 出错了：{e}")
        self._enqueue("call", fn=go)

    def _ai_run(self, res):
        """worker 线程：按意图执行（设参数 / 调参 → 再拍 → 体检 → 回话）。"""
        intent = res.get("intent") or "help"
        amount = res.get("amount") or "normal"
        c = self.console
        if intent in ("chat", "help"):
            return
        if intent == "set":
            if c is None:
                self._chat("相机没连上（MENU → 风鸟 → 重连相机 试一下）")
                return
            self._ai_set_param(c, res.get("param"), res.get("value"))
            return
        if intent == "satisfied":
            p = (self.last_shot or {}).get("path") or ""
            self.ui(self._chat_add, "风鸟", "好，这张留着了" + (f"：{os.path.basename(p)}" if p else ""))
            return
        if c is None:
            self.ui(self._chat_add, "风鸟", "相机没连上（MENU → 风鸟 → 重连相机 试一下）")
            return
        if intent in ("shoot", "retake"):
            rec = self._shot_measure(c)
            met = rec.get("metrics") or {}
            if met:
                self.ui(self._chat_add, "风鸟",
                        f"拍好了：中位亮度 {met['median']:.2f} · 溢出 {met['clip_hi']*100:.1f}% · 清晰度 {met['sharp']:.0f}")
            self._refresh_status()
            return
        if intent == "brighter":
            self._ai_brightness(c, amount, +1)
        elif intent == "darker":
            self._ai_brightness(c, amount, -1)
        elif intent == "blur":
            self._ai_sharpen(c, amount)

    def _chat(self, text):
        self.ui(self._chat_add, "风鸟", text)

    def _ai_set_param(self, c, param, value):
        """把参数设成用户说的值：先对相机真实可选值，设完读回确认；对不上就直说，绝不假报成功。"""
        if param not in ai_mod.SET_PARAMS:
            self._chat("不支持直接设这个参数；能设：光圈 / 快门 / ISO / 曝光补偿 / 画质 / 拍摄模式")
            return
        label = ai_mod.SET_PARAMS[param][0]
        st = dict(self.status or {})
        choices = st.get("choices_" + param) or []
        # Av/Tv/P 档下快门/光圈相机只给 auto：先切 M 档再设（和菜单里点改一个逻辑）
        if param in ("shutterspeed", "aperture") and len(choices) <= 1:
            cur_mode = str(st.get("autoexposuremode") or "")
            mode_choices = st.get("choices_autoexposuremode") or []
            if "Manual" in mode_choices and cur_mode.lower() not in ("manual", "m"):
                try:
                    c.set_param("autoexposuremode", "Manual")
                    self.status["autoexposuremode"] = "Manual"
                    with c.lock:
                        choices = c.s.choices(param)
                    self.status["choices_" + param] = choices
                    self._chat(f"{cur_mode} 档下{label}是自动的，已切到 M 档（Manual）")
                except Exception as e:
                    self._chat(f"✗ 切 M 档失败：{e}")
                    return
        cur = st.get(param)
        # 「最大 / 开大一点 / 高一档 / 归零」这类定性说法先换成具体档位
        qv = ai_mod.qualitative_value(param, value, cur, choices)
        if qv is not None:
            value = qv
        target, note = ai_mod.normalize_choice(param, value, choices)
        if target is None:
            self._chat(f"✗ 没设{label}：{note}")
            return
        if str(target) == str(cur):
            self._chat(f"{label}现在已经是 {cur}，没动")
            return
        try:
            now = c.set_param(param, target)
        except Exception as e:
            self._chat(f"✗ 设{label} {target} 失败：{e}")
            return
        self.status[param] = now
        if note:
            self._chat("⚠ " + note)
        if str(now) == str(target):
            self._chat(f"✓ {label} = {now}（相机读回确认）")
        else:
            self._chat(f"⚠ 想设 {target}，相机读回是 {now}（以读回为准）")
        self._refresh_status()

    def _shot_measure(self, c) -> dict:
        """worker 线程：拍一张 + 成片体检 + 记 last_shot；UI 侧更新缩略图 + 液晶图像确认。"""
        p = None
        for attempt in range(2):
            try:
                p = c.shoot()
                break
            except Exception:
                if attempt == 1:
                    raise
                time.sleep(0.8)
        if p is None:
            raise RuntimeError("拍摄没有返回文件")
        met = None
        try:
            met = ai_mod.analyze_photo(p)
        except Exception as e:
            self.ui(self.say, f"⚠ 成片体检失败：{e}")
        rec = {"path": p, "metrics": met, "ts": time.time()}
        self.last_shot = rec
        self.ui(self._after_shot_ui, p, met)
        return rec

    def _after_shot_ui(self, path, met=None):
        """主线程：拍了照之后——写日志、更新侧栏缩略图、液晶上做 2.5 秒"图像确认"。"""
        self._files_cache = ([], 0.0)
        msg = f"✓ 已拍：{os.path.basename(path)}"
        if met:
            msg += f"  中位 {met['median']:.2f} · 溢出 {met['clip_hi'] * 100:.1f}% · 清晰度 {met['sharp']:.0f}"
        self.say(msg)
        self._update_thumb(path)
        self._show_review(path)

    def _show_review(self, path):
        """图像确认：拍完把成片贴到液晶上 2.5 秒（像 5D2 拍完自动回显）。"""
        if Image is None:
            return
        try:
            with Image.open(path) as im0:
                try:
                    im0.draft("RGB", (1600, 1100))
                except Exception:
                    pass
                im = im0.convert("RGB")
                im.thumbnail((1600, 1100), p5.BILINEAR)
        except Exception:
            return
        self._review_im = im
        self.review = {"im": im, "until": time.time() + 2.5, "name": os.path.basename(path)}
        self.mode = "review"
        self._publish_snap()

    def _ai_brightness(self, c, amount, direction):
        """嫌暗/嫌亮：闭环调一档 → 再拍 → 看中位亮度，最多调 3 轮。"""
        delta_map = {"slight": 0.05, "normal": 0.10, "strong": 0.18}
        rec = self.last_shot
        if not rec or not rec.get("metrics") or not os.path.exists(rec.get("path") or ""):
            self._chat("还没拍过照片，我先拍一张看看亮度…")
            rec = self._shot_measure(c)
        met = rec.get("metrics") or {}
        cur = met.get("median", 0.45)
        target = max(0.15, min(0.80, cur + direction * delta_map.get(amount, 0.10)))
        self._chat(f"现在中位亮度 {cur:.2f}，目标 {target:.2f}")
        changed = []
        for i in range(3):
            met = rec.get("metrics") or {}
            if met and abs(met.get("median", 0) - target) <= 0.04:
                break
            st = dict(self.status)
            mode = str(st.get("autoexposuremode") or "")
            want = +1 if (met.get("median", 0) < target) else -1
            ev_choices = st.get("choices_exposurecompensation") or []
            if ev_choices and mode.lower() not in ("manual", "m", "bulb"):
                cur_ec = st.get("exposurecompensation")
                nxt = ai_mod.plan_ev_step(cur_ec, ev_choices, want, amount if i == 0 else "normal")
                if nxt and nxt != cur_ec:
                    try:
                        c.set_param("exposurecompensation", nxt)
                        self.status["exposurecompensation"] = nxt
                        changed.append(f"曝光补偿 {cur_ec}→{nxt}")
                    except Exception as e:
                        self._chat(f"✗ 改曝光补偿失败：{e}")
                        break
                else:
                    self._chat("曝光补偿到顶了，改 ISO 试试")
                    nxt_iso = ai_mod.plan_iso_step(st.get("iso"), st.get("choices_iso") or [], want,
                                                   amount if i == 0 else "normal")
                    if nxt_iso and nxt_iso != st.get("iso"):
                        c.set_param("iso", nxt_iso)
                        self.status["iso"] = nxt_iso
                        changed.append(f"ISO {st.get('iso')}→{nxt_iso}")
                    else:
                        self._chat("补偿和 ISO 都到头了，再亮/再暗得动快门或光圈（按 MENU 手动改）")
                        break
            else:
                cur_sh = st.get("shutterspeed")
                nxt_sh = ai_mod.plan_shutter_step(cur_sh, st.get("choices_shutterspeed") or [], want,
                                                  amount if i == 0 else "normal")
                if nxt_sh and nxt_sh != cur_sh:
                    try:
                        c.set_param("shutterspeed", nxt_sh)
                        self.status["shutterspeed"] = nxt_sh
                        changed.append(f"快门 {cur_sh}→{nxt_sh}")
                    except Exception as e:
                        self._chat(f"✗ 改快门失败：{e}")
                        break
                else:
                    nxt_iso = ai_mod.plan_iso_step(st.get("iso"), st.get("choices_iso") or [], want,
                                                   amount if i == 0 else "normal")
                    if nxt_iso and nxt_iso != st.get("iso"):
                        c.set_param("iso", nxt_iso)
                        self.status["iso"] = nxt_iso
                        changed.append(f"ISO {st.get('iso')}→{nxt_iso}")
                    else:
                        self._chat("快门和 ISO 都到头了")
                        break
            rec = self._shot_measure(c)
            met = rec.get("metrics") or {}
            if met:
                self._chat(f"第 {i + 1} 次：中位 {met.get('median', 0):.2f}，溢出 {met.get('clip_hi', 0) * 100:.1f}%")
        if changed:
            self._chat("调了：" + "，".join(changed))
        met = rec.get("metrics") or {}
        if met:
            ok = abs(met.get("median", 0) - target) <= 0.05
            self._chat(f"结果：中位 {met.get('median', 0):.2f}（目标 {target:.2f}），溢出 {met.get('clip_hi', 0) * 100:.1f}%"
                       + ("，差不多到目标了" if ok else "，还差一点——再说一句我再调"))
        self._refresh_status()

    def _ai_sharpen(self, c, amount):
        """嫌糊：加快快门（手动档）/ 提 ISO 让相机自动加快快门（其它档），再拍看清晰度，最多 2 轮。"""
        rec = self.last_shot
        if not rec or not rec.get("metrics") or not os.path.exists(rec.get("path") or ""):
            rec = self._shot_measure(c)
        base = (rec.get("metrics") or {}).get("sharp", 0.0)
        self._chat(f"现在清晰度 {base:.0f}（中心拉普拉斯方差）。快门慢/手抖或没对上焦都会糊，我先加快快门再拍")
        best = base
        steps = []
        for i in range(2):
            st = dict(self.status)
            mode = str(st.get("autoexposuremode") or "")
            sh_choices = st.get("choices_shutterspeed") or []
            iso_choices = st.get("choices_iso") or []
            did = False
            if mode.lower() in ("manual", "m") and len(sh_choices) > 1:
                nxt_sh = ai_mod.plan_shutter_step(st.get("shutterspeed"), sh_choices, -1, amount if i == 0 else "normal")
                if nxt_sh:
                    c.set_param("shutterspeed", nxt_sh)
                    steps.append(f"快门 {st.get('shutterspeed')}→{nxt_sh}")
                    self.status["shutterspeed"] = nxt_sh
                    nxt_iso = ai_mod.plan_iso_step(st.get("iso"), iso_choices, +1, "normal")
                    if nxt_iso:
                        c.set_param("iso", nxt_iso)
                        steps.append(f"ISO {st.get('iso')}→{nxt_iso}")
                        self.status["iso"] = nxt_iso
                    did = True
            else:
                nxt_iso = ai_mod.plan_iso_step(st.get("iso"), iso_choices, +1, amount if i == 0 else "normal")
                if nxt_iso:
                    c.set_param("iso", nxt_iso)
                    steps.append(f"ISO {st.get('iso')}→{nxt_iso}（相机自动加快快门）")
                    self.status["iso"] = nxt_iso
                    did = True
            if not did:
                self._chat("快门/ISO 已经到头，再快只能缩小光圈或者补光")
                break
            rec = self._shot_measure(c)
            sh = (rec.get("metrics") or {}).get("sharp", 0.0)
            self._chat(f"第 {i + 1} 次：清晰度 {sh:.0f}")
            if sh > best * 1.10:
                best = sh
            else:
                break
        if steps:
            self._chat("调了：" + "，".join(steps))
        final = (rec.get("metrics") or {}).get("sharp", 0.0)
        if final > base * 1.10:
            self._chat(f"清晰度 {base:.0f} → {final:.0f}，清楚了")
        else:
            self._chat(f"调了快门没换来明显改善（{base:.0f} → {final:.0f}）：可能没对上焦——用 🔍 放大到 5x/10x 手动对一下，"
                       f"或者拿稳/上脚架")
        self._refresh_status()

    # ---------------- 布局（窗口尺码 → 机背缩放 + 液晶区） ----------------
    def _on_configure(self, e):
        if e.width < 10 or e.height < 10:
            return
        self._win_px = (e.width, e.height)
        self._apply_layout()

    def _apply_layout(self):
        W, H = self._win_px
        if W < 10 or H < 10:
            return
        if self.chrome:
            s = min(W / float(p5.DESIGN_W), H / float(p5.DESIGN_H))
            ox = (W - p5.DESIGN_W * s) / 2.0
            oy = (H - p5.DESIGN_H * s) / 2.0
            sz = (max(1, int(round(p5.DESIGN_W * s))), max(1, int(round(p5.DESIGN_H * s))))
            if self._chrome_px != sz:
                self._chrome_px = sz
                if self._chrome_base is None:
                    self._chrome_base = p5.render_chrome()
                self._bg_photo = ImageTk.PhotoImage(self._chrome_base.resize(sz, p5.LANCZOS))
                self.canvas.itemconfigure(self._bg_item, image=self._bg_photo)
            self.canvas.coords(self._bg_item, int(round(ox)), int(round(oy)))
            lx, ly, lw, lh = p5.LCD
            sx0, sy0 = ox + lx * s, oy + ly * s
            sc_w, sc_h = int(round(lw * s)), int(round(lh * s))
        else:
            s, ox, oy = 1.0, 0.0, 0.0
            self.canvas.itemconfigure(self._bg_item, image="")
            sc_w = min(W, int(H * 4 / 3))
            sc_h = int(round(sc_w * 3 / 4))
            if sc_h > H:
                sc_h = H
                sc_w = int(round(sc_h * 4 / 3))
            sx0, sy0 = (W - sc_w) / 2.0, (H - sc_h) / 2.0
        self._s, self._ox, self._oy = s, ox, oy
        self._screen_origin = (int(round(sx0)), int(round(sy0)))
        sz2 = (max(16, int(sc_w)), max(16, int(sc_h)))
        if self._screen_px != sz2:
            self._screen_px = sz2
            self._latest = None          # 尺寸变了，旧帧作废
        self.canvas.coords(self._lcd_item, self._screen_origin[0], self._screen_origin[1])
        self._dirty = True

    def _set_chrome(self, on: bool):
        on = bool(on)
        if self.chrome == on:
            return
        self.chrome = on
        self._apply_layout()
        self.say("面板：机背" if self.chrome else "面板：仅液晶（监视器，F9 切回）")

    def toggle_chrome(self):
        self._set_chrome(not self.chrome)
        self._rebuild_pages()
        self._publish_snap()

    # ================================================================ 日志
    def say(self, text: str):
        line = text.rstrip()
        self._log_lines.append(line)
        try:
            with open("/tmp/fengniao-gui.log", "a", encoding="utf-8") as fh:
                fh.write(time.strftime("%H:%M:%S ") + line + "\n")
        except Exception:
            pass
        if self._log_text is not None:
            self._refresh_log_win()

    def _refresh_log_win(self):
        try:
            t = self._log_text
            t.configure(state="normal")
            t.delete("1.0", "end")
            t.insert("end", "\n".join(self._log_lines))
            t.see("end")
            t.configure(state="disabled")
        except Exception:
            pass

    def sync_clock(self):
        if not self._need_session():
            return
        c = self.console

        def go():
            try:
                ts = c.sync_clock()
                self.ui(self.say, "✓ 机身时钟已对到 " + time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)))
            except Exception as e:
                self.ui(self.say, f"✗ 机身对时失败：{e}")
            self._refresh_status()
        self._enqueue("call", fn=go)

    def show_log(self):
        try:
            if self._log_win is not None and self._log_win.winfo_exists():
                self._log_win.lift()
                self._refresh_log_win()
                return
        except Exception:
            pass
        w = tk.Toplevel(self.root)
        w.title("风鸟 · 日志")
        w.geometry("860x420")
        w.configure(bg="#0d0f11")
        t = tk.Text(w, bg="#0d0f11", fg="#cfd8e3", insertbackground="#fff", relief="flat",
                    font=("Menlo", 12), wrap="word")
        sb = tk.Scrollbar(w, command=t.yview)
        t.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        t.pack(fill="both", expand=True)
        self._log_win = w
        self._log_text = t
        self._log_lines.append("— 打开日志窗口 —")
        self._refresh_log_win()

    # ================================================================ 线程调度
    def ui(self, fn, *a):
        """worker 线程 → 主线程：塞队列，_pump 在 Tk 主循环里执行。"""
        self._ui_q.put((fn, a))

    def _enqueue(self, kind, **kw):
        self.jobs.put((kind, kw))

    def _worker(self):
        if not self._open_session():
            time.sleep(1.0)
            self._open_session()
        while not self._closing:
            # 1) 排空命令队列（实时取景时 timeout=0：不空等，否则每帧白丢 20ms）
            live_busy = (self.mode == "live" and self.console is not None)
            try:
                kind, kw = self.jobs.get(timeout=0 if live_busy else 0.05)
            except queue.Empty:
                kind = None
                kw = {}
            if kind is not None:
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
                    elif kind == "setp":
                        self._apply_setp(kw["name"], kw["value"])
                except Exception as e:
                    self.ui(self.say, f"✗ {e}")
                self._dirty = True
                continue
            # 2) 渲染
            snap_mode = self.mode
            if snap_mode == "live" and self.console is not None:
                self._do_live()
            else:
                if self._dirty or (snap_mode == "live" and time.time() - self._last_render > 0.5):
                    self._dirty = False
                    self._render_static()
                else:
                    time.sleep(0.012)

    def _run_cli(self, args, timeout=600):
        """worker 线程跑 CLI 子进程（analyze / video / gif / stack / doctor），输出进日志。"""
        t0 = time.time()
        try:
            p = subprocess.run(FN + args, capture_output=True, text=True, timeout=timeout)
            out = (p.stdout or "") + (p.stderr or "")
            rc = p.returncode
        except Exception as e:
            rc, out = 1, str(e)
        block = f"$ fengniao {' '.join(args)}  ({time.time() - t0:.1f}s)\n{out.strip()}"
        self.ui(self.say, block + ("\n✗ 失败" if rc else ""))
        self.ui(self._rebuild_pages)
        self.ui(self._publish_snap)

    def _open_session(self) -> bool:
        try:
            s = Session()
            self.console = Console(s, OUTDIR, allow_movie=False)
            self.ui(self.say, "✓ 相机会话已连接（常驻 PTP，内存取帧）")
            self._refresh_status()
            self._dirty = True
            return True
        except Exception as e:
            self.console = None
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
            self.ui(self.say, "相机已释放（给终端任务用）；跑完按 MENU → 风鸟 → 重连相机")
        self._dirty = True
        if then:
            self._spawn_terminal(then[0], then[1])

    def _refresh_status(self):
        c = self.console
        if c is None:
            return
        try:
            st = c.status()
            self._last_status_ts = time.time()
            self.ui(self._show_status, st)
        except Exception as e:
            self.ui(self.say, f"⚠ 读状态失败：{str(e)[:160]}")
            if "Timeout" in str(e) or "I/O" in str(e):
                self._release_session()

    def _show_status(self, st: dict):
        self.status = dict(st)
        model = self.status.get("cameramodel") or ""
        try:
            self.lbl_conn.configure(text=("相机：" + model) if model else "相机：未连接",
                                    fg="#7fc98a" if model else "#c98a7f")
        except Exception:
            pass
        self._rebuild_pages()
        self._publish_snap()
        # 切完档（比如刚才为了改快门切到 Manual）→ 接着把编辑状态打开
        pk = getattr(self, "_pending_edit_key", None)
        if pk:
            self._pending_edit_key = None
            rows = self.pages[self.menu["page"]]["rows"] if self.pages else []
            for i, rr in enumerate(rows):
                if rr.get("key") == pk:
                    self.menu["sel"] = i
                    vis = p5.MENU_VISIBLE
                    sc = self.menu.get("scroll", 0)
                    if i < sc:
                        self.menu["scroll"] = i
                    elif i >= sc + vis:
                        self.menu["scroll"] = i - vis + 1
                    self.menu["edit"] = False
                    self._edit_start()
                    break

    # ---------------- 取景帧 + 渲染 ----------------
    def _do_live(self):
        c = self.console
        if c is None:
            return
        snap = self.snap
        if snap.get("mode") != "live":
            return
        _t0 = time.perf_counter()
        try:
            with c.lock:
                data = c.s.grab(zoom=self.zoom)
        except Exception as e:
            self.ui(self.say, f"⚠ 取景失败：{str(e)[:160]}")
            time.sleep(1.5)
            return
        t_grab = time.time()
        self._grab_t += time.perf_counter() - _t0
        self._grab_n += 1
        try:
            im = Image.open(io.BytesIO(data))
            im.load()
            im = im.convert("RGB")
        except Exception:
            return
        if self._grab_n % 6 == 0 or self._last_sharp is None:
            try:
                self._last_sharp = round(sharp_of(im), 1)
            except Exception:
                pass
        self._ft.append(t_grab)
        ft = self._ft
        fps = (len(ft) - 1) / (ft[-1] - ft[0]) if len(ft) >= 2 and ft[-1] > ft[0] else 0.0
        self._extra = {"sharp": self._last_sharp, "fps": fps, "lag_ms": int((time.time() - t_grab) * 1000)}
        if t_grab - self._last_status_ts > 2.0:
            self._last_status_ts = t_grab
            self._refresh_status()
        w, h = self._screen_px
        if w < 16 or h < 16:
            return
        _t1 = time.perf_counter()
        try:
            self._emit(p5.render_live(w, h, snap, im, self._extra))
        except Exception as e:
            self.ui(self.say, f"✗ 渲染出错：{type(e).__name__}: {e}")
        self._rend_t += time.perf_counter() - _t1

    def _render_static(self):
        snap = self.snap
        w, h = self._screen_px
        if w < 16 or h < 16:
            return
        try:
            if snap.get("mode") == "menu":
                im = p5.render_menu(w, h, snap)
            elif snap.get("mode") == "review":
                im = p5.render_play(w, h, snap, self._review_im)
            elif snap.get("mode") == "play":
                im = p5.render_play(w, h, snap, self.play.get("im"))
            else:
                im = p5.render_live(w, h, snap, None, self._extra)
        except Exception as e:
            self.ui(self.say, f"✗ 渲染出错：{type(e).__name__}: {e}")
            return
        self._emit(im)

    def _emit(self, im):
        if im is None:
            return
        self._seq += 1
        self._latest = {"im": im, "seq": self._seq, "t": time.time(), "zoom": self.zoom}
        self._last_render = time.time()

    def _draw_latest(self):
        """主线程：有新帧才贴（ImageTk.PhotoImage 必须在主线程建）。"""
        lat = self._latest
        if lat is None or lat["seq"] == self._shown_seq or Image is None or ImageTk is None:
            return
        self._shown_seq = lat["seq"]
        t0 = time.perf_counter()
        try:
            self._lcd_photo = ImageTk.PhotoImage(lat["im"])
        except Exception:
            return
        self.canvas.itemconfigure(self._lcd_item, image=self._lcd_photo)
        self._draw_n += 1
        self._draw_t += time.perf_counter() - t0

    # ================================================================ 状态快照（给 worker 渲染）
    def _publish_snap(self):
        pages = []
        for pg in self.pages:
            rows = [{"label": r["label"], "value": r.get("value", ""), "help": r.get("help", "")} for r in pg["rows"]]
            pages.append({"title": pg["title"], "rows": rows})
        # 正在编辑的行：显示 pending 值
        if self.menu.get("edit") and self.menu.get("pending") is not None and pages:
            pi = min(self.menu["page"], len(pages) - 1)
            rows = pages[pi]["rows"]
            si = min(max(self.menu.get("sel", 0), 0), max(0, len(rows) - 1))
            if rows:
                rows[si]["value"] = str(self.menu["pending"])
        play_view = {"name": self.play.get("name", ""), "info": self.play.get("info", 0),
                     "index": self.play.get("index", 0), "count": len(self.play.get("files", [])),
                     "exif": self.play.get("exif", {})}
        if self.mode == "review" and self.review:
            play_view = {"name": self.review.get("name", ""), "info": 1, "index": 0, "count": 0, "exif": {}}
        self.snap = {
            "mode": self.mode,
            "status": dict(self.status),
            "info_level": self.info_level,
            "grid": self.grid,
            "lcd_filter": self.lcd_filter,
            "zoom": self.zoom,
            "pages": pages,
            "menu": dict(self.menu),
            "play": play_view,
        }
        self._dirty = True

    def _touch(self):
        self._rebuild_pages()
        self._publish_snap()

    # ================================================================ 菜单模型
    def _shot_files(self, force=False):
        files, ts = self._files_cache
        if not force and time.time() - ts < 2.0:
            return files
        out = []
        for d in (OUTDIR, HOME_OUT):
            try:
                for de in os.scandir(d):
                    if de.is_file() and de.name.lower().endswith((".jpg", ".jpeg")):
                        try:
                            out.append((shot_sort_key(de.name, de.stat().st_mtime), de.path))
                        except Exception:
                            pass
            except Exception:
                pass
        out.sort(reverse=True)
        files = [p for _, p in out[:300]]
        self._files_cache = (files, time.time())
        return files

    def _rebuild_pages(self):
        st = self.status or {}
        pages = []

        # ---- 拍摄 ----
        rows = []
        for key, label, hlp in (
                ("aperture", "光圈", "实时取景里转盘也能改"),
                ("shutterspeed", "快门速度", "实时取景里主转盘也能改"),
                ("iso", "ISO 感光度", "太亮先降 ISO，别先加快门"),
                ("exposurecompensation", "曝光补偿", "Av/Tv/P 下生效"),
                ("imageformat", "画质", "L / M / S / RAW；RAW 只认 JPEG 的后期会跳过"),
                ("autoexposuremode", "拍摄模式", "改快门要先到 Manual")):
            choices = list(st.get("choices_" + key) or [])
            rows.append({"label": label, "value": str(st.get(key, "–") or "–") or "–", "choices": choices,
                         "key": key, "kind": "choice", "help": hlp})
        pages.append({"title": "拍摄", "rows": rows})

        # ---- 回放 ----
        files = self._shot_files()
        pages.append({"title": "回放", "rows": [
            {"label": "浏览照片", "value": f"{len(files)} 张", "kind": "action", "act": self.enter_play,
             "help": "SET 进入回放；转盘翻页；放大键 5x/10x"},
            {"label": "删除最近一张", "value": os.path.basename(files[0]) if files else "",
             "kind": "action", "act": self.delete_latest, "help": "删掉最新一张照片（会先问一句）"},
            {"label": "照片目录", "value": os.path.basename(HOME_OUT), "kind": "info", "help": HOME_OUT},
        ]})

        # ---- 风鸟 ----
        acts = [
            ("画质优先测光", self.auto_quality, "先拨最锐光圈、压最低 ISO，再调快门"),
            ("普通测光", self.auto_plain, "试拍 → 中位亮度 → 调快门，最多 5 轮"),
            ("连拍", self.shoot_burst, "拍几张、间隔几秒都问你"),
            ("BULB 长曝光", self.bulb, "先释放相机，再开终端窗口跑"),
            ("延时摄影", self.timelapse, "先释放相机；间隔太小会来不及回传"),
            ("对焦辅助", self.focus_assist, "放大 + 清晰度读数，终端里看"),
            ("构图评分", self.compose, "三分线 / 地平线 / 曝光的粗评"),
            ("保存预览", self.save_preview, "把当前取景存成 JPEG"),
            ("曝光分析", self.analyze, "选一张照片，看直方图 / 中位亮度"),
            ("出片（视频/GIF）", self.make_video, "选帧目录 → mp4 或 gif"),
            ("堆栈", self.stack, "trails 星轨 / stars 降噪 / deflicker 去闪"),
            ("套用预设", self.pick_preset, "bird 鸟 / moon 月 / stars 星空 / snow 雪 / portrait 人像 / traffic 车流"),
            ("诊断", self.doctor, "环境 / gphoto2 / USB / 抢占进程 四层报"),
            ("真机冒烟", self.smoke, "先释放相机，跑 live_smoke.py"),
            ("网页控制台", self.open_web, "开终端占相机：127.0.0.1:8001 + 二维码"),
            ("终端菜单", self.open_menu, "原来的全功能终端菜单"),
            ("重连相机", self.reconnect, "相机没连上时点这里"),
        ]
        pages.append({"title": "风鸟", "rows": [{"label": l, "value": "", "kind": "action", "act": a, "help": h}
                                              for l, a, h in acts]})

        # ---- 设置 ----
        def mk(label, cur, setter, choices, hlp):
            return {"label": label, "value": str(cur), "choices": list(choices), "set": setter,
                    "kind": "choice", "help": hlp}

        pages.append({"title": "设置", "rows": [
            mk("取景信息", p5.INFO_LABELS[self.info_level],
               lambda v: setattr(self, "info_level", p5.INFO_LABELS.index(v)),
               p5.INFO_LABELS, "INFO. 键也能切：全显 / 精简 / 关"),
            mk("网格线", "开" if self.grid else "关",
               lambda v: setattr(self, "grid", v == "开"), ["开", "关"], "3×3 三分线（全显时画）"),
            mk("LCD 质感", "开" if self.lcd_filter else "关",
               lambda v: setattr(self, "lcd_filter", v == "开"), ["开", "关"],
               "略暖 + 略降对比 + 轻暗角；关掉就是原画面"),
            mk("面板", "机背" if self.chrome else "仅液晶",
               lambda v: self._set_chrome(v == "机背"), ["机背", "仅液晶"], "仅液晶 = 当监视器用（F9）"),
            mk("全屏", "开" if self._is_fs() else "关",
               lambda v: self._set_fullscreen(v == "开"), ["开", "关"], "F11 切换；Esc 退出"),
            {"label": "机身时钟对时", "value": "", "kind": "action", "act": self.sync_clock,
             "help": "5D2 常回 2000-01-01（EXIF/回放日期会不对）；SET 对到电脑时间"},
            {"label": "查看日志", "value": "", "kind": "action", "act": self.show_log, "help": "命令输出 / 报错"},
            {"label": "关于", "value": "5D2 机背仿真", "kind": "info",
             "help": "风鸟摄影智能体 · 机背按键都能用；MENU 返回实时取景"},
        ]})
        self.pages = pages
        if not pages:
            return
        self.menu["page"] = min(max(self.menu.get("page", 0), 0), len(pages) - 1)
        nrows = len(pages[self.menu["page"]]["rows"])
        self.menu["sel"] = min(max(self.menu.get("sel", 0), 0), max(0, nrows - 1))
        self._dirty = True

    def _cur_row(self):
        if not self.pages:
            return None
        pi = min(max(self.menu.get("page", 0), 0), len(self.pages) - 1)
        rows = self.pages[pi]["rows"]
        if not rows:
            return None
        return rows[min(max(self.menu.get("sel", 0), 0), len(rows) - 1)]

    def _menu_move(self, d):
        if not self.pages:
            return
        rows = self.pages[self.menu["page"]]["rows"]
        if not rows:
            return
        self.menu["sel"] = (self.menu["sel"] + d) % len(rows)
        vis = p5.MENU_VISIBLE
        sc = self.menu.get("scroll", 0)
        if self.menu["sel"] < sc:
            self.menu["scroll"] = self.menu["sel"]
        elif self.menu["sel"] >= sc + vis:
            self.menu["scroll"] = self.menu["sel"] - vis + 1
        self.menu["edit"] = False
        self.menu["pending"] = None
        self._touch()

    def _menu_page(self, d):
        if len(self.pages) < 2:
            return
        self.menu["page"] = (self.menu["page"] + d) % len(self.pages)
        self.menu["sel"] = 0
        self.menu["scroll"] = 0
        self.menu["edit"] = False
        self.menu["pending"] = None
        self._touch()

    def _edit_start(self):
        row = self._cur_row()
        if row is None:
            return
        if row["kind"] == "info":
            self.say(f"ℹ {row['label']}：{row.get('help', '')}")
            return
        if row["kind"] == "action":
            act = row.get("act")
            if act:
                try:
                    act()
                except Exception as e:
                    self.say(f"✗ {row['label']}：{e}")
            return
        choices = row.get("choices") or []
        if not choices:
            self.say(f"✗「{row['label']}」没有可选值（相机没连，或这机型的 PTP 不给选单）")
            return
        # Av/Tv/P 档下相机把另一项锁成 auto（快门/光圈只有一个 "auto" 选项）：
        # 先自动切到 M（Manual）档，等状态刷新回来再进编辑，别让用户对着 auto 干按转盘
        key = row.get("key")
        cur_mode = str((self.status or {}).get("autoexposuremode") or "")
        if len(choices) <= 1 and key in ("shutterspeed", "aperture") and cur_mode.lower() not in ("manual", "m"):
            mrow = next((r for r in self.pages[self.menu["page"]]["rows"] if r.get("key") == "autoexposuremode"), None)
            if mrow and "Manual" in (mrow.get("choices") or []):
                self.say(f"{cur_mode} 档下「{row['label']}」是自动的 → 先切到 M（Manual）档")
                self._chat_add("sys", f"{cur_mode} 档下{row['label']}是自动的，已切到 M 档（Manual），转盘改完 SET 确认")
                self._pending_edit_key = key
                self._enqueue("setp", name="autoexposuremode", value="Manual")
                return
            self.say(f"✗「{row['label']}」在 {cur_mode} 档下只有 auto 一个选项（机身转盘拧到 M 才能改）")
            return
        self.menu["edit"] = True
        cur = str(row.get("value", ""))
        self.menu["pending"] = cur if cur in choices else choices[0]
        self._publish_snap()
        self._dirty = True

    def _edit_step(self, d):
        row = self._cur_row()
        if row is None:
            return
        choices = row.get("choices") or []
        if not choices:
            return
        cur = self.menu.get("pending")
        if cur is None:
            cur = row.get("value")
        i = choices.index(cur) if cur in choices else 0
        self.menu["pending"] = choices[(i + d) % len(choices)]
        self._publish_snap()
        self._dirty = True

    def _edit_commit(self):
        row = self._cur_row()
        if row is None:
            return
        val = self.menu.get("pending")
        self.menu["edit"] = False
        self.menu["pending"] = None
        if row.get("key") and val is not None:
            self.status[row["key"]] = str(val)      # 乐观显示，真实值回来会覆盖
            self._enqueue("setp", name=row["key"], value=val)
        elif row.get("set") and val is not None:
            try:
                row["set"](val)
            except Exception as e:
                self.say(f"✗ {row['label']}：{e}")
            if row["label"] == "面板":
                self._apply_layout()
        self._touch()

    def _apply_setp(self, name, value):
        """worker 线程：改相机参数（Console.set_param 里有白名单）。"""
        c = self.console
        if c is None:
            self.ui(self.say, "✗ 相机未连接，改不了参数")
            return
        try:
            now = c.set_param(name, value)
            self.ui(self.say, f"✓ {name} = {now}")
        except Exception as e:
            self.ui(self.say, f"✗ {name} = {value} 失败：{e}")
        self._refresh_status()

    def _nudge_param(self, name, d):
        """实时取景里转盘/主转盘：直接 ±1 档。"""
        if self.console is None:
            self.say("✗ 相机未连接")
            return
        choices = self.status.get("choices_" + name) or []
        cur = str(self.status.get(name, ""))
        if not choices or cur not in choices:
            self.say(f"✗ {name} 没有可选值")
            return
        i = choices.index(cur)
        nxt = choices[(i + d) % len(choices)]
        if nxt == cur:
            return
        self.status[name] = nxt
        self._enqueue("setp", name=name, value=nxt)
        self._publish_snap()
        self._dirty = True

    # ================================================================ 按键动作
    def _press_action(self, reg):
        if reg == "menu":
            self.toggle_menu()
        elif reg == "info":
            self.cycle_info()
        elif reg == "play":
            self.toggle_play()
        elif reg == "del":
            self.delete_current()
        elif reg == "zoom":
            self.cycle_zoom()
        elif reg == "shutter":
            self.shoot()
        elif reg == "set":
            if self.mode == "menu":
                if self.menu.get("edit"):
                    self._edit_commit()
                else:
                    self._edit_start()
            elif self.mode == "play":
                self.cycle_info()
        elif reg == "ring+":
            self._rotate(1)
        elif reg == "ring-":
            self._rotate(-1)
        elif reg == "dial+":
            self._dial(1)
        elif reg == "dial-":
            self._dial(-1)

    def _rotate(self, d):
        if self.mode == "menu":
            if self.menu.get("edit"):
                self._edit_step(d)
            else:
                self._menu_move(d)
        elif self.mode == "live":
            self._nudge_param("aperture", d)
        elif self.mode == "play":
            self._play_step(d)

    def _dial(self, d):
        if self.mode == "menu":
            if self.menu.get("edit"):
                self._edit_step(d)
            else:
                self._menu_page(d)
        elif self.mode == "live":
            self._nudge_param("shutterspeed", d)
        elif self.mode == "play":
            self._play_step(d)

    # ---------------- 顶栏/模式切换 ----------------
    def toggle_menu(self):
        if self.mode == "menu":
            self.menu["edit"] = False
            self.menu["pending"] = None
            self.mode = "live"
        else:
            self.mode = "menu"
            self._rebuild_pages()
        self._publish_snap()

    def cycle_info(self):
        if self.mode == "menu":
            return
        if self.mode == "play":
            self.play["info"] = (self.play.get("info", 0) + 1) % 2
        else:
            self.info_level = (self.info_level + 1) % 3
        self._publish_snap()

    def cycle_zoom(self, d=1):
        lv = list(ZOOM_LEVELS)
        i = lv.index(self.zoom) if self.zoom in lv else 0
        # 默认顺序 0 → 5 → 10；d=-1 反向（10 → 5 → 0）
        self.set_zoom(lv[(i + d) % len(lv)])

    def set_zoom(self, lvl):
        lvl = int(lvl)
        if lvl not in ZOOM_LEVELS:
            return
        self.zoom = lvl
        if self.mode != "play":
            c = self.console
            if c is None:
                self.say("✗ 相机未连接")
            else:
                def go():
                    c.set_zoom(lvl)
                self._enqueue("call", fn=go)
        self.say(f"放大 → {'全幅' if lvl == 0 else str(lvl) + 'x'}")
        self._publish_snap()

    # ---------------- 回放 ----------------
    def enter_play(self):
        files = self._shot_files(force=True)
        if not files:
            self.say("没有可回放的照片")
            return
        self.mode = "play"
        self.play["files"] = files
        self.play["index"] = 0
        self._play_load(0)

    def toggle_play(self):
        if self.mode == "play":
            self.mode = "live"
            self._publish_snap()
        else:
            self.enter_play()

    def _play_step(self, d):
        files = self.play.get("files") or []
        if not files:
            return
        self._play_load((self.play.get("index", 0) + d) % len(files))

    def _play_load(self, i):
        files = self.play.get("files") or self._shot_files(force=True)
        if not files:
            self.say("没有可回放的照片")
            return
        idx = int(i) % len(files)
        path = files[idx]
        im, exif = None, {}
        try:
            with Image.open(path) as im0:
                try:
                    im0.draft("RGB", (1600, 1100))      # 大 JPEG 先缩解，快
                except Exception:
                    pass
                im = im0.convert("RGB")
                im.thumbnail((1600, 1200), p5.BILINEAR)
                exif = self._exif_summary(im0.getexif())
        except Exception as e:
            self.say(f"✗ 读图失败：{os.path.basename(path)}：{e}")
        self.play.update({"files": files, "index": idx, "im": im, "name": os.path.basename(path), "exif": exif})
        self.say(f"回放 {idx + 1}/{len(files)}：{os.path.basename(path)}")
        self._publish_snap()

    @staticmethod
    def _exif_summary(ex) -> dict:
        out = {}
        if not ex:
            return out
        try:
            ifd = ex.get_ifd(0x8769) or {}
        except Exception:
            ifd = {}

        def pick(*tags):
            for t in tags:
                v = ifd.get(t, ex.get(t))
                if v not in (None, "", 0):
                    return v
            return None

        et, fn, iso = pick(33434), pick(33437), pick(34855)
        dt, model = pick(36867, 306), (ex.get(272) or ex.get(271) or "")
        if et:
            out["shutter"] = p5.fmt_shutter(et)
        if fn:
            try:
                out["aperture"] = f"F{float(fn):g}"
            except Exception:
                pass
        if iso:
            try:
                iso = iso if isinstance(iso, (int, float)) else iso[0]
                out["iso"] = f"ISO {int(iso)}"
            except Exception:
                pass
        if model:
            out["model"] = str(model).strip()
        if dt:
            s = str(dt).replace(":", "-", 2)
            out["date"] = s[:16]
        return out

    def delete_current(self):
        if self.mode != "play":
            self.say("删除要在回放里按（先按 ▶ 回放）")
            return
        files = self.play.get("files") or []
        if not files:
            return
        path = files[self.play.get("index", 0) % len(files)]
        if not messagebox.askyesno("删除", f"删除这张照片？\n{os.path.basename(path)}", parent=self.root):
            return
        try:
            os.remove(path)
            self.say(f"✓ 已删除 {os.path.basename(path)}")
            self._files_cache = ([], 0.0)
        except Exception as e:
            self.say(f"✗ 删除失败：{e}")
        files = self._shot_files(force=True)
        if not files:
            self.mode = "live"
            self._publish_snap()
            return
        self.play["files"] = files
        self._play_load(min(self.play.get("index", 0), len(files) - 1))

    def delete_latest(self):
        files = self._shot_files(force=True)
        if not files:
            self.say("没有可删的照片")
            return
        p = files[0]
        if not messagebox.askyesno("删除", f"删掉最新一张？\n{os.path.basename(p)}", parent=self.root):
            return
        try:
            os.remove(p)
            self.say(f"✓ 已删除 {os.path.basename(p)}")
            self._files_cache = ([], 0.0)
        except Exception as e:
            self.say(f"✗ 删除失败：{e}")
        self._touch()

    # ---------------- 画布事件 ----------------
    def _region(self, x, y):
        if not self.chrome or self._s <= 0:
            return None
        return p5.hit_test((x - self._ox) / self._s, (y - self._oy) / self._s)

    def _on_press(self, e):
        reg = self._region(e.x, e.y)
        if not reg:
            # 菜单里直接点：点页签切页、点某一行选中、再点同一行进入编辑（编辑中再点=确认）
            if self.mode == "menu" and self.chrome and self._s > 0:
                dx = (e.x - self._ox) / self._s - p5.LCD[0]
                dy = (e.y - self._oy) / self._s - p5.LCD[1]
                if 0 <= dx <= p5.LCD[2] and 0 <= dy <= p5.LCD[3]:
                    self._menu_click(dx, dy)
            return
        self._press = reg
        self._draw_press(reg, True)

    def _menu_click(self, dx, dy):
        hit = p5.menu_hit(dx, dy, len(self.pages), p5.LCD[2], p5.LCD[3])
        if not hit or not self.pages:
            return
        kind, i = hit
        if kind == "tab":
            if i != self.menu["page"]:
                self.menu.update({"page": i, "sel": 0, "scroll": 0, "edit": False, "pending": None})
                self._touch()
            return
        rows = self.pages[self.menu["page"]]["rows"]
        idx = self.menu.get("scroll", 0) + i
        if idx >= len(rows):
            return
        if idx == self.menu["sel"]:
            if self.menu.get("edit"):
                self._edit_commit()
            else:
                self._edit_start()
        else:
            self.menu["sel"] = idx
            self.menu["edit"] = False
            self.menu["pending"] = None
            self._touch()

    def _on_release(self, e):
        reg = self._press
        if not reg:
            return
        self._press = None
        self._draw_press(reg, False)
        if self._region(e.x, e.y) == reg:
            self._press_action(reg)

    def _on_motion(self, e):
        reg = self._region(e.x, e.y)
        cur = "hand2" if reg else ""
        try:
            if str(self.canvas.cget("cursor")) != cur:
                self.canvas.configure(cursor=cur)
        except Exception:
            pass

    def _on_wheel(self, e):
        d = -1 if getattr(e, "delta", 0) > 0 else 1
        self._rotate(d)

    def _draw_press(self, reg, on):
        self.canvas.delete("press")
        if not (on and self.chrome):
            return
        s, ox, oy = self._s, self._ox, self._oy
        if reg in p5.ROUND:
            cx, cy, r = p5.ROUND[reg]
            self.canvas.create_oval(ox + (cx - r) * s, oy + (cy - r) * s, ox + (cx + r) * s, oy + (cy + r) * s,
                                    fill="#000000", stipple="gray50", outline="", tags="press")
        elif reg.startswith("ring"):
            cx, cy, ro, ri = p5.QCD
            box = [ox + (cx - ro) * s, oy + (cy - ro) * s, ox + (cx + ro) * s, oy + (cy + ro) * s]
            start = 270 if reg == "ring+" else 90
            self.canvas.create_arc(*box, start=start, extent=180, style="arc", outline="#000000",
                                   width=max(4, int((ro - ri) * s * 0.86)), tags="press")
        elif reg.startswith("dial"):
            x, y, w, h = p5.MAIN_DIAL
            x0 = x + (w / 2.0 if reg == "dial+" else 0.0)
            cw = w / 2.0
            self.canvas.create_rectangle(ox + x0 * s, oy + y * s, ox + (x0 + cw) * s, oy + (y + h) * s,
                                         fill="#000000", stipple="gray50", outline="", tags="press")

    # ================================================================ 快门 / 摄影动作
    def _need_session(self) -> bool:
        if self.console is None:
            self.say("✗ 相机会话没连上：等几秒，或 MENU → 风鸟 → 重连相机（别被别的程序占着相机）")
            return False
        return True

    def reconnect(self):
        self._enqueue("reopen")

    def shoot(self):
        if not self._need_session():
            return
        c = self.console

        def go():
            self._shot_measure(c)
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
            self._files_cache = ([], 0.0)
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
            self._files_cache = ([], 0.0)
            self._refresh_status()
        self._enqueue("call", fn=go)

    def compose(self):
        if not self._need_session():
            return
        c = self.console

        def go():
            data = c.preview_bytes()                 # 内部已拿锁
            p = os.path.join(self.tmpdir, "compose.jpg")
            with open(p, "wb") as fh:
                fh.write(data)
            r = compose_mod.score(p)
            self.ui(self.say, compose_mod.format_report(r))
        self._enqueue("call", fn=go)

    def pick_preset(self):
        if not self._need_session():
            return
        name = simpledialog.askstring("套用预设", "预设名：" + " / ".join(PRESET_NAMES),
                                      initialvalue="bird", parent=self.root)
        if not name:
            return
        name = name.strip()
        if name not in PRESET_NAMES:
            self.say(f"✗ 没有这个预设：{name}（可选 {' / '.join(PRESET_NAMES)}）")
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
        zoom = self.zoom

        def go():
            with c.lock:
                c.s.preview(out, zoom=zoom)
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
        # 终端会独占相机，回实时取景等用户手动重连
        if self.mode != "live":
            self.mode = "live"
            self._publish_snap()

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

    # ---------------- 全屏 ----------------
    def _is_fs(self) -> bool:
        try:
            return bool(self.root.attributes("-fullscreen"))
        except Exception:
            return False

    def _set_fullscreen(self, on):
        try:
            self.root.attributes("-fullscreen", bool(on))
        except Exception:
            pass

    # ================================================================ 主循环
    def _pump(self):
        self._ticks = getattr(self, "_ticks", 0) + 1
        if self._closing:
            return
        for _ in range(50):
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
        # 图像确认结束 → 回实时取景
        if self.mode == "review" and self.review is not None and time.time() >= self.review.get("until", 0):
            self.review = None
            self.mode = "live"
            self._publish_snap()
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


def _ensure_tk():
    """macOS 26 上 Apple 自带的 Tk 8.5（/usr/bin/python3）画出来是一整块白板 → 自动换到 Tk 9 的 venv python。"""
    try:
        import tkinter as _tk
        ver = float(_tk.TkVersion)
    except Exception:
        ver = 0.0
    if ver >= 8.6 or os.environ.get("FENGNIAO_TK_REEXEC"):
        return
    if os.path.exists(GUI_PY) and os.path.realpath(sys.executable) != os.path.realpath(GUI_PY):
        env = dict(os.environ, FENGNIAO_TK_REEXEC="1")
        os.execve(GUI_PY, [GUI_PY, os.path.abspath(__file__)] + sys.argv[1:], env)


def main():
    _ensure_tk()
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
            app._press_action("shutter")

        def menu_probe():
            # 只验菜单能开、能选、能进编辑态，再 MENU 退出（编辑态不提交，不改真机参数）
            app.toggle_menu()
            app._rotate(1)
            app._press_action("set")
            app._rotate(1)
            app.toggle_menu()

        def done():
            ok = app._seq
            dn = max(1, app._draw_n)
            print("GUI_SMOKE", "OK" if ok > 0 else "NO_FRAMES", "frames=", app._seq,
                  "shown=", app._shown_seq, "ticks=", getattr(app, "_ticks", 0),
                  "mode=", app.mode, "screen=", app._screen_px, "chrome=", app.chrome,
                  "latest=", bool(app._latest), "model=", app.status.get("cameramodel", ""),
                  "info=", app.info_level, "filter=", app.lcd_filter,
                  "fps=%.1f" % app._extra.get("fps", 0), "sharp=", app._extra.get("sharp"),
                  "draw=%.1fms" % (app._draw_t / dn * 1000), "draws=", app._draw_n,
                  "grab=%.1fms" % (app._grab_t / dn * 1000), "rend=%.1fms" % (app._rend_t / dn * 1000),
                  "status=", {k: app.status.get(k) for k in ("shutterspeed", "aperture", "iso", "imageformat", "autoexposuremode")})
            print("LOG_TAIL:", "\n".join(list(app._log_lines)[-6:])[-500:])
            sys.stdout.flush()
            app.on_close()
        root.after(int(secs * 300), shoot_test)
        root.after(int(secs * 500), menu_probe)
        root.after(int(secs * 1000), done)
    try:
        root.mainloop()
    finally:
        if not app._closing:
            app.on_close()


if __name__ == "__main__":
    main()
