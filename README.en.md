# Fengniao (风鸟摄影) — give your old DSLR an AI copilot

Tether a 2008 Canon EOS 5D Mark II over USB and let an AI agent drive it:
scene presets, closed-loop auto exposure, timelapse with resume, video / GIF / stacking.

Built on [`gphoto2` / `libgphoto2`](https://github.com/gphoto/libgphoto2) (PTP over USB). macOS / Linux.
Full docs (Chinese): [README.md](README.md).

## Why not just gphoto2?

- **Scene presets** (bird / moon / stars / snow / portrait / traffic) written as semantic values and
  resolved against whatever choices the attached camera exposes — so they also work on other PTP models.
- **Closed-loop auto exposure**: shoot → measure median luma + clipped highlights → adjust shutter
  (falls back to ISO at the limit) → repeat, converging within 1/3 stop in 3-5 frames.
  Not used for moon/night scenes where a dark frame biases the meter.
- **Timelapse engine**: resume from the last frame, retries + offline wait, CSV log,
  `--duration` / `--until`, and `--adapt N` to re-meter every N frames for sunset gradients.
- **Post**: `video` (target length / deflicker), `gif`, `stack trails|stars|deflicker`.
- **BULB** long exposures for Canon EOS via `eosremoterelease`.
- **`doctor`** diagnoses dependencies, USB layer, grabbing processes (macOS Image Capture / PTPCamera).
- **AI agent friendly**: `docs/hermes-skill.md` lets an agent do the whole chain from a sentence.

## Install

```bash
git clone https://github.com/qhdhao13/fengniao-photography.git
cd fengniao-photography
brew install gphoto2 ffmpeg && pip install -e .     # macOS
# sudo apt install gphoto2 ffmpeg && pip install -e .   # Debian/Ubuntu
fengniao doctor
```

Or run without installing: `./bin/fengniao doctor`.

## Quick start

```bash
fengniao detect
fengniao preset stars
fengniao shoot 1
fengniao auto --target 0.45
fengniao timelapse 3 1000 --out ~/Pictures/fengniao/cloud
fengniao video ~/Pictures/fengniao/cloud --fps 25 --deflicker
```

## Tests

```bash
python -m unittest discover -s tests -v   # 37 offline cases against a mock 5D2 (state machine + synthetic exposure)
```

## Status & limits

v0.2.0 — offline pipeline verified by mock camera tests and CI. Real-hardware verification on a
5D2 is in progress. Known limits: tether cadence floor ~3-4s/frame for JPEG and ~8s for RAW over
USB2 (use `--card` for 1-2s intervals), no metering readout or metering mode over PTP, coarse
remote focus only, and hour-long runs need an AC adapter.

License: MIT
