"""gphoto2 的薄封装：所有相机交互都走这里（便于替换/模拟/测试）。"""
from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from typing import Optional

ENV_BIN = "FENGNIAO_GPHOTO2"
DEFAULT_BIN = "gphoto2"


class GPhotoError(RuntimeError):
    pass


@dataclass
class ConfigValue:
    key: str
    label: str = ""
    type: str = ""
    current: str = ""
    readonly: bool = False
    choices: dict = field(default_factory=dict)  # int -> label


class Camera:
    def __init__(self, binary: Optional[str] = None, timeout: int = 180, locale_c: bool = True):
        self.binary = binary or os.environ.get(ENV_BIN) or DEFAULT_BIN
        self.timeout = timeout
        self.locale_c = locale_c  # 强制 LC_ALL=C —— gphoto2 中文报错里没有 "error" 字样

    # ---------- 基础 ----------
    def _env(self):
        env = os.environ.copy()
        if self.locale_c:
            env["LC_ALL"] = "C"
            env["LANG"] = "C"
        return env

    def run(self, *args, check: bool = False, timeout: Optional[int] = None):
        try:
            p = subprocess.run(
                [self.binary, *args],
                capture_output=True, text=True, timeout=timeout or self.timeout, env=self._env(),
            )
        except FileNotFoundError:
            raise GPhotoError(f"找不到 gphoto2 可执行文件：{self.binary}（先 brew install gphoto2 / apt install gphoto2）")
        except subprocess.TimeoutExpired:
            raise GPhotoError(f"gphoto2 超时（{' '.join(args)}）")
        out = (p.stdout or "") + (p.stderr or "")
        if check and p.returncode != 0:
            raise GPhotoError(f"gphoto2 {' '.join(args)} 失败(rc={p.returncode}): {out.strip()[-300:]}")
        return p.returncode, out

    # ---------- 探测 ----------
    def detect(self):
        """返回 [{'model':..., 'port':...}]；只看退出码，不猜输出文本。"""
        rc, out = self.run("--auto-detect", timeout=60)
        cams = []
        if rc != 0:
            return cams
        for line in out.splitlines():
            line = line.rstrip()
            m = re.match(r"^\s*(.+?)\s{2,}((?:usb|serial):\S+)\s*$", line)
            if m:
                cams.append({"model": m.group(1).strip(), "port": m.group(2).strip()})
        return cams

    def online(self) -> bool:
        return bool(self.detect())

    def version(self) -> str:
        rc, out = self.run("--version", timeout=30)
        return out.strip().splitlines()[0] if out.strip() else "unknown"

    def list_config(self):
        rc, out = self.run("--list-config", timeout=60)
        if rc != 0:
            return []
        return [l.strip() for l in out.splitlines() if l.strip().startswith("/")]

    def find_key(self, *names) -> Optional[str]:
        """按参数名（如 shutterspeed / aperture）或完整路径找 key。"""
        paths = self.list_config()
        for name in names:
            for p in paths:
                if p == name or p.endswith("/" + name):
                    return p
        return None

    def get_config(self, key: str) -> ConfigValue:
        rc, out = self.run("--get-config", key, timeout=60)
        if rc != 0:
            raise GPhotoError(f"读不到参数 {key}: {out.strip()[-200:]}")
        cv = ConfigValue(key=key)
        for line in out.splitlines():
            m = re.match(r"Label:\s*(.*)", line)
            if m:
                cv.label = m.group(1).strip()
                continue
            m = re.match(r"Type:\s*(.*)", line)
            if m:
                cv.type = m.group(1).strip()
                continue
            m = re.match(r"Current:\s*(.*)", line)
            if m:
                cv.current = m.group(1).strip()
                continue
            m = re.match(r"Readonly:\s*(.*)", line)
            if m:
                cv.readonly = m.group(1).strip().lower().startswith("y")
                continue
            m = re.match(r"Choice:\s*(\d+)(?:\s+(.*))?", line)
            if m:
                cv.choices[int(m.group(1))] = (m.group(2) or "").strip()
        return cv

    def set_config(self, key: str, value) -> bool:
        rc, _ = self.run("--set-config", f"{key}={value}", timeout=60)
        return rc == 0

    # ---------- 拍摄 ----------
    def capture(self, path: str, download: bool = True, timeout: Optional[int] = None):
        """拍一张。download=True 时回传文件，返回实际生成的文件列表（处理 %C 双格式）。

        5D2 真机 --capture-image-and-download 常报 PTP Device Busy，故失败后回退到
        eosremoterelease 半按→全按 + --wait-event-and-download。
        """
        if not download:
            if getattr(self, "_prefer_release", False):
                got = self._capture_eos_release(path, download=False, timeout=timeout)
                if got is not None:
                    return []
            try:
                self.run("--capture-image", check=True, timeout=timeout)
                return []
            except GPhotoError:
                if self._capture_eos_release(path, download=False, timeout=timeout) is None:
                    raise
                return []
        directory = os.path.dirname(os.path.abspath(path)) or "."
        os.makedirs(directory, exist_ok=True)
        before = set(os.listdir(directory))
        if not getattr(self, "_prefer_release", False):
            try:
                self.run("--capture-image-and-download", "--filename", path, "--force-overwrite",
                         check=True, timeout=timeout)
                after = set(os.listdir(directory))
                created = sorted(os.path.join(directory, name) for name in (after - before))
                if not created and os.path.exists(path):
                    created = [path]
                return created
            except GPhotoError:
                pass
        created = self._capture_eos_release(path, download=True, timeout=timeout)
        if created is None:
            raise GPhotoError("拍摄失败：capture-image-and-download 与 eosremoterelease 两条路都不行")
        if created:
            self._prefer_release = True  # 这台机身 capture-image 走不通，后续直接走遥控快门
        return created

    def _set_choice(self, key: str, candidates) -> bool:
        """按候选值依次尝试（真机标签因机型/语言而异：Press Full / Press Full MF / 编号）。"""
        for v in candidates:
            if self.set_config(key, v):
                return True
        return False

    def _last_file_number(self) -> int:
        rc, out = self.run("--list-files", timeout=60)
        nums = [int(m.group(1)) for m in re.finditer(r"#(\d+)\s+\S+", out)]
        return max(nums) if nums else 0

    def _fetch_newest(self, path: str, before_no: int = 0, timeout: Optional[int] = None):
        """等事件下载，等不到就取卡上新出的那张（before_no 为按快门前最大文件号）。"""
        directory = os.path.dirname(os.path.abspath(path)) or "."
        os.makedirs(directory, exist_ok=True)
        before = set(os.listdir(directory))
        try:
            self.run("--wait-event-and-download=3s", "--filename", path, "--force-overwrite",
                     timeout=timeout or 120)
        except GPhotoError:
            pass
        after = set(os.listdir(directory))
        created = sorted(os.path.join(directory, n) for n in (after - before))
        if not created and os.path.exists(path):
            created = [path]
        if not created:
            after_no = self._last_file_number()
            if after_no > before_no:
                self.run("--get-file", str(after_no), "--filename", path, "--force-overwrite",
                         check=True, timeout=timeout or 120)
                after2 = set(os.listdir(directory))
                created = sorted(os.path.join(directory, n) for n in (after2 - before))
        return created

    def _capture_eos_release(self, path: str, download: bool, timeout: Optional[int] = None):
        """佳能 EOS 遥控快门路径；相机没暴露 eosremoterelease 时返回 None（交给上层报原错）。"""
        key = self.find_key("eosremoterelease")
        if not key:
            return None
        if not self._set_choice(key, ("Press Half MF", "Press Half AF", "Press Half", "3", "1")):
            return None
        time.sleep(0.4)
        before_no = 0
        if download:
            try:
                before_no = self._last_file_number()
            except GPhotoError:
                before_no = 0
        if not self._set_choice(key, ("Press Full MF", "Press Full AF", "Press Full", "4", "2")):
            return None
        try:
            time.sleep(0.2)
            if not download:
                return []
            return self._fetch_newest(path, before_no=before_no, timeout=timeout)
        finally:
            self._set_choice(key, ("Release Full", "Release", "7"))

    def preview(self, path: str):
        """实时取景小图。佳能 EOS 需先开 eventmode=1（PTP 取景），且取景产物常带 thumb_ 前缀。"""
        directory = os.path.dirname(os.path.abspath(path)) or "."
        os.makedirs(directory, exist_ok=True)
        before = set(os.listdir(directory))
        em = self.find_key("eventmode")
        if em:
            self.set_config(em, 1)
        vf = self.find_key("viewfinder")
        if vf:
            self.set_config(vf, 1)
        self.run("--capture-preview", "--filename", path, "--force-overwrite", check=True, timeout=60)
        after = set(os.listdir(directory))
        created = sorted(os.path.join(directory, n) for n in (after - before))
        if os.path.exists(path):
            return path
        if created:
            return created[0]
        thumb = os.path.join(directory, "thumb_" + os.path.basename(path))
        return thumb if os.path.exists(thumb) else None

    def summary(self) -> dict:
        rc, out = self.run("--summary", timeout=60)
        info = {}
        if rc != 0:
            return info
        for line in out.splitlines():
            m = re.match(r"^\s*([A-Za-z][A-Za-z /]*?):\s*(.+)$", line)
            if not m:
                continue
            k, v = m.group(1).strip().lower(), m.group(2).strip()
            if k in ("model", "serial number", "battery level", "number of shots taken", "manufacturer", "device version"):
                info[k.replace(" ", "_")] = v
        return info


def open_camera(binary: Optional[str] = None):
    """挑后端：默认 python-gphoto2（一个进程一个持久会话，配置读写/拍摄快很多）；
    没装 python-gphoto2、或它看不到相机时退回 gphoto2 CLI。

    想强制走 CLI（调试/测试 mock）：设 FENGNIAO_BACKEND=cli，或设 FENGNIAO_GPHOTO2。
    """
    if binary or os.environ.get(ENV_BIN) or os.environ.get("FENGNIAO_BACKEND", "").lower() == "cli":
        return Camera(binary=binary)
    try:
        from .pgcam import PgCamera
        pg = PgCamera()
    except GPhotoError:
        return Camera()
    except Exception:
        return Camera()
    try:
        if pg.online():
            return pg
        pg.close()
    except Exception:
        pass
    return Camera()


def ffmpeg_bin():
    return os.environ.get("FENGNIAO_FFMPEG") or shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"


def have_ffmpeg() -> bool:
    return os.path.exists(ffmpeg_bin())


def sleep_until(deadline: float, stop_event=None):
    while True:
        remain = deadline - time.time()
        if remain <= 0:
            return
        if stop_event is not None and stop_event.is_set():
            return
        time.sleep(min(remain, 0.25))
