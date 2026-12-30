"""场景预设（跨品牌）：根据相机实际暴露的 config key 和 choices 解析数值。

设计要点：预设里写的是「语义值」（如 shutter="1/125"、aperture=5.6、mode="M"），
真正落到相机时按当前机型的 choices 标签做匹配，匹配不上就跳过并如实报告，
这样同一套预设能用在佳能 EOS / 尼康 / 索尼等不同 PTP 实现上。
"""
from __future__ import annotations

from . import util

# 语义键 -> 可能的 config key 名（按优先级）
ALIASES = {
    "mode": ["autoexposuremode", "exposuremode", "expprogram", "capturemode", "autoexposuremodedial"],
    "shutter": ["shutterspeed", "shutter"],
    "aperture": ["aperture", "fnumber"],
    "iso": ["iso", "isospeed"],
    "ec": ["exposurecompensation", "expcompensation"],
    "wb": ["whitebalance"],
    "colortemp": ["colortemperature"],
    "drive": ["drivemode", "capturemode"],
    "quality": ["imageformat", "imagequality"],
}

SCENES = {
    "bird": {
        "mode": "M", "shutter": "1/1000", "aperture": 5.6, "iso": 400,
        "notes": [
            "机身上把对焦模式设 AI SERVO、驱动模式设高速连拍",
            "联机触发有秒级延迟，飞版靠预判位置，别指望远程追焦",
        ],
    },
    "moon": {
        "mode": "M", "shutter": "1/125", "aperture": 8, "iso": 200,
        "notes": [
            "Looney 11 法则：f/8~f/11 · 1/125 · ISO 100~200",
            "机身上改点测光对准月面；评估测光会被大片夜空拉偏把月亮曝爆",
        ],
    },
    "stars": {
        "mode": "M", "shutter": "20", "aperture": 2.8, "iso": 3200, "wb": "Color Temperature", "colortemp": 3800,
        "notes": [
            "镜头手动对焦 ∞ 再回收一点；机身关『长曝光降噪』，否则每张后多等一个黑场",
            "曝光时间上限 500/焦距（24mm→20s，50mm→10s），再长星星拖线",
            "5D2 这类老机身 ISO 别超 3200；拍完用 `stack stars` 堆栈降噪",
        ],
    },
    "snow": {
        "mode": "Av", "aperture": 8, "iso": 400, "ec": 1.3, "wb": "Color Temperature", "colortemp": 6500,
        "notes": [
            "雪天相机自动测光会欠曝 1~1.3 档、偏蓝；补偿后用 `auto` 闭环复核亮度",
        ],
    },
    "portrait": {
        "mode": "Av", "aperture": 2.8, "iso": 400, "wb": "Auto",
        "notes": [
            "别走闭环测光（人脸/背景亮暗差会把平均值拉偏）",
            "远程对焦只能粗步进：先在机身 AF 合焦再切 MF",
        ],
    },
    "traffic": {
        "mode": "M", "shutter": "2", "aperture": 8, "iso": 100, "wb": "Auto",
        "notes": ["夜景车流/光轨：快门 1-4s，延时用 interval = 快门 + ~1s"],
    },
}


# ---------- 数值解析 ----------
def _parse(kind: str, label: str):
    if kind == "shutter":
        return util.parse_seconds(label)
    if kind == "ec":
        return util.parse_ev(label)
    if kind in ("aperture", "iso", "colortemp"):
        return util.parse_number(label)
    return None


def resolve_choice(kind: str, desired, choices: dict):
    """在 choices {idx: label} 里挑最符合 desired 的标签；找不到返回 None。"""
    if not choices:
        return None
    labels = {i: str(l).strip() for i, l in choices.items()}

    if kind == "mode":
        want = util.normalize(str(desired))
        target_map = {
            "m": {"m", "manual"}, "av": {"av", "a", "aperturepriority", "aperture"},
            "tv": {"tv", "s", "shutterpriority", "shutter"}, "p": {"p", "program"},
        }
        for i, lab in labels.items():
            n = util.normalize(lab)
            if n == want or (want in target_map and n in target_map[want]):
                return lab
        # 再放宽：包含匹配（'Manual' in 'Manual (M)'）
        for i, lab in labels.items():
            if want and want in util.normalize(lab):
                return lab
        return None

    if kind == "wb":
        want = util.normalize(str(desired))
        for i, lab in labels.items():
            if util.normalize(lab) == want:
                return lab
        for i, lab in labels.items():
            if want and (want in util.normalize(lab) or util.normalize(lab) in want):
                return lab
        return None

    if kind == "quality":
        want = util.normalize(str(desired))
        for i, lab in labels.items():
            if util.normalize(lab) == want:
                return lab
        return None

    # 数值类：快门（按秒）、光圈、ISO、曝光补偿、色温
    dv = _parse(kind, desired) if not isinstance(desired, (int, float)) else float(desired)
    if dv is None:
        return None
    best, best_err = None, None
    for i, lab in labels.items():
        v = _parse(kind, lab)
        if v is None:
            continue
        if kind == "shutter":
            # 快门按 EV（log2）比，避免按绝对秒数时短门挤成一团
            err = abs(_log2(v) - _log2(dv)) if v > 0 and dv > 0 else 99
        else:
            err = abs(v - dv)
        if best_err is None or err < best_err:
            best, best_err = lab, err
    if best is None:
        return None
    tol = {"shutter": 0.25, "aperture": 0.15, "iso": 0.05, "ec": 0.07, "colortemp": 51}.get(kind, 0.1)
    return best if best_err is not None and best_err <= tol else None


def _log2(x: float) -> float:
    import math
    return math.log(x, 2)


def apply_preset(cam, scene: str, log=print, dry_run: bool = False):
    """把场景预设写到相机。返回 (applied: dict, skipped: list)。"""
    spec = SCENES.get(scene)
    if spec is None:
        raise KeyError(f"未知场景 {scene}；可用: {', '.join(SCENES)}")
    applied, skipped = {}, []
    for kind, desired in spec.items():
        if kind == "notes":
            continue
        key = cam.find_key(*ALIASES.get(kind, [kind]))
        if not key:
            skipped.append((kind, "相机没有这个参数"))
            continue
        try:
            cv = cam.get_config(key)
        except Exception as e:  # noqa: BLE001
            skipped.append((kind, f"读不到: {e}"))
            continue
        if cv.readonly:
            skipped.append((kind, "只读"))
            continue
        choice = resolve_choice(kind, desired, cv.choices)
        if cv.choices and choice is None:
            skipped.append((kind, f"没有匹配 {desired!r} 的选项（现有: {', '.join(list(cv.choices.values())[:8])}…）"))
            continue
        value = choice if cv.choices else desired
        if dry_run:
            applied[kind] = (key, value)
            log(f"  {key} = {value}（演练）")
            continue
        if cam.set_config(key, value):
            applied[kind] = (key, value)
            log(f"  {key} = {value}")
        else:
            skipped.append((kind, f"写入失败 {value!r}"))
    return applied, skipped
