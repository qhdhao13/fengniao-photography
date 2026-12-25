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
        """拍一张。download=True 时回传文件，返回实际生成的文件列表（处理 %C 双格式）。"""
        if not download:
            self.run("--capture-image", check=True, timeout=timeout)
            return []
        directory = os.path.dirname(os.path.abspath(path)) or "."
        os.makedirs(directory, exist_ok=True)
        before = set(os.listdir(directory))
        self.run("--capture-image-and-download", "--filename", path, "--force-overwrite",
                 check=True, timeout=timeout)
        after = set(os.listdir(directory))
        created = sorted(os.path.join(directory, name) for name in (after - before))
        if not created and os.path.exists(path):
            created = [path]
        return created

    def preview(self, path: str):
        """实时取景小图（必要时先开 viewfinder）。"""
        vf = self.find_key("viewfinder")
        if vf:
            self.set_config(vf, 1)
        self.run("--capture-preview", "--filename", path, "--force-overwrite", check=True, timeout=60)
        return path if os.path.exists(path) else None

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
