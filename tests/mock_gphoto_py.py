"""假的 python-gphoto2 模块：给 PgCamera 的离线测试用。

只实现 PgCamera 用到的那一小片接口（Camera / CameraFile / CameraFilePath / Context / 常量），
行为对齐真机 5D2：capture() 在 MOCK_BUSY=1 时报 -110；eosremoterelease 的 Press Full 才出新文件；
实时取景要 eventmode=1；shutterspeed 在非 Manual 档只有 auto 一个选项。
"""
import os
import time

__version__ = "mock-1.0"

GP_CAPTURE_IMAGE = 0
GP_FILE_TYPE_NORMAL = 1
GP_EVENT_FILE_ADDED = 2
GP_WIDGET_WINDOW = 0
GP_WIDGET_SECTION = 1
GP_WIDGET_TEXT = 2
GP_WIDGET_RANGE = 3
GP_WIDGET_TOGGLE = 4
GP_WIDGET_RADIO = 5
GP_WIDGET_MENU = 6
GP_WIDGET_BUTTON = 7
GP_WIDGET_DATE = 8

_PATHS = {
    "/main/capturesettings": ["aperture", "iso", "shutterspeed", "autoexposuremode",
                              "exposurecompensation", "whitebalance", "imagequality", "imageformat"],
    "/main/settings": ["eosremoterelease", "eventmode", "eoszoom"],
    "/main/status": ["cameramodel", "serialnumber", "batterylevel", "shuttercounter",
                     "lensname", "storagespace", "deviceversion", "manufacturer"],
}

_CHOICES = {
    "autoexposuremode": ["P", "TV", "AV", "Manual", "Bulb"],
    "aperture": ["4", "5.6", "8"],
    "shutterspeed_manual": ["1/8", "1/15", "1/30", "1/60", "1/125"],
    "iso": ["100", "200", "400", "800", "1600"],
    "exposurecompensation": ["0"],
    "whitebalance": ["Auto", "Daylight"],
    "imagequality": ["Fine", "Normal"],
    "imageformat": ["L", "M", "S", "RAW + L"],
    "eosremoterelease": ["None", "Press Half MF", "Press Full MF", "Release Full"],
}

_TYPES = {
    "eventmode": GP_WIDGET_TOGGLE,
    "eoszoom": GP_WIDGET_TEXT,
    "cameramodel": GP_WIDGET_TEXT,
    "serialnumber": GP_WIDGET_TEXT,
    "batterylevel": GP_WIDGET_TEXT,
    "shuttercounter": GP_WIDGET_TEXT,
    "lensname": GP_WIDGET_TEXT,
    "storagespace": GP_WIDGET_TEXT,
    "deviceversion": GP_WIDGET_TEXT,
    "manufacturer": GP_WIDGET_TEXT,
}


class Context:
    pass


class CameraFile:
    def __init__(self):
        self.data = b""

    def save(self, path):
        with open(path, "wb") as fh:
            fh.write(self.data or (b"\xff\xd8" + b"0" * 300))

    def get_data_and_size(self):
        """真接口返回 memoryview（指向 CameraFile 内部缓冲，file 释放后失效）。"""
        return memoryview(self.data or (b"\xff\xd8" + b"0" * 300))


class CameraFilePath:
    def __init__(self, folder, name):
        self.folder = folder
        self.name = name
        self.type = 0


class Widget:
    def __init__(self, name, camera=None):
        self.name = name
        self._camera = camera
        self.children = []

    # 真 gp 的 Widget 接口里 PgCamera 用到的部分
    def get_name(self):
        return self.name

    def count_children(self):
        return len(self.children)

    def get_child(self, i):
        return self.children[i]

    def _spec(self):
        return self._camera._spec(self.name)

    def get_label(self):
        return self.name.capitalize()

    def get_type(self):
        return _TYPES.get(self.name, GP_WIDGET_RADIO)

    def get_readonly(self):
        return self.get_type() == GP_WIDGET_TEXT

    def get_value(self):
        return self._camera.config[self.name]

    def set_value(self, v):
        s = str(v)
        ch = self._get_choices()
        if ch and s not in ch:
            raise ValueError(f"bad choice {v!r}")
        if not ch and self.get_type() == GP_WIDGET_TOGGLE and s not in ("0", "1"):
            raise ValueError("toggle needs 0/1")
        self._camera.config[self.name] = s

    def _get_choices(self):
        if self.name == "shutterspeed":
            manual = str(self._camera.config["autoexposuremode"]).lower().startswith("manual")
            return _CHOICES["shutterspeed_manual"] if manual else ["auto"]
        return _CHOICES.get(self.name, [])

    def count_choices(self):
        return len(self._get_choices())

    def get_choice(self, i):
        return self._get_choices()[i]


