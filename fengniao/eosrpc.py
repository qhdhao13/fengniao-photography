"""python-gphoto2 持久 PTP 会话：实时取景放大、对焦清晰度、录像、网页控制台。

为什么不用 gphoto2 CLI：CLI 每条命令开一个新进程/新会话，而 5D2 上「同一会话里先开实时
取景(eventmode=1) 再设 eoszoom」才生效；还免掉命令行里 -110 PTP busy 那条路径。
可选依赖：python3 -m pip install --user gphoto2（import 名是 gphoto2）。
"""
from __future__ import annotations

import os
import time
from typing import Optional

ZOOM_LEVELS = (0, 5, 10)  # 5D2 实测：5 / 10 有效，其余值不报错也不放大
RELEASE = "eosremoterelease"


class EosError(RuntimeError):
    pass


def sharpness(path: str) -> float:
    """拉普拉斯方差（越大越清晰），只看中心 1/2 区，避免边缘干扰。"""
    import numpy as np
    from PIL import Image

    a = np.asarray(Image.open(path).convert("L"), dtype=float)
    h, w = a.shape
    c = a[h // 4: 3 * h // 4, w // 4: 3 * w // 4]
    lap = c[:-2, 1:-1] + c[2:, 1:-1] + c[1:-1, :-2] + c[1:-1, 2:] - 4 * c[1:-1, 1:-1]
    return float(lap.var())


class Session:
    """一个持久的 python-gphoto2 会话。用法：with Session() as s: ..."""

    def __init__(self):
        os.environ.setdefault("LC_ALL", "C")  # 配置标签按英文匹配（Release Full 之类）
        os.environ.setdefault("LANG", "C")
        try:
            import gphoto2 as gp
        except ImportError as e:
            raise EosError("没装 python-gphoto2：python3 -m pip install --user gphoto2") from e
        self.gp = gp
        self.ctx = gp.Context()
        self.cam = gp.Camera()
        self.cam.init()
        self._lv = False
        self._zoom = 0

    def close(self):
        try:
            self.cam.exit()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ---------- 配置 ----------
    def get(self, name: str) -> str:
        return str(self.cam.get_single_config(name, self.ctx).get_value()).strip()

    def choices(self, name: str):
        w = self.cam.get_single_config(name, self.ctx)
        try:
            return [w.get_choice(i) for i in range(w.count_choices())]
        except Exception:
            return []

    def set(self, name: str, value) -> None:
        w = self.cam.get_single_config(name, self.ctx)
        err = None
        for v in (str(value), int(value) if str(value).lstrip("-").isdigit() else None):
            if v is None:
                continue
            try:
                w.set_value(v)
                self.cam.set_single_config(name, w, self.ctx)
                return
            except Exception as e:  # TOGGLE 要 int、TEXT/RADIO 要 str
                err = e
        raise EosError(f"设置 {name}={value} 失败: {err}")

    def sync_clock(self) -> int:
        """把机身时钟对到电脑时间（5D2 常回 2000-01-01，EXIF / 回放日期会不对）。

        坑：`datetime` 是 GP_WIDGET_DATE（type 8），python-gphoto2 不能塞 struct_time，
        要直接塞 Unix 时间戳 int；读回来也是 int。
        """
        w = self.cam.get_single_config("datetime", self.ctx)
        ts = int(time.time())
        w.set_value(ts)
        self.cam.set_single_config("datetime", w, self.ctx)
        return int(self.cam.get_single_config("datetime", self.ctx).get_value())

    def status(self) -> dict:
        out = {}
        for name in ("cameramodel", "batterylevel", "lensname", "shutterspeed", "aperture",
                     "iso", "autoexposuremode", "exposurecompensation", "eosmoviemode",
                     "availableshots", "shuttercounter", "imageformat", "imagequality"):
            try:
                out[name] = self.get(name)
            except Exception:
                out[name] = ""
        out["zoom"] = self._zoom
        return out

    # ---------- 实时取景 ----------
    def ensure_liveview(self):
        if not self._lv:
            self.set("eventmode", "1")
            self._lv = True

    def preview(self, path: str, zoom: Optional[int] = None) -> str:
        """存一张实时取景 JPEG；zoom=0/5/10（0 全幅，5/10 机身放大）。"""
        self.ensure_liveview()
        if zoom is not None and int(zoom) != self._zoom:
            # 5D2 要先真正取过一帧 LV 再设 eoszoom 才生效
            self.cam.capture_preview()
            time.sleep(0.3)
            self.set("eoszoom", str(int(zoom)))
            self._zoom = int(zoom)
            time.sleep(0.3)
        f = self.cam.capture_preview()
        f.save(path)
        return path

    def grab(self, zoom: Optional[int] = None) -> bytes:
        """内存里抓一帧实时取景 JPEG（**不落盘**，比 preview() 快一个数量级）。

        5D2 实测：紧循环 capture_preview() ≈ 27fps；落盘 f.save(path) 一路只有 2-4fps。
        zoom 只在有变化时才写 eoszoom（要先取一帧 + 等 0.3s 才生效）。
        """
        self.ensure_liveview()
        if zoom is not None and int(zoom) != self._zoom:
            self.cam.capture_preview()
            time.sleep(0.3)
            self.set("eoszoom", str(int(zoom)))
            self._zoom = int(zoom)
            time.sleep(0.3)
        # get_data_and_size() 返回的是指向 CameraFile 内部缓冲的 memoryview：
        # f 必须活到 bytes() 拷完（一行写会把临时 f 提前释放 → 拿到 01 00 00 00 垃圾）
        f = self.cam.capture_preview()
        return bytes(f.get_data_and_size())

    # ---------- 拍一张 ----------
    def _list_files(self):
        try:
            folders = []
            for f in self.cam.folder_list_folders("/", self.ctx):
                folders.append(f[0])
            folder = "/store_00010001/DCIM"
            subs = [f[0] for f in self.cam.folder_list_folders(folder, self.ctx)]
            if subs:
                folder = folder + "/" + subs[-1]
            return folder, [n[0] for n in self.cam.folder_list_files(folder, self.ctx)]
        except Exception as e:
            raise EosError(f"列相机目录失败: {e}")

    def capture(self, path: str, timeout: float = 15.0, press: str = "Press Full MF",
                half: str = "Press Half MF") -> str:
        """5D2 上 gp capture 报 -110 PTP busy，所以走遥控快门半按→全按，再取卡上新出的那张。"""
        folder, before = self._list_files()
        for attempt in range(3):  # 取景刚刷完时偶尔 -110 I/O in progress，等半秒重试
            try:
                self.set(RELEASE, half)
                break
            except EosError:
                if attempt == 2:
                    raise
                time.sleep(0.6)
        time.sleep(0.3)
        self.set(RELEASE, press)
        name = None
        try:
            t0 = time.time()
            while time.time() - t0 < timeout:
                r = self.cam.wait_for_event(800, self.ctx)
                if r and r[0] == self.gp.GP_EVENT_FILE_ADDED:
                    break
            folder, after = self._list_files()
            new = [n for n in after if n not in before]
            if new:
                name = new[-1]
                cf = self.gp.CameraFile()
                self.cam.file_get(folder, name, self.gp.GP_FILE_TYPE_NORMAL, cf, self.ctx)
                cf.save(path)
        finally:
            try:
                self.set(RELEASE, "Release")
            except Exception:
                pass
        if not name:
            raise EosError("按了快门但卡上没出现新文件（相机离线/存储卡问题？）")
        return path

    # ---------- 录像 ----------
    def record(self, seconds: float, out_dir: str) -> str:
        """录一段视频：机身转盘必须在摄像档（摄像机图标）。"""
        folder, before = self._list_files()
        self.set(RELEASE, "Press Full MF")  # 开始录
        try:
            time.sleep(float(seconds))
        finally:
            try:
                self.set(RELEASE, "Release")  # 停止
            except Exception:
                pass
        # 等相机把 MOV 写完
        new = []
        for _ in range(12):
            time.sleep(0.5)
            folder, after = self._list_files()
            new = [n for n in after if n not in before and n.lower().endswith((".mov", ".mp4"))]
            if new:
                break
        if not new:
            raise EosError("没等到新 MOV：机身转盘要在摄像机图标档才能录（eosmoviemode 不可设，只能手拨）")
        name = new[-1]
        os.makedirs(out_dir, exist_ok=True)
        dest = os.path.join(out_dir, name)
        cf = self.gp.CameraFile()
        self.cam.file_get(folder, name, self.gp.GP_FILE_TYPE_NORMAL, cf, self.ctx)
        cf.save(dest)
        return dest
