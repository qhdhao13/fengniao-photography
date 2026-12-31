"""本地网页控制台：实时取景（可 5x/10x 放大对焦）+ 参数 + 拍摄 + 录像。

只监听 127.0.0.1，纯标准库 http.server，前端单页内嵌，不依赖 npm / 框架。
相机只有一个 PTP 会话：所有调用都进 Console.lock 串行。
"""
from __future__ import annotations

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .eosrpc import ZOOM_LEVELS, Session, sharpness

PARAMS = ("shutterspeed", "aperture", "iso", "exposurecompensation", "whitebalance",
          "autoexposuremode", "imageformat", "imagequality")

PAGE = """<!doctype html>
<html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>风鸟控制台</title>
<style>
body{margin:0;background:#111;color:#ddd;font:14px/1.5 -apple-system,"PingFang SC",sans-serif}
#wrap{display:flex;flex-wrap:wrap;gap:12px;padding:12px}
#livebox{flex:1 1 480px;min-width:300px;background:#000;border-radius:8px;overflow:hidden}
#live{width:100%;display:block}
#panel{flex:0 0 280px}
button{background:#2b6cb0;border:0;color:#fff;padding:8px 12px;border-radius:6px;margin:2px;cursor:pointer}
button.ok{background:#2f855a} button.warn{background:#b7791f}
select,input{background:#222;color:#ddd;border:1px solid #444;border-radius:4px;padding:4px}
.row{margin:6px 0} .big{font-size:22px;font-weight:600;color:#f6e05e}
small{color:#888}
</style></head><body>
<div id="wrap">
  <div id="livebox"><img id="live" alt="liveview"></div>
  <div id="panel">
    <div class="row">清晰度 <span id="sharp" class="big">–</span>
      <small id="dim"></small></div>
    <div class="row">放大
      <button onclick="zoom(0)">全幅</button>
      <button onclick="zoom(5)">5x</button>
      <button onclick="zoom(10)">10x</button>
    </div>
    <div class="row"><button class="ok" onclick="shoot()">拍一张</button>
      <button class="warn" onclick="record()">录像</button>
      <input id="secs" type="number" value="3" min="1" max="60" style="width:48px"> 秒</div>
    <hr>
    <div class="row">模式 <span id="mode"></span> · 电量 <span id="batt"></span> · <span id="lens"></span></div>
    <div class="row">快门 <select id="shutterspeed"></select>
      光圈 <select id="aperture"></select>
      ISO <select id="iso"></select>
      <button onclick="apply()">应用</button></div>
    <div class="row"><a href="/monitor" style="color:#63b3ed">监视器模式（iPad 全屏）→</a></div>
    <div class="row"><small id="msg"></small></div>
  </div>
</div>
<script>
let zoomLevel = 0, busy = false;
const $ = id => document.getElementById(id);
function msg(t){ $("msg").textContent = t; }
async function refreshLive(){ /* 取景走 /api/stream（MJPEG 流），这里只在断流时重连 */ }
function startStream(){ $("live").src = "/api/stream?t=" + Date.now(); }
$("live").setAttribute("onerror", "if(!busy) setTimeout(startStream, 1500)");
async function refreshStatus(){
  try{
    const s = await (await fetch("/api/status")).json();
    $("sharp").textContent = (s.sharpness ?? "–");
    $("mode").textContent = s.autoexposuremode + " f/" + s.aperture + " " + s.iso + " " + s.shutterspeed;
    $("batt").textContent = s.batterylevel; $("lens").textContent = s.lensname || "";
    zoomLevel = s.zoom; $("dim").textContent = " 放大 " + s.zoom + "x";
    for(const k of ["shutterspeed","aperture","iso"]){
      const sel = $(k);
      if(sel.dataset.filled !== s[k] + "|" + (s["choices_"+k]||[]).join(",")){
        sel.innerHTML = "";
        for(const c of (s["choices_"+k]||[])){ const o=document.createElement("option"); o.value=c; o.textContent=c; sel.appendChild(o); }
        sel.value = s[k]; sel.dataset.filled = s[k] + "|" + (s["choices_"+k]||[]).join(",");
      }
    }
  }catch(e){}
}
async function post(u){ busy=true; try{ const r = await fetch(u,{method:"POST"}); const j = await r.json();
  msg(j.error ? ("失败: " + j.error) : (j.file ? ("OK: " + j.file) : "OK")); }finally{ busy=false; } }
function zoom(l){ post("/api/zoom?level=" + l).then(refreshStatus); }
function shoot(){ msg("拍摄中…"); post("/api/shoot"); }
function record(){ msg("录像 " + $("secs").value + "s …"); post("/api/record?seconds=" + $("secs").value); }
function apply(){ for(const k of ["shutterspeed","aperture","iso"]) post("/api/set?name=" + k + "&value=" + encodeURIComponent($(k).value)); }
setInterval(refreshStatus, 1500);
startStream(); refreshStatus();
</script></body></html>
"""