class Camera:
    def __init__(self):
        self.config = {
            "cameramodel": "Canon EOS 5D Mark II",
            "serialnumber": "mock0000000000001",
            "batterylevel": "87%",
            "shuttercounter": "10",
            "lensname": "EF24-105mm f/4L IS USM",
            "storagespace": "10G",
            "deviceversion": "3-2.1.2",
            "manufacturer": "Canon Inc.",
            "autoexposuremode": "AV",
            "aperture": "5.6",
            "shutterspeed": "auto",
            "iso": "400",
            "exposurecompensation": "0",
            "whitebalance": "Auto",
            "imagequality": "Fine",
            "imageformat": "L",
            "eosremoterelease": "None",
            "eventmode": "0",
            "eoszoom": "0",
        }
        self.files = ["IMG_0001.JPG", "IMG_0002.JPG"]
        self.folder = "/store_00010001/DCIM/100EOS5D"

    # ---- 会话 ----
    def init(self, ctx=None):
        pass

    def exit(self, ctx=None):
        pass

    @staticmethod
    def autodetect():
        if os.environ.get("MOCK_ONLINE", "1") == "1":
            return [("Canon EOS 5D Mark II", "usb:003,008")]
        return []

    # ---- 配置树 ----
    def _spec(self, name):
        return {"value": self.config[name]}

    def get_config(self, ctx=None):
        root = Widget("main", self)
        for section, names in _PATHS.items():
            sec = Widget(section.split("/")[-1], self)
            for n in names:
                sec.children.append(Widget(n, self))
            root.children.append(sec)
        return root

    def _widget_for(self, name):
        base = name.rstrip("/").split("/")[-1]
        if base not in self.config:
            raise RuntimeError(f"[-2] Bad parameters: {name}")
        return Widget(base, self)

    def get_single_config(self, name, ctx=None):
        return self._widget_for(name)

    def set_single_config(self, name, widget, ctx=None):
        base = name.rstrip("/").split("/")[-1]
        self._widget_for(name)  # 不存在的名字照样报错
        v = str(widget.get_value())
        self.config[base] = v
        if base == "eosremoterelease" and "Press Full" in v:
            self._new_file()

    # ---- 目录/文件 ----
    def _new_file(self):
        n = len(self.files) + 1
        jpg = f"IMG_{n:04d}.JPG"
        self.files.append(jpg)
        if str(self.config.get("imageformat", "")).startswith("RAW"):
            # RAW+L：同一张既出 .CR2 又出 .JPG（真机就是这样）
            self.files.append(f"IMG_{n:04d}.CR2")
        return jpg

    def folder_list_folders(self, base, ctx=None):
        return [("100EOS5D", "EOS5D")]

    def folder_list_files(self, folder, ctx=None):
        return [(n, None) for n in self.files]

    def file_get(self, folder, name, kind, camera_file, ctx=None):
        camera_file.data = b"\xff\xd8" + name.encode() + b"0" * 250

    def wait_for_event(self, ms, ctx=None):
        time.sleep(min(ms, 30) / 1000.0)
        return [0, None]

    # ---- 拍摄/取景 ----
    def capture(self, kind, ctx=None):
        if os.environ.get("MOCK_BUSY", "0") == "1":
            raise RuntimeError("[-110] I/O in progress")
        name = self._new_file()
        return CameraFilePath(self.folder, name)

    def capture_preview(self):
        if self.config["eventmode"] != "1":
            raise RuntimeError("[-1] no liveview (eventmode off)")
        cf = CameraFile()
        cf.data = b"\xff\xd8\xff\xe0" + b"prev" * 100 + b"\xff\xd9"
        return cf
