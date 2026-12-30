"""python-gphoto2 后端：与 gphoto.Camera 同样的接口，但一个进程只开一个持久 PTP 会话。

为什么值得换：
- gphoto2 CLI 每条命令一个进程：读一次配置/按一次快门都要 fork + 重新枚举 USB，
  5D2 上真机一张要 6-7 秒，其中大半花在这上面；
- 5D2 的 PTP Full-Press 恒报 -110 (I/O in progress)，CLI 时代要靠回退链硬凑；
  python 绑定里 eosremoterelease + 事件/目录差集一条路就能拍；
- 会话期内可以做 CLI 做不到的事：eoszoom 放大取景（见 eosrpc.py）。

选哪个后端由 gphoto.open_camera() 决定：默认 python-gphoto2，没装或没相机时退回 CLI。
"""
from __future__ import annotations

import os
import time
from typing import Optional

from .gphoto import ConfigValue, GPhotoError

HALF_LABELS = ("Press Half MF", "Press Half AF", "Press Half", "3", "1")
FULL_LABELS = ("Press Full MF", "Press Full AF", "Press Full", "4", "2")
RELEASE_LABELS = ("Release", "Release Full", "7")  # "Release" 才是全松；只松全按会留着半按，之后写配置会 -110
_TYPE_NAMES = ("GP_WIDGET_WINDOW", "GP_WIDGET_SECTION", "GP_WIDGET_TEXT", "GP_WIDGET_RANGE",
               "GP_WIDGET_TOGGLE", "GP_WIDGET_RADIO", "GP_WIDGET_MENU", "GP_WIDGET_BUTTON",
               "GP_WIDGET_DATE")