LOGIN = """<!doctype html>
<html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>风鸟摄影 · 输入 PIN</title>
<style>
body{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;
 background:#111;color:#ddd;font:16px -apple-system,"PingFang SC",sans-serif}
form{background:#1b1b1b;padding:28px 26px;border-radius:14px;text-align:center;min-width:240px}
h1{font-size:18px;margin:0 0 14px;font-weight:600}
input{font-size:26px;letter-spacing:10px;width:150px;text-align:center;padding:8px;
 background:#222;color:#fff;border:1px solid #444;border-radius:8px}
button{margin-top:14px;width:100%;background:#2b6cb0;border:0;color:#fff;padding:10px;border-radius:8px;font-size:16px}
.err{color:#f56565;font-size:14px;margin-top:10px;min-height:18px}
</style></head><body>
<form method="post" action="/login">
<h1>风鸟摄影 · 输入 PIN</h1>
<input name="pin" inputmode="numeric" autofocus maxlength="8" autocomplete="off" placeholder="••••">
<input type="hidden" name="next" value="__NEXT__">
<button type="submit">进入</button>
<div class="err">__ERR__</div>
</form></body></html>"""


def login_page(next_path: str, err: str = "") -> str:
    return LOGIN.replace("__NEXT__", next_path).replace("__ERR__", err)


class Console:
    """线程安全的控制台后端（网页和测试共用）。"""

    def __init__(self, session, outdir: str, allow_movie: bool = True):
        self.s = session
        self.outdir = outdir
        self.allow_movie = allow_movie
        os.makedirs(outdir, exist_ok=True)
        self.lock = threading.Lock()
        self.zoom = 0
        self.last = {"sharpness": None, "ts": None}
        self.preview_path = os.path.join(outdir, "_preview.jpg")

    def preview_bytes(self, zoom=None) -> bytes:
        with self.lock:
            if zoom is not None:
                zoom = int(zoom)
                if zoom not in ZOOM_LEVELS:
                    raise ValueError("zoom 只能是 0/5/10")
                self.zoom = zoom
            return self._render(calc_sharp=True)

    def _render(self, calc_sharp: bool = True) -> bytes:
        """抓一帧实时取景到 _preview.jpg 并读回来（锁由调用方持有）。"""
        self.s.preview(self.preview_path, zoom=self.zoom)
        with open(self.preview_path, "rb") as fh:
            data = fh.read()
        if calc_sharp:
            self.last = {"sharpness": round(sharpness(self.preview_path), 1),
                         "ts": time.strftime("%H:%M:%S")}
        return data

    def stream_frames(self, interval: float = 0.25):
        """MJPEG 帧生成器：页面用 /api/stream 看流畅取景，清晰度每 4 帧算一次。

        每帧都在 Console.lock 里取：拍摄/录像/改参数进同一把锁，取景线程会等它做完，
        所以不会出现「边拍摄边取景把会话搞乱」，也不会排队堆帧。
        """
        i = 0
        while True:
            with self.lock:
                data = self._render(calc_sharp=(i % 4 == 0))
            yield data
            i += 1
            time.sleep(interval)

    def status(self) -> dict:
        with self.lock:
            st = self.s.status()
            st.update({"sharpness": self.last["sharpness"], "ts": self.last["ts"]})
            st["zoom"] = self.zoom
            for name in ("shutterspeed", "aperture", "iso", "imageformat", "exposurecompensation",
                         "autoexposuremode"):
                try:
                    st["choices_" + name] = self.s.choices(name)
                except Exception:
                    st["choices_" + name] = []
            return st

    def shoot(self) -> str:
        with self.lock:
            path = os.path.join(self.outdir, time.strftime("shot_%Y%m%d_%H%M%S.jpg"))
            self.s.capture(path)
            return path

    def record(self, seconds) -> str:
        if not self.allow_movie:
            raise ValueError("录像已禁用（fengniao web --no-movie 启动）")
        with self.lock:
            return self.s.record(float(seconds), self.outdir)

    def set_param(self, name: str, value) -> str:
        if name not in PARAMS:
            raise ValueError(f"不允许改 {name}")
        with self.lock:
            self.s.set(name, value)
            return self.s.get(name)

    def sync_clock(self) -> int:
        with self.lock:
            return self.s.sync_clock()

    def set_zoom(self, level) -> int:
        level = int(level)
        if level not in ZOOM_LEVELS:
            raise ValueError("zoom 只能是 0/5/10")
        with self.lock:
            self.zoom = level
            return level


