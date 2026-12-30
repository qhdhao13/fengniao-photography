"""视频合成：帧目录 -> mp4 / gif。"""
from __future__ import annotations

import json
import os
import subprocess
from typing import Optional

from . import util
from .gphoto import ffmpeg_bin, have_ffmpeg
from .timelapse import frames_in

VIDEO_EXT = (".jpg", ".jpeg")



def video_frames(directory: str):
    """用于出片的帧：优先 frame_*.jpg/.jpeg；没有再退回目录里全部 jpg。"""
    frames = [p for p in frames_in(directory) if p.lower().endswith(VIDEO_EXT)]
    if frames:
        return frames
    extra = sorted(os.path.join(directory, n) for n in os.listdir(directory)
                   if n.lower().endswith(VIDEO_EXT) and not n.startswith("."))
    return extra


def probe_duration(path: str) -> Optional[float]:
    ffprobe = os.path.join(os.path.dirname(ffmpeg_bin()), "ffprobe")
    if not os.path.exists(ffprobe):
        return None
    try:
        out = subprocess.run([ffprobe, "-v", "error", "-show_entries", "format=duration",
                              "-of", "json", path], capture_output=True, text=True, timeout=60)
        return float(json.loads(out.stdout)["format"]["duration"])
    except Exception:  # noqa: BLE001
        return None


def make_video(directory: str, fps: Optional[float] = None, out: Optional[str] = None,
               target_seconds: Optional[float] = None, height: int = 1080,
               crf: int = 18, deflicker: bool = False, log=print) -> dict:
    if not have_ffmpeg():
        raise RuntimeError("找不到 ffmpeg：brew install ffmpeg / apt install ffmpeg")
    frames = video_frames(directory)
    if len(frames) < 2:
        raise RuntimeError(f"{directory} 里没有可用的 jpg 帧（RAW 先转 JPEG）")
    if target_seconds:
        fps = max(1.0, len(frames) / target_seconds)
    fps = float(fps or 25)
    out = out or os.path.join(directory, f"{os.path.basename(os.path.normpath(directory))}_{int(round(fps))}fps.mp4")
    # 奇数高宽 libx264 直接报错；统一缩到偶数高度
    vf = f"scale=-2:'trunc(min({height},ih)/2)*2'"
    if deflicker:
        vf += ",deflicker=mode=pm:size=10"
    cmd = [ffmpeg_bin(), "-y", "-loglevel", "error", "-framerate", f"{fps:.3f}",
           "-pattern_type", "glob", "-i", _frame_pattern(directory),
           "-vf", vf, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", str(crf),
           "-movflags", "+faststart", out]
    if not _frame_pattern(directory):
        # 没有 frame_* 帧（比如用户自己命名的图），改成按编号列表喂 concat
        cmd = _fallback_list_cmd(frames, fps, vf, crf, out)
    log("ffmpeg " + " ".join(cmd[1:6]) + " …")
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
    if p.returncode != 0 or not os.path.exists(out) or os.path.getsize(out) == 0:
        raise RuntimeError(f"ffmpeg 失败: {p.stderr.strip()[-300:]}")
    dur = probe_duration(out) or len(frames) / fps
    log(f"帧数 {len(frames)} @ {fps:.1f}fps -> {util.fmt_duration(dur)} : {out}")
    return {"file": out, "frames": len(frames), "fps": fps, "duration": dur}


def _frame_pattern(directory: str) -> Optional[str]:
    """ffmpeg 的 glob 区分大小写且不支持 [] 字符类：按实际扩展名建 pattern（真机回传是 .JPG）。"""
    for p in frames_in(directory):
        b = os.path.basename(p)
        if b.startswith("frame_") and b.lower().endswith(".jpg"):
            return os.path.join(directory, "frame_*" + os.path.splitext(b)[1])
    return None


def glob_ok(directory: str) -> bool:
    return any(p.lower().endswith(".jpg") and os.path.basename(p).startswith("frame_")
               for p in frames_in(directory))


def _concat_list(frames, fps) -> str:
    import tempfile
    listing = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False)
    for f in frames:
        listing.write(f"file '{os.path.abspath(f)}'\nduration {1.0 / fps:.6f}\n")
    listing.write(f"file '{os.path.abspath(frames[-1])}'\n")  # 补最后一帧，否则末帧时长丢
    listing.close()
    return listing.name


def _fallback_list_cmd(frames, fps, vf, crf, out):
    return [ffmpeg_bin(), "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
            "-i", _concat_list(frames, fps), "-vf", vf + ",fps=" + f"{fps}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", str(crf),
            "-movflags", "+faststart", out]


def make_gif(directory: str, fps: float = 12, width: int = 640, out: Optional[str] = None, log=print) -> dict:
    if not have_ffmpeg():
        raise RuntimeError("找不到 ffmpeg")
    frames = video_frames(directory)
    if len(frames) < 2:
        raise RuntimeError("帧不够")
    out = out or os.path.join(directory, f"{os.path.basename(os.path.normpath(directory))}.gif")
    scale = f"scale={width}:-2:flags=lanczos"
    pattern = _frame_pattern(directory)
    palette = os.path.splitext(out)[0] + "_palette.png"
    if pattern:
        base = ["-framerate", f"{fps}", "-pattern_type", "glob", "-i", pattern]
    else:
        base = ["-f", "concat", "-safe", "0", "-i", _concat_list(frames, fps)]
    p1 = subprocess.run([ffmpeg_bin(), "-y", "-loglevel", "error", *base,
                         "-vf", f"{scale},palettegen", palette], capture_output=True, text=True)
    if p1.returncode != 0:
        raise RuntimeError(f"gif 调色板失败: {p1.stderr[-200:]}")
    p2 = subprocess.run([ffmpeg_bin(), "-y", "-loglevel", "error", *base, "-i", palette,
                         "-lavfi", f"{scale}[x];[x][1:v]paletteuse=dither=bayer", out],
                        capture_output=True, text=True)
    if p2.returncode != 0 or not os.path.exists(out):
        raise RuntimeError(f"gif 合成失败: {p2.stderr[-200:]}")
    log(f"GIF: {out}")
    return {"file": out, "frames": len(frames), "fps": fps}
