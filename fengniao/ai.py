#!/usr/bin/env python3
"""风鸟 AI：成片体检 + 自然语言意图 + 参数步进规划 + 可选大模型（纯标准库，不依赖 Tk）。

分工：
  analyze_photo(path)            一张成片的亮度/溢出/清晰度（给对话和调参用）
  classify(text)                 规则分意图（不联网也能用：「有点暗」「糊了」「重拍」「满意」）
  interpret(text, ctx, cfg)      规则优先；没命中再问大模型（DeepSeek 或本机 ollama），都没有就回帮助
  plan_ev_step / plan_shutter_step / plan_iso_step
                                 按相机给的实际 choices 走一档，返回新标签（到顶返回 None）
  load_llm_config()              找大模型：环境变量 DEEPSEEK_API_KEY > ~/.config/fengniao/ai.json > 本机 ollama

大模型配置（~/.config/fengniao/ai.json，可选）：
  {"provider": "deepseek", "api_key": "...", "base_url": "https://api.deepseek.com", "model": "deepseek-chat"}
  或 {"provider": "ollama", "model": "qwen2.5:7b", "url": "http://127.0.0.1:11434/api/chat"}
"""
from __future__ import annotations

import json
import os
import re
import urllib.request

from . import util

# ------------------------------------------------------------------ 照片体检
def analyze_photo(path: str) -> dict:
    """成片体检：中位/平均亮度、高光溢出、死黑、清晰度（中心 1/2 区拉普拉斯方差）。

    大 JPEG 先 draft 缩解（5D2 一张 5616x3744，全解要 0.5-1s，没必要）。
    """
    import numpy as np
    from PIL import Image

    with Image.open(path) as im0:
        try:
            im0.draft("RGB", (1400, 1000))
        except Exception:
            pass
        im = im0.convert("RGB")
    g = im.convert("L")
    h = g.resize((512, 512)).histogram()
    total = sum(h) or 1
    mean = sum(i * c for i, c in enumerate(h)) / total / 255.0
    acc, med = 0, 128
    for i, c in enumerate(h):
        acc += c
        if acc >= total / 2:
            med = i
            break
    a = np.asarray(g, dtype=float)
    hh, ww = a.shape
    c = a[hh // 4: 3 * hh // 4, ww // 4: 3 * ww // 4]
    if c.size < 16:
        sharp = 0.0
    else:
        lap = c[:-2, 1:-1] + c[2:, 1:-1] + c[1:-1, :-2] + c[1:-1, 2:] - 4 * c[1:-1, 1:-1]
        sharp = float(lap.var())
    return {
        "median": med / 255.0,
        "mean": mean,
        "clip_hi": sum(h[250:]) / total,
        "clip_lo": sum(h[:8]) / total,
        "sharp": round(sharp, 1),
        "size": im.size,
    }


# ------------------------------------------------------------------ 规则分意图
INTENTS = ("brighter", "darker", "blur", "retake", "shoot", "satisfied", "help", "chat", "set")

# 「把光圈设为 2.8」这类直接设参数的指令：参数名 → (中文名, 同义词)
SET_PARAMS = {
    "aperture": ("光圈", ("光圈", "aperture", "f值")),
    "shutterspeed": ("快门速度", ("快门速度", "快门", "曝光时间", "shutter")),
    "iso": ("ISO 感光度", ("iso", "感光度")),
    "exposurecompensation": ("曝光补偿", ("曝光补偿", "ev")),
    "imageformat": ("画质", ("画质", "imageformat", "分辨率")),
    "autoexposuremode": ("拍摄模式", ("拍摄模式", "autoexposuremode", "档位")),
}

# 拍摄模式/画质这类枚举值的中文 → 相机标签
MODE_ALIASES = {
    "manual": ("manual", "m", "手动", "手动档", "手动模式"),
    "av": ("av", "光圈优先", "a"),
    "tv": ("tv", "快门优先", "s"),
    "p": ("p", "程序", "程序自动", "自动"),
    "bulb": ("bulb", "b", "b门", "长曝"),
    "a_dep": ("a-dep", "景深优先"),
    "custom": ("custom", "自定义"),
}


def parse_set_command(text: str):
    """识别「把 X 设为 Y」类直接设参数的指令 → {"param","value"}；不像就 None。

    只认中等明确的形式（带参数关键词 + 数值/枚举），模糊说法留给 classify/大模型。
    """
    t = str(text or "").strip()
    low = t.lower()
    nospace = low.replace(" ", "")

    def after(kw):
        i = low.find(kw)
        return low[i + len(kw):] if i >= 0 else ""

    def first_num(s):
        m = re.search(r"[-+]?\d+(?:\.\d+)?", s)
        return m.group(0) if m else None

    if "光圈" in nospace:
        rest = after("光圈")
        v = first_num(rest)
        if v:
            return {"param": "aperture", "value": v.lstrip("+")}
    if "iso" in nospace or "感光度" in nospace:
        rest = after("iso") if "iso" in nospace else after("感光度")
        if "自动" in rest or "auto" in rest:
            return {"param": "iso", "value": "Auto"}
        v = first_num(rest)
        if v:
            return {"param": "iso", "value": v.lstrip("+")}
    if "快门" in nospace or "曝光时间" in nospace:
        rest = after("快门") if "快门" in nospace else after("曝光时间")
        m = re.search(r"(\d+\s*/\s*\d+|\d+(?:\.\d+)?)", rest)
        if m:
            return {"param": "shutterspeed", "value": m.group(0).replace(" ", "")}
    if "曝光补偿" in nospace or "ev" in nospace:
        rest = after("曝光补偿") if "曝光补偿" in nospace else after("ev")
        m = re.search(r"[-+]?\d+(?:\.\d+)?", rest)
        if m:
            return {"param": "exposurecompensation", "value": m.group(0)}
    if "画质" in nospace:
        rest = after("画质")
        m = re.search(r"(raw\s*\+?\s*[cls]?|c?[lms]|raw)", rest)
        if m:
            return {"param": "imageformat", "value": re.sub(r"\s+", "", m.group(0)).upper()}
    # 定性说法（不带数字）：光圈开大一点 / ISO 高一档 / 曝光补偿归零 / 快门快一点
    if "光圈" in nospace:
        rest = after("光圈")
        if "尽量" in rest and "大" in rest:
            return {"param": "aperture", "value": "最大"}
        for kw in ("最大", "最开", "全开", "最小", "最收", "收小", "开大", "大一点", "小一点", "大些", "小些"):
            if kw in rest:
                return {"param": "aperture", "value": kw}
    if "iso" in nospace or "感光度" in nospace:
        rest = after("iso") if "iso" in nospace else after("感光度")
        for kw in ("最高", "最低", "高一档", "低一档", "高一点", "低一点", "提高", "降低", "调高", "调低"):
            if kw in rest:
                return {"param": "iso", "value": kw}
    if "快门" in nospace:
        rest = after("快门")
        for kw in ("最快", "最短", "最慢", "最长", "快一点", "慢一点", "加快", "放慢", "快一档", "慢一档"):
            if kw in rest:
                return {"param": "shutterspeed", "value": kw}
    if "曝光补偿" in nospace:
        rest = after("曝光补偿")
        for kw in ("归零", "清零", "归0", "加一档", "减一档", "提一档", "降一档", "亮一点", "暗一点"):
            if kw in rest:
                return {"param": "exposurecompensation", "value": kw}
    mode_words = ("manual", "a-dep", "av", "tv", "bulb", "手动", "光圈优先", "快门优先", "程序", "b门")
    if "对焦" not in nospace and (
            "拍摄模式" in nospace or "档位" in nospace
            or ("档" in nospace and re.search(r"切到|调到|改成|设为|换到|换到|设成|换成|改为|转到", nospace))
            or any(w in nospace for w in mode_words)):
        rest = after("拍摄模式") if "拍摄模式" in nospace else nospace
        m = re.search(r"(?:切到|调到|改成|设为|换到|设成|换成|改为|转到)([a-z\u4e00-\u9fff]{1,6})", rest)
        if m:
            token = m.group(1)
        else:
            m2 = re.search(r"(manual|a-dep|av|tv|bulb|m|p|a|s|b|手动|光圈优先|快门优先|程序|b门)", rest)
            token = m2.group(1) if m2 else rest[:3]
        token = re.sub(r"(档|模式)$", "", token) or token
        return {"param": "autoexposuremode", "value": token}
    return None


def qualitative_value(param: str, value, current, choices):
    """把「最大 / 开大一点 / 高一档 / 归零」这类定性说法换成相机 choices 里的具体标签；认不出返回 None。"""
    v = str(value or "").strip().lower()
    ch = [str(c) for c in (choices or [])]
    if not v or not ch:
        return None

    def nums(parser):
        out = []
        for c in ch:
            if c.strip().lower() in ("auto", "a"):
                continue
            n = parser(c)
            if n is not None:
                out.append((n, c))
        out.sort()
        return out

    if param == "aperture":
        items = nums(util.parse_number)
        if not items:
            return None
        cur = util.parse_number(current) if current is not None else None
        if any(k in v for k in ("最大", "最开", "全开", "开到最大", "max")):
            return items[0][1]
        if any(k in v for k in ("最小", "最收", "min")):
            return items[-1][1]
        if cur is not None:
            idx = min(range(len(items)), key=lambda i: abs(items[i][0] - cur))
            if any(k in v for k in ("开大", "大一点", "大些", "大点")):
                return items[max(0, idx - 1)][1]
            if any(k in v for k in ("收小", "小一点", "小些", "小点", "缩小")):
                return items[min(len(items) - 1, idx + 1)][1]
        return None
    if param == "iso":
        items = nums(util.parse_number)
        if not items:
            return None
        if any(k in v for k in ("最高", "最大", "max")):
            return items[-1][1]
        if any(k in v for k in ("最低", "最小", "min")):
            return items[0][1]
        if any(k in v for k in ("高一点", "高一档", "提高", "大一点", "调高", "高些")):
            return plan_iso_step(current, ch, +1, "normal")
        if any(k in v for k in ("低一点", "低一档", "降低", "小一点", "调低", "低些")):
            return plan_iso_step(current, ch, -1, "normal")
        return None
    if param == "shutterspeed":
        items = nums(util.parse_seconds)
        if any(k in v for k in ("最快", "最短")):
            return items[0][1] if items else None
        if any(k in v for k in ("最慢", "最长")):
            return items[-1][1] if items else None
        if any(k in v for k in ("快一点", "快一档", "加快", "快些")):
            return plan_shutter_step(current, ch, -1, "normal")
        if any(k in v for k in ("慢一点", "慢一档", "放慢", "慢些")):
            return plan_shutter_step(current, ch, +1, "normal")
        return None
    if param == "exposurecompensation":
        items = nums(util.parse_ev)
        if not items:
            return None
        if any(k in v for k in ("归零", "清零", "归0", "变0", "回到0", "设零", "调零")):
            return min(items, key=lambda it: abs(it[0]))[1]
        if any(k in v for k in ("加一档", "提一档", "加一点", "亮一点", "提高", "加些")):
            return plan_ev_step(current, ch, +1, "normal")
        if any(k in v for k in ("减一档", "降一档", "暗一点", "降一点", "降低", "压一点")):
            return plan_ev_step(current, ch, -1, "normal")
        return None
    return None


def normalize_choice(param: str, value, choices) -> tuple:
    """把用户说的值映射到相机实际 choices 里的标签。返回 (标签 or None, 说明 or "")。

    对不上（例如这支镜头最大只有 f/4 却要 f/2.8）就返回 None 并说明原因——不许假装设成功。
    """
    choices = [str(c) for c in (choices or [])]
    v = str(value or "").strip()
    lbl = SET_PARAMS.get(param, (param,))[0]
    if not v:
        return None, "没说要设成多少"
    if not choices:
        return None, "读不到可选值（相机没连，或这个机型不给选单）"
    vlow = v.lower().strip()
    # 完全相等（忽略大小写/空格）
    for c in choices:
        if c.strip().lower() == vlow:
            return c, ""
    if param in ("aperture", "iso", "exposurecompensation"):
        if param == "iso" and vlow in ("auto", "自动", "a"):
            for c in choices:
                if c.strip().lower() == "auto":
                    return c, ""
        want = util.parse_number(v) if param != "exposurecompensation" else util.parse_ev(v)
        if want is None:
            return None, "没听懂这个数值：" + v
        vals = []
        for c in choices:
            n = util.parse_ev(c) if param == "exposurecompensation" else util.parse_number(c)
            if n is not None and not (param == "iso" and c.strip().lower() in ("auto", "a")):
                vals.append((n, c))
        if not vals:
            return None, "这个参数没有可用的数字档位"
        vals.sort()
        exact = [c for n, c in vals if abs(n - want) < 1e-6]
        if exact:
            return exact[0], ""
        lo, hi = vals[0], vals[-1]
        if param == "aperture" and want < lo[0]:
            return None, f"镜头最大光圈只到 f/{lo[0]:g}，设不了 f/{want:g}（可选 {lo[1]} ~ {hi[1]}）"
        if param == "aperture" and want > hi[0]:
            return None, f"最小光圈只到 f/{hi[0]:g}，设不了 f/{want:g}"
        if param == "iso" and (want < lo[0] or want > hi[0]):
            return None, f"ISO 范围是 {lo[1]} ~ {hi[1]}，设不了 {v}"
        nearest = min(vals, key=lambda it: abs(it[0] - want))
        return None, f"没有 {v} 这一档，最接近的是 {nearest[1]}（说「{lbl}设为{nearest[1]}」我就设）"
    if param == "shutterspeed":
        vv = v.lower()
        if re.fullmatch(r"\d+(?:\.\d+)?", vv) and float(vv) > 1 and "/" not in vv:
            want = 1.0 / float(vv)         # 说 "125" 就是 1/125 秒（不带 s 的整数都是分母）
        else:
            want = util.parse_seconds(vv)
        if want is None:
            return None, "没听懂这个快门值：" + v
        items = []
        for c in choices:
            s = util.parse_seconds(c)
            if s:
                items.append((s, c))
        if not items:
            return None, "这档下快门没有可选值（Av/Tv/P 档相机只给 auto）"
        exact = [c for s, c in items if abs(s - want) / max(s, 1e-6) < 0.02]
        if exact:
            return exact[0], ""
        nearest = min(items, key=lambda it: abs(it[0] - want))
        return None, f"没有 {v} 这一档，最接近的是 {nearest[1]}（说「{lbl}设为{nearest[1]}」我就设）"
    if param == "imageformat":
        key = re.sub(r"[^a-z+0-9]", "", vlow)
        for c in choices:
            if re.sub(r"[^a-z+0-9]", "", c.lower()) == key:
                return c, ""
        hits = [c for c in choices if key and key in re.sub(r"[^a-z+0-9]", "", c.lower())]
        if hits:
            return hits[0], f"「{v}」按 {hits[0]} 算"
        return None, f"画质没有「{v}」这一项（可选：{' / '.join(choices[:6])} …）"
    if param == "autoexposuremode":
        group = None
        for canon, al in MODE_ALIASES.items():
            if vlow == canon or vlow in al:
                group = al
                break
        alias = group or (vlow,)
        for c in choices:
            cl = c.strip().lower()
            if cl == vlow or cl in alias or any(a == cl for a in alias):
                return c, ""
        for c in choices:
            cl = c.strip().lower()
            if any(a and (a in cl or cl in a) for a in alias):
                return c, ""
        return None, f"没有「{v}」这个拍摄模式（可选：{' / '.join(choices[:8])}）"
    return None, "这个参数不支持直接设置"

_RULES = (
    ("satisfied", ("满意", "可以了", "就这样", "行了", "不错", "很好", "好了", "挺好", "完美", "够了", "停",
                   "ok", "okay", "good", "great", "done")),
    ("blur", ("模糊", "太糊", "糊了", "有点糊", "发虚", "虚了", "抖了", "手抖", "不清晰", "不清楚", "没对上焦",
              "失焦", "跑焦", "虚焦", "blurry", "blur", "out of focus")),
    ("retake", ("重拍", "再拍一张", "再来一张", "再拍一次", "重新拍", "再按一张", "retake", "again")),
    ("darker", ("太亮", "过亮", "过曝", "太白了", "白了", "偏亮", "亮过头", "太光", "压暗", "暗一点", "暗些",
                "降一点", "降低曝光", "太曝", "too bright", "overexposed", "darker", "brighten down")),
    ("brighter", ("太暗", "有点暗", "有些暗", "偏暗", "暗了", "暗一点", "太黑", "好黑", "死黑", "提亮", "亮一点",
                  "亮些", "再亮", "加曝光", "太黑", "too dark", "underexposed", "brighter", "brighten")),
    ("shoot", ("拍一张", "拍张", "按快门", "来一张", "拍吧", "shoot", "take a photo", "take a shot")),
    ("help", ("能干什么", "会什么", "怎么用", "帮助", "help")),
)


def classify(text: str):
    """规则分意图：(intent, amount)。amount = slight / normal / strong。分不出来返回 (None, 'normal')。"""
    t = str(text or "").strip()
    low = t.lower()
    if not low:
        return None, "normal"
    hit = None
    for intent, kws in _RULES:
        for k in kws:
            if k in low or k in t:
                hit = intent
                break
        if hit:
            break
    if hit is None:
        return None, "normal"
    if re.search(r"太|很|非常|严重|死了|much|way|really|super", t):
        amount = "strong"
    elif re.search(r"一点|稍微|有些|有点|些许|微|a bit|slight|a little", t):
        amount = "slight"
    else:
        amount = "normal"
    return hit, amount


_HELP = ("可以说：这张有点暗 / 太亮了 / 有点糊 / 重拍一张 / 拍一张 / 满意了。"
         "嫌亮嫌暗我会改曝光补偿（手动档改快门/ISO）再拍一张，嫌糊我会加快快门、提 ISO 再拍一张，拍完自动给你看。")


def _stock_reply(intent, amount):
    words = {"slight": "一点", "normal": "", "strong": "比较多"}[amount]
    return {
        "brighter": f"好，我调亮{words}再拍一张…",
        "darker": f"好，我压暗{words}再拍一张…",
        "blur": "看着糊？我加快快门/提 ISO 再拍一张，看清晰度有没有上来…",
        "retake": "好，重拍一张…",
        "shoot": "好，拍一张…",
        "satisfied": "好，这张留着了。",
        "help": _HELP,
    }.get(intent, "")


# ------------------------------------------------------------------ 大模型 / 智能体（agent）
CONFIG_PATH = os.path.expanduser("~/.config/fengniao/ai.json")
OLLAMA_BASE = "http://127.0.0.1:11434"
PROVIDERS = ("auto", "none", "ollama", "deepseek", "openai")
PROVIDER_LABELS = {
    "auto": "自动（有 DeepSeek key 用 DeepSeek，否则本机 Ollama）",
    "none": "规则（不调大模型，离线）",
    "ollama": "本机 Ollama",
    "deepseek": "DeepSeek API",
    "openai": "OpenAI 兼容接口",
}
DEFAULT_AGENTS = [
    {"id": "auto", "name": "风鸟助手（自动）", "provider": "auto", "model": "", "base_url": "",
     "api_key": "", "persona": ""},
    {"id": "rules", "name": "规则（离线）", "provider": "none", "model": "", "base_url": "",
     "api_key": "", "persona": ""},
]


def _norm_agent(d, fallback_id="agent") -> dict:
    d = d if isinstance(d, dict) else {}
    pid = str(d.get("id") or fallback_id)
    prov = str(d.get("provider") or "auto").strip().lower()
    if prov not in PROVIDERS:
        prov = "auto"
    return {"id": pid, "name": str(d.get("name") or pid), "provider": prov,
            "model": str(d.get("model") or ""), "base_url": str(d.get("base_url") or ""),
            "api_key": str(d.get("api_key") or ""), "persona": str(d.get("persona") or "")}


def load_agents_config() -> dict:
    """读 ~/.config/fengniao/ai.json：智能体列表 + 当前用哪个（旧格式顶层 provider 自动迁移）。"""
    raw = {}
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
                d = json.load(fh)
            if isinstance(d, dict):
                raw = d
        except Exception:
            raw = {}
    agents = []
    for i, a in enumerate(raw.get("agents") or []):
        if isinstance(a, dict):
            agents.append(_norm_agent(a, "agent%d" % (i + 1)))
    if not agents and raw.get("provider"):
        old = _norm_agent(raw, "legacy")
        old["name"] = "自定义（旧配置）"
        agents = [old]
    if not agents:
        agents = [dict(a) for a in DEFAULT_AGENTS]
    ids = [a["id"] for a in agents]
    active = str(raw.get("active_agent") or "")
    if active not in ids:
        active = agents[0]["id"]
    return {"active_agent": active, "agents": agents}


def save_agents_config(cfg: dict) -> bool:
    try:
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
            json.dump({"active_agent": cfg.get("active_agent", ""), "agents": cfg.get("agents", [])},
                      fh, ensure_ascii=False, indent=2)
        try:
            os.chmod(CONFIG_PATH, 0o600)
        except Exception:
            pass
        return True
    except Exception:
        return False


def get_active_agent(cfg: dict | None = None) -> dict:
    cfg = cfg or load_agents_config()
    for a in cfg.get("agents", []):
        if a["id"] == cfg.get("active_agent"):
            return a
    return cfg["agents"][0]


def set_active_agent(agent_id: str, cfg: dict | None = None) -> dict:
    cfg = cfg or load_agents_config()
    if any(a["id"] == agent_id for a in cfg["agents"]):
        cfg["active_agent"] = agent_id
        save_agents_config(cfg)
    return cfg


def upsert_agent(agent: dict, cfg: dict | None = None) -> dict:
    """新增或改一个智能体（按 id 匹配）。"""
    cfg = cfg or load_agents_config()
    a = _norm_agent(agent, "agent")
    if any(x["id"] == a["id"] for x in cfg["agents"]):
        cfg["agents"] = [a if x["id"] == a["id"] else x for x in cfg["agents"]]
    else:
        cfg["agents"].append(a)
    save_agents_config(cfg)
    return cfg


def delete_agent(agent_id: str, cfg: dict | None = None) -> dict:
    cfg = cfg or load_agents_config()
    if len(cfg["agents"]) <= 1:
        return cfg
    cfg["agents"] = [a for a in cfg["agents"] if a["id"] != agent_id]
    if cfg["active_agent"] == agent_id:
        cfg["active_agent"] = cfg["agents"][0]["id"]
    save_agents_config(cfg)
    return cfg


def new_agent(existing_ids=()) -> dict:
    ex = set(existing_ids or ())
    i = 1
    while ("agent%d" % i) in ex:
        i += 1
    return {"id": "agent%d" % i, "name": "新智能体 %d" % i, "provider": "ollama", "model": "",
            "base_url": "", "api_key": "", "persona": ""}


def _ollama_alive(base: str = OLLAMA_BASE, timeout: float = 0.6) -> bool:
    try:
        with urllib.request.urlopen(base + "/api/tags", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def ollama_models(base: str = OLLAMA_BASE, timeout: float = 1.5) -> list:
    """本机 ollama 有哪些模型（给设置界面下拉用）。"""
    try:
        with urllib.request.urlopen(base + "/api/tags", timeout=timeout) as r:
            d = json.loads(r.read().decode("utf-8", "replace"))
        return [str(m.get("name")) for m in (d.get("models") or []) if m.get("name")]
    except Exception:
        return []


def _chat_base(base: str) -> str:
    b = (base or "").strip().rstrip("/")
    if not b:
        return ""
    if b.endswith("/chat/completions"):
        return b
    return b + "/chat/completions"


def resolve_agent(agent: dict) -> dict:
    """智能体 → llm_chat 能吃的 cfg（原 agent 放在 cfg["agent"] 里，界面显示名字用）。"""
    a = _norm_agent(agent or {})
    p = a["provider"]
    if p == "none":
        return {"provider": "none", "agent": a}
    if p == "auto":
        key = os.environ.get("DEEPSEEK_API_KEY") or a.get("api_key") or ""
        if key:
            return {"provider": "deepseek", "api_key": key,
                    "base_url": os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
                    "model": a["model"] or os.environ.get("DEEPSEEK_MODEL", "deepseek-chat"), "agent": a}
        if _ollama_alive():
            return {"provider": "ollama", "url": a["base_url"] or (OLLAMA_BASE + "/api/chat"),
                    "model": a["model"] or os.environ.get("FENGNIAO_AI_OLLAMA_MODEL", "qwen2.5:7b"), "agent": a}
        return {"provider": "none", "agent": a}
    if p == "ollama":
        return {"provider": "ollama", "url": a["base_url"] or (OLLAMA_BASE + "/api/chat"),
                "model": a["model"] or "qwen2.5:7b", "agent": a}
    env_key = "DEEPSEEK_API_KEY" if p == "deepseek" else "OPENAI_API_KEY"
    base = a["base_url"] or ("https://api.deepseek.com" if p == "deepseek" else "")
    return {"provider": p, "base_url": base, "api_key": a["api_key"] or os.environ.get(env_key, ""),
            "model": a["model"] or ("deepseek-chat" if p == "deepseek" else ""), "agent": a}


def load_llm_config() -> dict:
    """兼容老接口：返回「当前智能体」解析出来的 llm cfg。"""
    return resolve_agent(get_active_agent())


def llm_brain_name(cfg: dict) -> str:
    cfg = cfg or {}
    a = cfg.get("agent") if isinstance(cfg.get("agent"), dict) else None
    p = cfg.get("provider", "none")
    model = str(cfg.get("model", "") or "")
    if p == "none":
        return (a["name"] + " · 规则") if a else "规则匹配（没找到大模型）"
    disp = {"ollama": "本地", "deepseek": "DeepSeek", "openai": "OpenAI", "none": "规则"}.get(p, p)
    if a:
        if model and model.lower() in a["name"].lower():
            return "%s · %s" % (a["name"], disp)      # 名字里已经带模型名，别再重复
        return ("%s · %s %s" % (a["name"], disp, model)).strip()
    return ("%s %s" % (disp, model)).strip()


def _post_json(url: str, payload: dict, headers=None, timeout: float = 20.0) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


_SYSTEM = """你是「风鸟摄影智能体」里的相机助手（用户在电脑上遥控一台 Canon EOS 5D Mark II）。
把用户这句话理解成下面 9 个意图之一，只输出 JSON，不要其它文字：
intent: "brighter"=嫌暗要更亮 | "darker"=嫌亮/过曝 | "blur"=嫌糊/抖/没对上焦 | "retake"=重拍一张 |
        "shoot"=让拍一张 | "satisfied"=满意/就这样 | "help"=问能干什么 |
        "set"=要求把某个参数设成某个值（这时还要给 param 和 value） | "chat"=其它（问当前参数/问建议）
param（仅 set）："aperture" | "shutterspeed" | "iso" | "exposurecompensation" | "imageformat" | "autoexposuremode"
value（仅 set）：**必须是上下文「可选xxx」列表里实际存在的一个值**（如 "2.8"、"1/125"、"400"、"L"、"Manual"）；
        列表里没有（比如镜头最大光圈只有 f/4 却要 2.8）就别用 set，改用 chat 说明做不到
amount: "slight" | "normal" | "strong"（默认 normal）
reply: 一句中文回话；问参数或问建议就照给的上下文说，不要编数字。
**reply 只负责说话，绝对不要声称已经设置/已经调整/已经拍好**——真正的动作由系统执行后另行回报。
输出：{"intent":"...","amount":"...","param":"...","value":"...","reply":"..."}"""


def llm_chat(cfg: dict, system: str, user: str, timeout: float = 20.0):
    """调大模型，返回文本（可能失败返回 None）。deepseek / openai 都走 OpenAI 兼容 /chat/completions。"""
    p = (cfg or {}).get("provider")
    try:
        if p in ("deepseek", "openai"):
            base = _chat_base(cfg.get("base_url") or ("https://api.deepseek.com" if p == "deepseek" else ""))
            if not base:
                return None
            model = cfg.get("model") or ("deepseek-chat" if p == "deepseek" else "")
            if not model:
                return None
            r = _post_json(base, {"model": model, "temperature": 0.2,
                                  "messages": [{"role": "system", "content": system},
                                               {"role": "user", "content": user}]},
                           headers={"Authorization": "Bearer " + str(cfg.get("api_key", ""))},
                           timeout=timeout)
            return r["choices"][0]["message"]["content"]
        if p == "ollama":
            r = _post_json(cfg.get("url", "http://127.0.0.1:11434/api/chat"),
                           {"model": cfg.get("model", "qwen2.5:7b"), "stream": False, "format": "json",
                            "options": {"temperature": 0.2},
                            "messages": [{"role": "system", "content": system},
                                         {"role": "user", "content": user}]},
                           timeout=timeout)
            return r.get("message", {}).get("content")
    except Exception:
        return None
    return None


def _parse_llm_json(text):
    if not text:
        return None
    s = str(text).strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", s)
    m = re.search(r"\{.*\}", s, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:
        return None


def interpret(text: str, ctx: dict | None = None, cfg: dict | None = None) -> dict:
    """文本 → {intent, amount, reply, source}。规则优先；没命中再问大模型；都不行回帮助。"""
    sc = parse_set_command(text)
    if sc:
        return {"intent": "set", "param": sc["param"], "value": sc["value"], "amount": "normal",
                "reply": "", "source": "rule"}
    intent, amount = classify(text)
    if intent:
        return {"intent": intent, "amount": amount, "reply": _stock_reply(intent, amount), "source": "rule"}
    cfg = cfg if cfg is not None else load_llm_config()
    if (cfg or {}).get("provider", "none") != "none":
        ctx = ctx or {}
        st = ctx.get("status") or {}
        last = ctx.get("last") or {}
        brief = (f"当前参数：模式 {st.get('autoexposuremode', '?')} 快门 {st.get('shutterspeed', '?')} "
                 f"光圈 {st.get('aperture', '?')} ISO {st.get('iso', '?')} 曝光补偿 {st.get('exposurecompensation', '?')} "
                 f"画质 {st.get('imageformat', '?')}\n")
        if last:
            brief += (f"上一张成片：中位亮度 {last.get('median', 0):.2f} 高光溢出 {last.get('clip_hi', 0) * 100:.1f}% "
                      f"清晰度 {last.get('sharp', 0):.0f}\n")
        for _k in ("aperture", "shutterspeed", "iso", "exposurecompensation", "imageformat", "autoexposuremode"):
            _cs = [str(x) for x in (st.get("choices_" + _k) or [])]
            if _cs:
                brief += f"可选{_k}：" + "、".join(_cs[:24]) + ("…" if len(_cs) > 24 else "") + "\n"
        persona = ""
        a = cfg.get("agent") if isinstance(cfg.get("agent"), dict) else None
        if a and a.get("persona"):
            persona = "\n额外要求（这个智能体的设定）：" + str(a["persona"])
        out = _parse_llm_json(llm_chat(cfg, _SYSTEM + persona, brief + "用户说：" + str(text)))
        if isinstance(out, dict):
            it = str(out.get("intent") or "").strip().lower()
            am = str(out.get("amount") or "").strip().lower()
            rp = str(out.get("reply") or "").strip()
            par = str(out.get("param") or "").strip().lower()
            val = str(out.get("value") or "").strip()
            if it in INTENTS:
                if am not in ("slight", "normal", "strong"):
                    am = "normal"
                if it == "set":
                    if par in SET_PARAMS and val:
                        return {"intent": "set", "param": par, "value": val, "amount": am,
                                "reply": rp, "source": cfg.get("provider", "llm")}
                    return {"intent": "chat", "amount": am,
                            "reply": rp or ("要设哪个参数、设成多少？目前能设：光圈 / 快门 / ISO / 曝光补偿 / 画质 / 拍摄模式"),
                            "source": cfg.get("provider", "llm")}
                return {"intent": it, "amount": am, "reply": rp or _stock_reply(it, am),
                        "source": cfg.get("provider", "llm")}
        return {"intent": "chat", "amount": "normal", "reply": "没太听懂，我按字面没法判断。" + _HELP,
                "source": cfg.get("provider", "llm")}
    return {"intent": "help", "amount": "normal", "reply": _HELP, "source": "fallback"}


# ------------------------------------------------------------------ 参数步进（按相机实际 choices）
def _float_or_none(v):
    try:
        return float(str(v).strip())
    except Exception:
        return None


def plan_ev_step(current, choices, direction, amount="normal"):
    """曝光补偿走一档（choices 如 ['-2','-1.6',...,'0','0.3',...]）。direction>0 更亮。到顶返回 None。"""
    vals = []
    for s in (choices or []):
        ev = util.parse_ev(s)
        if ev is not None:
            vals.append((ev, s))
    if not vals:
        return None
    vals.sort()
    cur = util.parse_ev(current) if current is not None else None
    if cur is None:
        return None
    idx = min(range(len(vals)), key=lambda i: abs(vals[i][0] - cur))
    step = {"slight": 1, "normal": 2, "strong": 3}.get(amount, 2)
    ni = max(0, min(len(vals) - 1, idx + (step if direction > 0 else -step)))
    if ni == idx:
        return None
    return vals[ni][1]


def plan_shutter_step(current, choices, direction, amount="normal"):
    """快门走一档：direction>0 = 变慢（更亮），<0 = 变快（更暗/更不抖）。到顶返回 None。"""
    import math
    items = []
    for s in (choices or []):
        sec = util.parse_seconds(s)
        if sec and sec > 0:
            items.append((sec, s))
    if len(items) < 2:
        return None
    items.sort()
    cur = util.parse_seconds(current) if current is not None else None
    if not cur:
        return None
    idx = min(range(len(items)), key=lambda i: abs(math.log2(items[i][0] / cur)))
    step = {"slight": 1, "normal": 1, "strong": 2}.get(amount, 1)
    ni = max(0, min(len(items) - 1, idx + (step if direction > 0 else -step)))
    if ni == idx:
        return None
    return items[ni][1]


def plan_iso_step(current, choices, direction, amount="normal"):
    """ISO 走一档（跳过 Auto）。direction>0 更高（更亮）。到顶返回 None。"""
    vals = []
    for s in (choices or []):
        t = str(s).strip()
        if not t or t.lower() in ("auto", "a"):
            continue
        n = util.parse_number(t)
        if n:
            vals.append((n, t))
    if not vals:
        return None
    vals.sort()
    cur = util.parse_number(current) if current is not None else None
    if cur is None:
        return None
    idx = min(range(len(vals)), key=lambda i: abs(vals[i][0] - cur))
    step = {"slight": 1, "normal": 1, "strong": 2}.get(amount, 1)
    ni = max(0, min(len(vals) - 1, idx + (step if direction > 0 else -step)))
    if ni == idx:
        return None
    return vals[ni][1]