MONITOR = """<!doctype html>
<html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover,user-scalable=no">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black">
<title>风鸟监视器</title>
<style>
html,body{margin:0;height:100%;background:#000;overflow:hidden;-webkit-user-select:none}
#live{position:fixed;inset:0;width:100%;height:100%;object-fit:contain;display:block}
#hud{position:fixed;left:0;right:0;bottom:0;padding:10px 12px calc(10px + env(safe-area-inset-bottom));
 display:flex;gap:8px;align-items:center;flex-wrap:wrap;background:rgba(0,0,0,.55);color:#eee;
 font:14px -apple-system,"PingFang SC",sans-serif;transition:opacity .25s}
#hud.hide{opacity:0;pointer-events:none}
button{background:rgba(43,108,176,.92);border:0;color:#fff;padding:10px 14px;border-radius:8px;font-size:15px}
button.ok{background:rgba(47,133,90,.95)}
#info{font-variant-numeric:tabular-nums}
#msg{color:#f6e05e}
</style></head><body>
<img id="live" alt="liveview">
<div id="hud">
<span id="info">…</span>
<button onclick="zoom(0)">全幅</button><button onclick="zoom(5)">5x</button>
<button onclick="zoom(10)">10x</button><button class="ok" onclick="shoot()">拍</button>
<span id="msg"></span>
</div>
<script>
const $=id=>document.getElementById(id);
let busy=false, timer=null;
function stream(){ $("live").src="/api/stream?t="+Date.now(); }
$("live").addEventListener("error",()=>setTimeout(stream,1500));
$("live").addEventListener("click",()=>{ $("hud").classList.toggle("hide"); flash(); });
function flash(){ clearTimeout(timer); if(!$("hud").classList.contains("hide"))
  timer=setTimeout(()=>$("hud").classList.add("hide"),4000); }
async function zoom(l){ busy=true; try{ await fetch("/api/zoom?level="+l,{method:"POST"});
  $("msg").textContent="放大 "+l+"x"; }finally{ busy=false; setTimeout(()=>$("msg").textContent="",1500); flash(); } }
async function shoot(){ if(busy) return; busy=true; $("msg").textContent="拍摄中…";
  try{ const j=await (await fetch("/api/shoot",{method:"POST"})).json();
    $("msg").textContent=j.error?("失败: "+j.error):"已拍 ✓"; }
  finally{ busy=false; setTimeout(()=>$("msg").textContent="",2500); flash(); } }
async function info(){ try{ const s=await (await fetch("/api/status")).json();
  $("info").textContent=s.autoexposuremode+" f/"+s.aperture+" "+s.iso+" "+s.shutterspeed+
    (s.sharpness!=null?" · 清晰度 "+s.sharpness:"")+" · 电 "+s.batterylevel; }catch(e){} }
setInterval(info,2000); stream(); info(); flash();
</script></body></html>"""


def lan_ip() -> str | None:
    """本机局域网 IP（连 Wi-Fi/有线路由时用 UDP 探一下路由表，不发包）。"""
    import socket
    try:
        sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sk.connect(("10.255.255.255", 1))
            ip = sk.getsockname()[0]
        finally:
            sk.close()
        return None if ip.startswith("127.") else ip
    except OSError:
        return None


def print_qr(url: str, log=print):
    """终端里画二维码（iPad 相机扫一下直接进监视器）；没装 qrcode 就只打印链接。"""
    try:
        import qrcode
    except ImportError:
        return
    qr = qrcode.QRCode(border=1)
    qr.add_data(url)
    qr.make()
    for row in qr.get_matrix():
        log("".join("\x1b[7m  " if c else "  " for c in row) + "\x1b[0m")


