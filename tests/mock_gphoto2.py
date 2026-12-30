#!/usr/bin/env python3
"""假 gphoto2：状态保存在 $MOCK_GPHOTO_STATE（JSON），用于离线测试整个 CLI/闭环/延时。

只实现本项目用到的命令：
  --auto-detect  --list-config  --get-config KEY  --set-config KEY=VAL
  --capture-image(-and-download) --capture-preview --summary --version
"""
import json
import math
import os
import sys

STATE_FILE = os.environ.get("MOCK_GPHOTO_STATE", "/tmp/mock_gphoto_state.json")
ONLINE = os.environ.get("MOCK_ONLINE", "1") == "1"
MODEL = os.environ.get("MOCK_MODEL", "Canon EOS 5D Mark II")

DEFAULT_STATE = {
    "/main/capturesettings/shutterspeed": "1/125",
    "/main/capturesettings/aperture": "5.6",
    "/main/capturesettings/iso": "400",
    "/main/capturesettings/autoexposuremode": "Manual",
    "/main/capturesettings/exposurecompensation": "0",
    "/main/capturesettings/whitebalance": "Auto",
    "/main/capturesettings/colortemperature": "5200",
    "/main/capturesettings/imagequality": "L",
    "/main/actions/viewfinder": "0",
    "/main/settings/eventmode": "0",
    "/main/actions/eosremoterelease": "None",
    "/main/status/model": MODEL,
    "/main/status/serialnumber": "1234567890",
}

SCHEMA = {
    "/main/capturesettings/shutterspeed": {
        "label": "Shutter Speed", "type": "RADIO",
        "choices": ["BULB", "30", "25", "20", "15", "13", "10", "8", "6", "5", "4", "3.2", "2.5",
                    "2", "1.6", "1.3", "1", "0.8", "0.6", "0.5", "0.4", "0.3", "1/4", "1/5", "1/6",
                    "1/8", "1/10", "1/13", "1/15", "1/20", "1/25", "1/30", "1/40", "1/50", "1/60",
                    "1/80", "1/100", "1/125", "1/160", "1/200", "1/250", "1/320", "1/400", "1/500",
                    "1/640", "1/800", "1/1000", "1/1250", "1/1600", "1/2000", "1/2500", "1/3200",
                    "1/4000", "1/5000", "1/6400", "1/8000"],
    },
    "/main/capturesettings/aperture": {
        "label": "Aperture", "type": "RADIO",
        "choices": ["2.8", "3.2", "3.5", "4", "4.5", "5", "5.6", "6.3", "7.1", "8", "9", "10",
                    "11", "13", "14", "16", "18", "20", "22"],
    },
    "/main/capturesettings/iso": {
        "label": "ISO Speed", "type": "RADIO",
        "choices": ["100", "125", "160", "200", "250", "320", "400", "500", "640", "800", "1000",
                    "1250", "1600", "2000", "2500", "3200", "4000", "5000", "6400", "12800"],
    },
    "/main/capturesettings/autoexposuremode": {
        "label": "Canon Auto Exposure Mode", "type": "RADIO",
        "choices": ["P", "TV", "AV", "Manual", "Bulb"],
    },
    "/main/capturesettings/exposurecompensation": {
        "label": "Exposure Compensation", "type": "RADIO",
        "choices": ["-2", "-1 2/3", "-1 1/3", "-1", "-2/3", "-1/3", "0", "+1/3", "+2/3",
                    "+1", "+1 1/3", "+1 2/3", "+2"],
    },
    "/main/capturesettings/whitebalance": {
        "label": "WhiteBalance", "type": "RADIO",
        "choices": ["Auto", "Daylight", "Cloudy", "Tungsten", "Fluorescent", "Flash", "Manual",
                    "Shadow", "Color Temperature"],
    },
    "/main/capturesettings/colortemperature": {
        "label": "Color Temperature", "type": "RADIO",
        "choices": [str(k) for k in range(2500, 10001, 100)],
    },
    "/main/capturesettings/imagequality": {
        "label": "Image Quality", "type": "RADIO",
        "choices": ["RAW", "L", "M", "S", "RAW + L"],
    },
    "/main/actions/viewfinder": {"label": "Canon EOS Viewfinder", "type": "TOGGLE", "choices": ["0", "1"]},
    "/main/settings/eventmode": {"label": "事件场景模式", "type": "TEXT"},
    "/main/actions/eosremoterelease": {
        "label": "Canon EOS Remote Release", "type": "RADIO",
        "choices": ["None", "Press Half AF", "Press Full AF", "Press Half MF", "Press Full MF",
                    "Release Half", "Release Full", "Release"],
    },
    "/main/status/model": {"label": "Model", "type": "TEXT"},
    "/main/status/serialnumber": {"label": "Serial Number", "type": "TEXT"},
}


def load():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE) as fh:
            st = json.load(fh)
    else:
        st = {}
    for k, v in DEFAULT_STATE.items():
        st.setdefault(k, v)
    return st


def save(st):
    with open(STATE_FILE, "w") as fh:
        json.dump(st, fh, ensure_ascii=False)