class PgCamera:
    """python-gphoto2 相机封装（接口对齐 gphoto.Camera）。"""

    def __init__(self, gp=None):
        if gp is None:
            os.environ.setdefault("LC_ALL", "C")  # 标签才是 Release Full 这种英文，中文标签 -6 设不进
            os.environ.setdefault("LANG", "C")
            try:
                import gphoto2 as gp
            except ImportError as e:
                raise GPhotoError("没装 python-gphoto2：python3 -m pip install --user gphoto2") from e
        self.gp = gp
        self.binary = "python-gphoto2"
        self._cam = None
        self._ctx = None
        self._lv = False
        self._prefer_release = False
        self._paths = None

    # ---------- 会话 ----------
    def _open(self):
        if self._cam is None:
            try:
                self._ctx = self.gp.Context()
                cam = self.gp.Camera()
                cam.init(self._ctx)
            except Exception as e:
                raise GPhotoError(f"打不开相机（{e}）：USB 线/开机/机身通信设置=PTP；"
                                  "退出图像捕捉/照片/EOS Utility")
            self._cam = cam
        return self._cam

    def close(self):
        if self._cam is not None:
            try:
                self._cam.exit(self._ctx)
            except Exception:
                pass
            self._cam = None

    def __del__(self):
        self.close()

    # ---------- 探测 ----------
    def detect(self):
        cams = []
        try:
            for model, port in self.gp.Camera.autodetect():
                cams.append({"model": str(model), "port": str(port)})
        except Exception:
            return []
        return cams

    def online(self) -> bool:
        return bool(self.detect())

    def version(self) -> str:
        return f"python-gphoto2 {getattr(self.gp, '__version__', '')}".strip()

    # ---------- 配置 ----------
    def list_config(self):
        """全部配置路径（/main/... 形式，跟 gphoto2 --list-config 一样）。

        python-gphoto2 的 Camera.list_config() 只给 widget 名、不带路径，所以要自己遍历配置树。
        """
        if self._paths is not None:
            return self._paths
        cam = self._open()
        try:
            root = cam.get_config()
        except Exception as e:
            raise GPhotoError(f"列配置失败: {e}")
        paths = []

        def walk(w, prefix=""):
            p = prefix + "/" + w.get_name()
            paths.append(p)
            try:
                for i in range(w.count_children()):
                    walk(w.get_child(i), p)
            except Exception:
                pass

        walk(root)
        self._paths = paths
        return paths

    def find_key(self, *names) -> Optional[str]:
        paths = self.list_config()
        for name in names:
            for p in paths:
                if p == name or p.endswith("/" + name):
                    return p
        return None

    @staticmethod
    def _basename(key: str) -> str:
        return key.rstrip("/").split("/")[-1]

    def get_config(self, key: str) -> ConfigValue:
        cam = self._open()
        w = None
        err = None
        for name in (key, self._basename(key)):  # get_single_config 只认 widget 名，不认路径
            try:
                w = cam.get_single_config(name, self._ctx)
                break
            except Exception as e:
                err = e
        if w is None:
            raise GPhotoError(f"读不到参数 {key}: {err}")
        cv = ConfigValue(key=key)
        try:
            cv.label = str(w.get_label())
        except Exception:
            pass
        try:
            t = w.get_type()
            cv.type = next((n[10:] for n in _TYPE_NAMES if getattr(self.gp, n, None) == t), str(t))
        except Exception:
            pass
        try:
            cv.current = str(w.get_value()).strip()
        except Exception:
            pass
        try:
            cv.readonly = bool(w.get_readonly())
        except Exception:
            pass
        try:
            cv.choices = {i: str(w.get_choice(i)) for i in range(w.count_choices())}
        except Exception:
            pass
        return cv

    def set_config(self, key: str, value) -> bool:
        cam = self._open()
        w = None
        for name in (key, self._basename(key)):
            try:
                w = cam.get_single_config(name, self._ctx)
                break
            except Exception:
                continue
        if w is None:
            return False
        s = str(value)
        cands = []
        if s.lstrip("-").isdigit():
            cands.append(int(s))  # TOGGLE 要 int
        cands.append(s)          # TEXT / RADIO（标签）要 str
        for v in cands:
            try:
                w.set_value(v)
            except Exception:
                continue
            for name in (key, self._basename(key)):
                try:
                    cam.set_single_config(name, w, self._ctx)
                    return True
                except Exception:
                    continue
        return False

    def _set_choice(self, key: str, candidates) -> bool:
        for v in candidates:
            if self.set_config(key, v):
                return True
        return False

    # ---------- 相机目录/文件 ----------
    def _list_files(self):
        """返回 (最新文件夹路径, [文件名...])。"""
        cam = self._open()
        try:
            base = "/store_00010001/DCIM"
            subs = [str(f[0]) for f in cam.folder_list_folders(base, self._ctx)]
            folder = base + "/" + subs[-1] if subs else base
            names = [str(n[0]) for n in cam.folder_list_files(folder, self._ctx)]
            return folder, names
        except Exception as e:
            raise GPhotoError(f"列相机目录失败: {e}")

    def _last_file_number(self) -> int:
        import re
        _, names = self._list_files()
        nums = [int(m.group(1)) for n in names for m in [re.search(r"(\d+)", n)] if m]
        return max(nums) if nums else 0

    # ---------- 预览 ----------
    def preview(self, path: str):
        """实时取景小图（5D2 需先开 eventmode=1）。返回实际文件路径。"""
        cam = self._open()
        directory = os.path.dirname(os.path.abspath(path)) or "."
        os.makedirs(directory, exist_ok=True)
        if not self._lv:
            em = self.find_key("eventmode")
            if em:
                self.set_config(em, 1)
            self._lv = True
        try:
            f = cam.capture_preview()  # 传 ctx 会被当成 CameraFile 报参数类型错
        except Exception as e:
            raise GPhotoError(f"取景失败（需要机身支持 PTP 实时取景）: {e}")
        f.save(path)
        return path

    # ---------- 拍摄 ----------
    def capture(self, path: str, download: bool = True, timeout: Optional[int] = None):
        """拍一张，返回下载下来的文件列表。先把 PTP capture 试一下，5D2 报 -110 就走遥控快门。"""
        timeout = timeout or 60
        outdir = os.path.dirname(os.path.abspath(path)) or "."
        os.makedirs(outdir, exist_ok=True)
        self._raw_mode = self._raw_enabled()  # 机身设了 RAW+L 就顺带把 .CR2 也取回
        if not self._prefer_release:
            got = self._capture_plain(path) if download else self._capture_plain_trigger()
            if got is not None:
                if download and got:
                    self._prefer_release = True
                return got
        created = self._capture_release(path, download=download, timeout=timeout)
        if created is None:
            raise GPhotoError("拍摄失败：PTP capture 与 eosremoterelease 两条路都不行")
        if download and created:
            self._prefer_release = True
        return created

    def _raw_enabled(self) -> bool:
        """机身 imageformat 是不是 RAW 开头（RAW / RAW+L 等）。

        find_key 靠遍历配置树，偶尔会因 PTP 抖动漏节点 → 再退回直接用 widget 名读。
        """
        for key in (self.find_key("imageformat"), "imageformat"):
            if not key:
                continue
            try:
                if str(self.get_config(key).current).strip().upper().startswith("RAW"):
                    return True
            except Exception:
                continue
        return False

    def _save_sibling_raw(self, cam, folder, names, main_name, dest):
        """RAW+L 时抓同名 .CR2 存到 dest 同目录（JPG 留给 analyze/测光管线用）。"""
        stem = os.path.splitext(main_name)[0]
        raw = next((n for n in names
                    if os.path.splitext(n)[0] == stem and n.lower().endswith((".cr2", ".crw"))), None)
        if not raw:
            return None
        rdst = os.path.splitext(dest)[0] + os.path.splitext(raw)[1].upper()
        for attempt in range(2):  # 25MB 的 CR2 刚拍完可能还在写卡，失败等一下再试
            try:
                cf = self.gp.CameraFile()
                cam.file_get(folder, raw, self.gp.GP_FILE_TYPE_NORMAL, cf, self._ctx)
                cf.save(rdst)
                if os.path.exists(rdst) and os.path.getsize(rdst) > 0:
                    return rdst
            except Exception:
                time.sleep(1.0)
        return None

    def _with_raw_peer(self, cam, folder, main_name: str, dest: str) -> list:
        """RAW+L 收尾：返回给管线的文件列表（JPG 打头）。

        实测 5D2 的 RAW+L 里 JPG 要 20 秒以上才落卡，等不起 → 主文件是 CR2 时用 sips
        （macOS ImageIO 的 RAW 解码）现场转满像素 JPEG；主文件是 JPG 时顺带把 CR2 也取回。
        """
        out = [dest]
        if not getattr(self, "_raw_mode", False):
            return out
        if main_name.lower().endswith((".cr2", ".crw")):
            jpg = os.path.splitext(dest)[0] + ".jpg"
            if self._cr2_to_jpeg(dest, jpg):
                out.insert(0, jpg)
        elif main_name.lower().endswith((".jpg", ".jpeg")):
            raw = self._save_sibling_raw(cam, folder, self._list_files()[1], main_name, dest)
            if raw:
                out.append(raw)
        return out

    def _cr2_to_jpeg(self, raw_path: str, jpg_path: str):
        """macOS `sips` 把 .CR2 解成满像素 JPEG（5616x3744，约 4MB）；非 macOS 或失败返回 None。"""
        import shutil
        import subprocess
        sips = shutil.which("sips") or ("/usr/bin/sips" if os.path.exists("/usr/bin/sips") else None)
        if not sips:
            return None
        try:
            subprocess.run([sips, "-s", "format", "jpeg", "-s", "formatOptions", "95",
                            raw_path, "--out", jpg_path],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)
        except Exception:
            return None
        return jpg_path if os.path.exists(jpg_path) and os.path.getsize(jpg_path) > 0 else None

    def _dest_for(self, path: str, ext: str) -> str:
        if "%C" in path:
            return path.replace("%C", ext.lstrip(".").lower() or "jpg")
        return path

    def _capture_plain_trigger(self):
        cam = self._open()
        try:
            cam.capture(self.gp.GP_CAPTURE_IMAGE, self._ctx)
        except Exception:
            return None
        return []

    def _capture_plain(self, path: str):
        """标准 PTP 拍摄 + 取回。失败返回 None（交给遥控快门）。"""
        cam = self._open()
        before = set(self._list_files()[1])
        try:
            fp = cam.capture(self.gp.GP_CAPTURE_IMAGE, self._ctx)
        except Exception:
            return None
        name = str(fp.name)
        folder = str(fp.folder)
        if not name or name in before:
            return None
        dest = self._dest_for(path, os.path.splitext(name)[1])
        cf = self.gp.CameraFile()
        try:
            cam.file_get(folder, name, self.gp.GP_FILE_TYPE_NORMAL, cf, self._ctx)
        except Exception:
            return None
        cf.save(dest)
        return self._with_raw_peer(cam, folder, name, dest)

    def _capture_release(self, path: str, download: bool, timeout: int = 60):
        """佳能 EOS 遥控快门：半按 -> 全按 -> 等新文件 -> 取回 -> 松开。没 eosremoterelease 返回 None。"""
        cam = self._open()
        key = self.find_key("eosremoterelease")
        if not key:
            return None
        if not self._set_choice(key, HALF_LABELS):
            return None
        try:
            time.sleep(0.4)
            folder, before = self._list_files() if download else ("", [])
            if not self._set_choice(key, FULL_LABELS):
                return None
            if not download:
                return []
            time.sleep(0.2)
            new = self._wait_new_file(folder, before, timeout)
            if not new:
                return []
            names_now = self._list_files()[1]
            created = [n for n in names_now if n not in before] or [new]
            main = next((n for n in created if n.lower().endswith((".jpg", ".jpeg"))), created[-1])
            dest = self._dest_for(path, os.path.splitext(main)[1])
            cf = self.gp.CameraFile()
            cam.file_get(folder, main, self.gp.GP_FILE_TYPE_NORMAL, cf, self._ctx)
            cf.save(dest)
            return self._with_raw_peer(cam, folder, main, dest)
        finally:
            self._set_choice(key, RELEASE_LABELS)

    def _wait_new_file(self, folder: str, before, timeout: int) -> Optional[str]:
        """等事件或轮询目录出现新文件（5D2 常先写完卡再发事件，事件会丢）。"""
        cam = self._open()
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                cam.wait_for_event(500, self._ctx)
            except Exception:
                time.sleep(0.3)
            try:
                names = [str(n[0]) for n in cam.folder_list_files(folder, self._ctx)]
            except Exception:
                names = []
            new = [n for n in names if n not in before]
            if new:
                time.sleep(0.3)  # 让机身把文件写完
                return new[-1]
        return None

    def _fetch_newest(self, path: str, before_no: int = 0, timeout: Optional[int] = None):
        """按快门前最大文件号判断有没有新图，有就取回（CLI 后端同名方法的等价物）。"""
        folder, names = self._list_files()
        import re
        nums = [(int(m.group(1)), n) for n in names for m in [re.search(r"(\d+)", n)] if m]
        nums.sort()
        if nums and nums[-1][0] > before_no:
            name = nums[-1][1]
            dest = self._dest_for(path, os.path.splitext(name)[1])
            cf = self.gp.CameraFile()
            self._open().file_get(folder, name, self.gp.GP_FILE_TYPE_NORMAL, cf, self._ctx)
            cf.save(dest)
            return [dest]
        # 还没编号信息就等一会儿新文件
        new = self._wait_new_file(folder, names, timeout or 5)
        if not new:
            return []
        dest = self._dest_for(path, os.path.splitext(new)[1])
        cf = self.gp.CameraFile()
        self._open().file_get(folder, new, self.gp.GP_FILE_TYPE_NORMAL, cf, self._ctx)
        cf.save(dest)
        return [dest]

    # ---------- 概要 ----------
    def summary(self) -> dict:
        out = {}
        for name, key in (("cameramodel", "model"), ("serialnumber", "serial_number"),
                          ("batterylevel", "battery_level"), ("shuttercounter", "number_of_shots_taken"),
                          ("manufacturer", "manufacturer"), ("deviceversion", "device_version")):
            k = self.find_key(name)
            if not k:
                continue
            try:
                out[key] = self.get_config(k).current
            except GPhotoError:
                pass
        return out
