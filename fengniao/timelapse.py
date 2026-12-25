"""延时摄影引擎：断点续拍、失败重试、渐变光自适应测光、优雅中断。"""
from __future__ import annotations

import csv
import os
import re
import tempfile
import time
from datetime import datetime
from typing import Optional

from .gphoto import Camera, GPhotoError
from . import util

FRAME_RE = re.compile(r"^frame_(\d+)\.(jpe?g|cr2|cr3|nef|arw|raf|dng)$", re.I)


def frames_in(directory: str):
    """目录里已有的帧文件（按编号排序）。"""
    if not os.path.isdir(directory):
        return []
    out = []
    for name in os.listdir(directory):
        m = FRAME_RE.match(name)
        if m:
            out.append((int(m.group(1)), os.path.join(directory, name)))
    return [p for _, p in sorted(out)]


def last_index(directory: str) -> int:
    idxs = [int(m.group(1)) for p in frames_in(directory)
            if (m := FRAME_RE.match(os.path.basename(p))) is not None]
    return max(idxs) if idxs else 0


def parse_until(text: str) -> float:
    """'HH:MM' 或 '+90' 分钟 -> 从现在起的秒数。"""
    text = text.strip()
    if text.startswith("+"):
        return float(text[1:].rstrip("m")) * 60
    h, m = text.split(":")
    now = datetime.now()
    target = now.replace(hour=int(h), minute=int(m), second=0, microsecond=0)
    if target <= now:
        from datetime import timedelta
        target += timedelta(days=1)
    return (target - now).total_seconds()


def run(cam: Camera, outdir: str, interval: float, count: Optional[int] = None,
        duration: Optional[float] = None, until: Optional[str] = None, card: bool = False,
        resume: bool = True, adapt_every: int = 0, target: float = 0.45,
        retries: int = 3, log=print, should_stop=None) -> dict:
    """返回汇总 dict：ok / fail / skipped / frames / total_seconds / avg_interval / outdir / log"""
    if count is None:
        if duration:
            count = int(duration // interval)
        elif until:
            count = int(parse_until(until) // interval)
        else:
            raise ValueError("必须给 count / duration / until 之一")
    os.makedirs(outdir, exist_ok=True)
    start = last_index(outdir) if resume else 0
    if start:
        log(f"续拍：目录里已有 {len(frames_in(outdir))} 帧，从第 {start + 1} 张接着拍")
    end = start + count  # count = 本次要新增的张数
    csv_path = os.path.join(outdir, "timelapse.csv")
    new_file = not os.path.exists(csv_path)
    fh = open(csv_path, "a", newline="")
    writer = csv.writer(fh)
    if new_file:
        writer.writerow(["frame", "start_time", "elapsed_s", "gap_s", "status", "files"])
    log(f"延时开始：间隔 {interval}s × {count} 张 -> {outdir}" + ("（只拍不下载）" if card else ""))
    ok = fail = 0
    total_start = time.time()
    prev_end = None
    first_shot = True
    stopped_early = False

    try:
        for n in range(start + 1, end + 1):
            if should_stop is not None and should_stop():
                stopped_early = True
                break
            slot_start = time.time()
            name = os.path.join(outdir, f"frame_{n:05d}")
            created, status = [], "ok"
            for attempt in range(1, retries + 2):
                try:
                    if adapt_every and (n - start - 1) % adapt_every == 0:
                        tmp = tempfile.mkdtemp(prefix="fengniao_adapt_")
                        try:
                            report = auto_expose_quiet(cam, target, log=log)
                            if report:
                                log(f"  第{n}张前自适应测光: {report}")
                        finally:
                            import shutil
                            shutil.rmtree(tmp, ignore_errors=True)
                    if card:
                        cam.capture(name, download=False)
                        created = []
                    else:
                        created = cam.capture(name + ".%C")
                    break
                except GPhotoError as e:
                    status = f"retry{attempt}"
                    if attempt > retries:
                        status = "FAILED"
                        log(f"  ✗ 第{n}张失败（重试{retries}次后）: {e}")
                        break
                    log(f"  ! 第{n}张出错，重置相机后重试 {attempt}/{retries}: {str(e)[:120]}")
                    time.sleep(2)
                    if not cam.online():
                        time.sleep(3)
                        if not cam.online():
                            log("  相机掉线，再等 5s…")
                            time.sleep(5)
            if status == "FAILED":
                fail += 1
            else:
                ok += 1
            elapsed = time.time() - slot_start
            gap = (slot_start - prev_end) if prev_end else 0.0
            writer.writerow([n, datetime.now().strftime("%H:%M:%S"), f"{elapsed:.1f}",
                             f"{gap:.1f}", status, os.path.basename(created[0]) if created else ""])
            fh.flush()
            prev_end = time.time()
            remain = interval - (time.time() - slot_start)
            if remain < 0 and (n - start) <= 3 or remain < -0.5 * interval:
                log(f"  ⚠ 第{n}张耗时 {elapsed:.1f}s 超过间隔 {interval}s（联机回传慢，实际间隔被拉长）")
            if n < end:
                while remain > 0:
                    if should_stop is not None and should_stop():
                        stopped_early = True
                        break
                    time.sleep(min(remain, 0.2))
                    remain = interval - (time.time() - slot_start)
                if stopped_early:
                    break
    except KeyboardInterrupt:
        stopped_early = True
    finally:
        fh.close()

    total = time.time() - total_start
    frames = frames_in(outdir)
    summary = {
        "ok": ok, "fail": fail, "skipped_to": start, "frames": len(frames),
        "total_seconds": total, "avg_interval": (total / max(ok + fail, 1)),
        "outdir": outdir, "stopped_early": stopped_early, "card_only": card,
        "log": csv_path,
    }
    log(f"结束：本次成功 {ok} 失败 {fail}"
        + ("（提前停止）" if stopped_early else "")
        + f"，目录累计 {len(frames)} 帧，耗时 {util.fmt_duration(total)}，平均 {total / max(ok + fail, 1):.1f}s/张")
    if not card:
        log(f"合成视频: fengniao video {outdir} 25")
    else:
        log("只拍不下载：记得到时候用 `gphoto2 --get-all-files` 或读卡器把照片取出来")
    return summary


def auto_expose_quiet(cam: Camera, target: float, log=print):
    """延时里的自适应测光：结果打到临时目录，不污染成片目录。"""
    from .exposure import auto_expose
    tmp = tempfile.mkdtemp(prefix="fengniao_adapt_out_")
    try:
        r = auto_expose(cam, target=target, iters=3, log=lambda *a, **k: None, keep_dir=tmp)
    except GPhotoError:
        return None
    finally:
        pass
    if not r or not r.get("file"):
        return None
    s = r.get("stats", {})
    return f"中位 {s.get('median', 0):.2f} 溢出 {s.get('clip_hi', 0) * 100:.0f}%"
