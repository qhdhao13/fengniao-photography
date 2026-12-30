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
            for name in ("shutterspeed", "aperture", "iso"):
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

    def set_zoom(self, level) -> int:
        level = int(level)
        if level not in ZOOM_LEVELS:
            raise ValueError("zoom 只能是 0/5/10")
        with self.lock:
            self.zoom = level
            return level


def make_handler(console: Console):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, code: int, body: bytes, ctype: str = "application/json"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode())

        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            try:
                if u.path == "/":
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
          allow_movie: bool = True):
    outdir = outdir or os.path.expanduser("~/Pictures/风鸟摄影/web")
    with Session() as s:
        console = Console(s, outdir, allow_movie=allow_movie)
        srv = ThreadingHTTPServer((host, port), make_handler(console))
        log(f"控制台 http://{host}:{port} （成片目录 {outdir}，Ctrl-C 退出）")
        try:
            srv.serve_forever()
        finally:
            srv.server_close()
