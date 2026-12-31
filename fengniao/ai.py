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
INTENTS = ("brighter", "darker", "blur", "retake", "shoot", "satisfied", "help", "chat")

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


# ------------------------------------------------------------------ 大模型（可选）
def _ollama_alive(base="http://127.0.0.1:11434", timeout=0.6) -> bool:
    try:
        with urllib.request.urlopen(base + "/api/tags", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def load_llm_config() -> dict:
    """找能用的对话大脑。返回 {"provider": "deepseek"|"ollama"|"none", ...}。"""
    cfg = {"provider": "none"}
    path = os.path.expanduser("~/.config/fengniao/ai.json")
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                d = json.load(fh)
            if isinstance(d, dict):
                cfg.update({k: v for k, v in d.items() if v})
        except Exception:
            pass
    if cfg.get("provider") == "none":
        key = os.environ.get("DEEPSEEK_API_KEY") or ""
        if key:
            cfg = {"provider": "deepseek", "api_key": key,
                   "base_url": os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
                   "model": os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")}
        elif _ollama_alive():
            cfg = {"provider": "ollama", "url": "http://127.0.0.1:11434/api/chat",
                   "model": os.environ.get("FENGNIAO_AI_OLLAMA_MODEL", "qwen2.5:7b")}
    if cfg.get("provider") == "deepseek":
        cfg.setdefault("base_url", "https://api.deepseek.com")
        cfg.setdefault("model", "deepseek-chat")
    elif cfg.get("provider") == "ollama":
        cfg.setdefault("url", "http://127.0.0.1:11434/api/chat")
        cfg.setdefault("model", "qwen2.5:7b")
    return cfg


def llm_brain_name(cfg: dict) -> str:
    p = (cfg or {}).get("provider", "none")
    if p == "deepseek":
        return "DeepSeek " + str((cfg or {}).get("model", ""))
    if p == "ollama":
        return "本地 " + str((cfg or {}).get("model", ""))
    return "规则匹配（没找到大模型）"


def _post_json(url: str, payload: dict, headers=None, timeout: float = 20.0) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


_SYSTEM = """你是「风鸟摄影助手」里的相机助手（用户在电脑上遥控一台 Canon EOS 5D Mark II）。
把用户这句话理解成下面 8 个意图之一，只输出 JSON，不要其它文字：
intent: "brighter"=嫌暗要更亮 | "darker"=嫌亮/过曝 | "blur"=嫌糊/抖/没对上焦 | "retake"=重拍一张 |
        "shoot"=让拍一张 | "satisfied"=满意/就这样 | "help"=问能干什么 | "chat"=其它（问当前参数/问建议）
amount: "slight" | "normal" | "strong"（默认 normal）
reply: 一句中文回话；问参数或问建议就照给的上下文说，不要编数字。
输出：{"intent":"...","amount":"...","reply":"..."}"""


def llm_chat(cfg: dict, system: str, user: str, timeout: float = 20.0):
    """调大模型，返回文本（可能失败返回 None）。"""
    p = (cfg or {}).get("provider")
    try:
        if p == "deepseek":
            base = str(cfg.get("base_url") or "https://api.deepseek.com").rstrip("/")
            r = _post_json(base + "/chat/completions",
                           {"model": cfg.get("model", "deepseek-chat"), "temperature": 0.2,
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
        out = _parse_llm_json(llm_chat(cfg, _SYSTEM, brief + "用户说：" + str(text)))
        if isinstance(out, dict):
            it = str(out.get("intent") or "").strip().lower()
            am = str(out.get("amount") or "").strip().lower()
            rp = str(out.get("reply") or "").strip()
            if it in INTENTS:
                if am not in ("slight", "normal", "strong"):
                    am = "normal"
                return {"intent": it, "amount": am, "reply": rp or _stock_reply(it, am),
                        "source": cfg.get("provider", "llm")}
        # 大模型没给出可用 JSON → 它至少可能回了一句自然语言，拿来当回复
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