def fail(msg: str, code: int = 1):
    print(f"*** Error ***\n{msg}", file=sys.stderr)
    sys.exit(code)


def parse_seconds(label):
    s = label.lower().strip()
    if "bulb" in s or "auto" in s:
        return None
    if "/" in s:
        a, b = s.split("/")
        return float(a) / float(b)
    return float(s)


def brightness(st):
    sec = parse_seconds(st["/main/capturesettings/shutterspeed"]) or 1 / 125
    ap = float(st["/main/capturesettings/aperture"])
    iso = float(st["/main/capturesettings/iso"])
    lum = 0.45 * (sec / (1 / 125)) * (iso / 400) * ((5.6 / ap) ** 2)
    return max(0.0, min(1.0, lum))


def write_jpeg(path, lum):
    from PIL import Image
    v = int(max(0, min(255, round(lum * 255))))
    img = Image.new("RGB", (64, 48), (v, v, v))
    img.save(path, "JPEG", quality=90)


def main():
    args = sys.argv[1:]
    if "--version" in args:
        print("gphoto2 2.5.32 (mock)")
        return
    if "--auto-detect" in args:
        print("Model                          Port")
        print("----------------------------------------------------------")
        if ONLINE:
            print(f"{MODEL}         usb:001,003")
        return
    if not ONLINE:
        fail("无法检测到任何相机")
    st = load()
    if "--list-config" in args:
        for k in st:
            print(k)
        return
    if "--get-config" in args:
        key = args[args.index("--get-config") + 1]
        if key not in st:
            fail(f"Property '{key}' not found")
        sch = SCHEMA.get(key, {"label": key, "type": "TEXT"})
        print(f"Label: {sch['label']}")
        print(f"Type: {sch['type']}")
        print(f"Current: {st[key]}")
        print("Printable: 1")
        print("Readonly: 0")
        for i, c in enumerate(sch.get("choices", [])):
            print(f"Choice: {i} {c}")
        return
    if "--set-config" in args:
        kv = args[args.index("--set-config") + 1]
        if "=" not in kv:
            fail("bad --set-config")
        key, val = kv.split("=", 1)
        if key not in st:
            fail(f"Property '{key}' not found")
        choices = SCHEMA.get(key, {}).get("choices")
        if choices:
            if val.isdigit() and int(val) < len(choices) and val not in choices:
                val = choices[int(val)]
            elif val not in choices:
                fail(f"Value '{val}' not in choices for {key}")
        st[key] = val
        save(st)
        return
    if "--capture-image-and-download" in args:
        if os.environ.get("MOCK_BUSY") == "1":
            fail("Canon EOS Full-Press failed (0x2019: PTP Device Busy)")
        name = args[args.index("--filename") + 1].replace("%C", "jpg")
        os.makedirs(os.path.dirname(os.path.abspath(name)) or ".", exist_ok=True)
        write_jpeg(name, brightness(st))
        print(f"Saving file as {name}")
        return
    if "--capture-image" in args:
        if os.environ.get("MOCK_BUSY") == "1":
            fail("Canon EOS Full-Press failed (0x2019: PTP Device Busy)")
        print("Capturing to card")
        return
    if any(a.startswith("--wait-event-and-download") for a in args):
        if os.environ.get("MOCK_NO_EVENT") == "1":
            return  # 模拟事件已错过：不产生文件
        if st.get("/main/actions/eosremoterelease") not in ("Press Full MF", "Press Full AF", "Press Full",
                                                            "Release Full", "Release"):
            fail("wait-event-and-download: shutter not pressed via eosremoterelease")
        name = args[args.index("--filename") + 1].replace("%C", "jpg")
        os.makedirs(os.path.dirname(os.path.abspath(name)) or ".", exist_ok=True)
        write_jpeg(name, brightness(st))
        print(f"Saving file as {name}")
        return
    if "--capture-preview" in args:
        name = args[args.index("--filename") + 1].replace("%C", "jpg")
        os.makedirs(os.path.dirname(os.path.abspath(name)) or ".", exist_ok=True)
        # 真机 5D2 取景产物带 thumb_ 前缀，mock 照此模拟
        d, b = os.path.split(os.path.abspath(name))
        write_jpeg(os.path.join(d, "thumb_" + b), brightness(st))
        return
    if "--list-files" in args:
        print("#1   IMG_0001.JPG               rd  5000 KB image/jpeg 946684902")
        return
    if "--get-file" in args:
        name = args[args.index("--filename") + 1].replace("%C", "jpg")
        os.makedirs(os.path.dirname(os.path.abspath(name)) or ".", exist_ok=True)
        write_jpeg(name, brightness(st))
        print(f"Saving file as {name}")
        return
    if "--summary" in args:
        print("Camera summary:")
        print(f"  Model: {MODEL}")
        print("  Manufacturer: Canon Inc.")
        print("  Serial Number: 1234567890")
        print("  Battery Level: 87%")
        return
    if "--get-last-image" in args:
        name = args[args.index("--get-last-image") + 1].replace("%C", "jpg")
        write_jpeg(name, brightness(st))
        print(f"Saving file as {name}")
        return
    fail("mock: unsupported args " + " ".join(args))


if __name__ == "__main__":
    main()