def make_handler(console: Console, pin: str | None = None):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        _extra_headers = ()

        def _send(self, code: int, body: bytes, ctype: str = "application/json"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in self._extra_headers:
                self.send_header(k, v)
            self._extra_headers = ()
            self.end_headers()
            self.wfile.write(body)

        def _cookie_ok(self) -> bool:
            for part in self.headers.get("Cookie", "").split(";"):
                k, _, v = part.strip().partition("=")
                if k == "fn_pin" and v == pin:
                    return True
            return False

        def _authed(self, q) -> bool:
            if not pin:
                return True
            return self._cookie_ok() or q.get("pin", [None])[0] == pin

        def _set_pin_cookie(self):
            self._extra_headers = (("Set-Cookie", f"fn_pin={pin}; Max-Age=86400; Path=/; SameSite=Lax"),)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode())

        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            try:
                if pin and q.get("pin", [None])[0] == pin:
                    self._set_pin_cookie()
                if not self._authed(q):
                    if u.path in ("/", "/monitor"):
                        self._send(200, login_page(u.path).encode(), "text/html; charset=utf-8")
                    else:
                        self._json({"error": "需要 PIN：先在浏览器打开首页输入"}, 401)
                    return
                if u.path == "/monitor":
                    self._send(200, MONITOR.encode(), "text/html; charset=utf-8")
                elif u.path == "/":
                    page = PAGE
                    if not console.allow_movie:  # --no-movie：页面上拿掉录像按钮
                        page = page.replace('<button class="warn" onclick="record()">录像</button>', "")
                    self._send(200, page.encode(), "text/html; charset=utf-8")
                elif u.path == "/api/preview":
                    z = q.get("zoom", [None])[0]
                    self._send(200, console.preview_bytes(z), "image/jpeg")
                elif u.path == "/api/stream":
                    self.send_response(200)
                    self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    try:
                        for jpg in console.stream_frames():
                            self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\n"
                                             + f"Content-Length: {len(jpg)}\r\n\r\n".encode()
                                             + jpg + b"\r\n")
                            self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                    return
                elif u.path == "/api/status":
                    self._json(console.status())
                elif u.path == "/api/shoot":  # 兼容 GET
                    self._json({"file": console.shoot()})
                else:
                    self._json({"error": "not found"}, 404)
            except Exception as e:
                self._json({"error": str(e)}, 500)

        def do_POST(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            try:
                if u.path == "/login":
                    n = int(self.headers.get("Content-Length", "0") or 0)
                    form = parse_qs(self.rfile.read(n).decode("utf-8", "replace"))
                    nxt = form.get("next", ["/"])[0]
                    if not nxt.startswith("/") or nxt.startswith("//"):
                        nxt = "/"
                    if pin and form.get("pin", [""])[0] == pin:
                        self.send_response(302)
                        self.send_header("Location", nxt)
                        self.send_header("Set-Cookie", f"fn_pin={pin}; Max-Age=86400; Path=/; SameSite=Lax")
                        self.end_headers()
                    else:
                        self._send(200, login_page(nxt, "PIN 不对，再试一次").encode(),
                                   "text/html; charset=utf-8")
                    return
                if pin and q.get("pin", [None])[0] == pin:
                    self._set_pin_cookie()
                if not self._authed(q):
                    self._json({"error": "需要 PIN：先在浏览器打开首页输入"}, 401)
                    return
                if u.path == "/api/shoot":
                    self._json({"file": console.shoot()})
                elif u.path == "/api/record":
                    self._json({"file": console.record(q.get("seconds", ["3"])[0])})
                elif u.path == "/api/set":
                    self._json({"value": console.set_param(q["name"][0], q["value"][0])})
                elif u.path == "/api/zoom":
                    self._json({"zoom": console.set_zoom(q["level"][0])})
                else:
                    self._json({"error": "not found"}, 404)
            except Exception as e:
                self._json({"error": str(e)}, 500)

    return Handler


def serve(host: str = "127.0.0.1", port: int = 8000, outdir: str = None, log=print,
          allow_movie: bool = True, pin: str | None = None):
    outdir = outdir or os.path.expanduser("~/Pictures/风鸟摄影/web")
    with Session() as s:
        console = Console(s, outdir, allow_movie=allow_movie)
        srv = ThreadingHTTPServer((host, port), make_handler(console, pin=pin))
        log(f"控制台 http://{host}:{port} （成片目录 {outdir}，Ctrl-C 退出）")
        if pin:
            log(f"PIN：{pin}（浏览器首次打开要输一次；二维码/链接里已带）")
        if host in ("0.0.0.0", "::", ""):
            ip = lan_ip()
            if ip:
                url = f"http://{ip}:{port}/monitor" + (f"?pin={pin}" if pin else "")
                log(f"iPad/手机监视器（同一 Wi-Fi）：{url}")
                print_qr(url, log=log)
            else:
                log("⚠ 没探到局域网 IP（先连 Wi-Fi/网线）")
            log("首次启动 macOS 可能会弹「允许 python 接受传入连接」，要点允许")
        try:
            srv.serve_forever()
        finally:
            srv.server_close()
