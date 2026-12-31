# Fengniao (风鸟摄影) — give your old DSLR an AI agent

Tether a **2008 Canon EOS 5D Mark II** over USB and let an AI agent drive it:
scene presets, closed-loop auto exposure, timelapse with resume, video / GIF / stacking —
plus a desktop app that looks like the 5D2's own back panel and a chat bar where you can just say
*"this is too dark"* or *"set the aperture to 5.6"*.

Built on [`gphoto2` / `libgphoto2`](https://github.com/gphoto/libgphoto2) (PTP over USB). macOS / Linux.
Full docs in Chinese: [README.md](README.md).

## Screenshots

![Demo: live view → "set aperture 5.6" → MENU → playback](docs/screenshots/demo.gif)

| Live view + AI chat sidebar | "Set aperture to 5.6" → confirmed by camera read-back |
|---|---|
| ![live](docs/screenshots/01-live.png) | ![ai](docs/screenshots/02-ai-set-aperture.png) |
| **MENU (4 tabs, mouse-clickable)** | **Playback** |
| ![menu](docs/screenshots/03-menu.png) | ![play](docs/screenshots/04-play.png) |

All captured live with a real 5D Mark II attached — not mock-ups.

## Why not just a gphoto2 wrapper?

| | gphoto2 CLI | digiCamControl | Magic Lantern | **Fengniao** |
|---|---|---|---|---|
| No firmware hacks | ✅ | ✅ | ❌ | ✅ |
| macOS / Linux | ✅ | ❌ Windows only | ✅ | ✅ |
| Scene presets (bird / moon / stars / snow / portrait / traffic) | ❌ | partial | partial | ✅ matched against real camera choices |
| Closed-loop auto exposure (shoot → measure → adjust) | ❌ | ❌ | ❌ | ✅ |
| Timelapse: resume / retries / gradient adaptation | ❌ | partial | ✅ | ✅ |
| Finishing: deflicker / GIF / stacking (star trails, denoise) | ❌ | ✅ | ✅ | ✅ |
| BULB long exposure over USB | ✅ (script it) | ✅ | ✅ | ✅ |
| **Natural language → AI agent drives the camera** | ❌ | ❌ | ❌ | ✅ |

How auto exposure works: shoot → measure median luma and clipped highlights → correct shutter
(bigger steps when highlights clip) → shoot again; converges within 1/3 stop in 3-5 frames,
falls back to ISO at the shutter limit. Moon / star fields skip the loop and use fixed settings.

## Install

```bash
git clone https://github.com/qhdhao13/fengniao-photography.git
cd fengniao-photography

# deps: gphoto2 + ffmpeg + Pillow (numpy optional, speeds up stacking)
brew install gphoto2 ffmpeg && pip install -e ".[eos]"   # macOS (eos = python-gphoto2)
# sudo apt install gphoto2 ffmpeg && pip install -e .     # Debian/Ubuntu

fengniao --version
```

No install needed: `./bin/fengniao ...` runs from the checkout.

### Tethering checklist (99% of failures are these three)

1. A **USB data cable** (not charge-only), camera powered on.
2. Camera menu → Communication → **PTP** (not EOS Utility).
3. Quit Image Capture / Photos / EOS Utility (they grab the PTP device on macOS).

```bash
fengniao doctor     # deps / USB layer / grabbing processes / camera present
fengniao detect     # prints: Canon EOS 5D Mark II
```

## Quick start

```bash
fengniao info                          # model / battery / current settings
fengniao preset stars                  # apply a scene preset
fengniao shoot 3 --out ~/Pictures/fengniao/test
fengniao auto --target 0.45 --iters 5  # closed-loop auto exposure
fengniao timelapse 3 1000 --out ~/Pictures/fengniao/cloud
fengniao timelapse 5 --duration 1800 --adapt 10   # 30 min, re-meter every 10 frames
fengniao video ~/Pictures/fengniao/cloud --fps 25 --deflicker
fengniao gif  ~/Pictures/fengniao/cloud --fps 12 --width 640
fengniao bulb 45 --out ~/Pictures/fengniao/bulb   # Canon EOS BULB, seconds
fengniao stack trails ~/Pictures/fengniao/stars   # star trails (per-pixel max)
fengniao stack stars  ~/Pictures/fengniao/stars   # star-field denoise (mean)
fengniao zoom 5                        # live-view magnify 5x / 10x, prints sharpness
fengniao focus --seconds 20            # focus aid: sharpness readout while you turn the ring
fengniao web --port 8000               # browser live view / zoom / shoot / record
fengniao set imageformat "RAW + L"     # keep CR2 + a full-size JPEG for the pipeline
```

## Desktop app — a 5D2 back panel + an AI chat sidebar

```bash
scripts/make_app.sh       # builds 风鸟摄影智能体.app on ~/Desktop (Tkinter)
# or: python3 fengniao/gui.py
```

- The window renders an **EOS 5D Mark II back** with a working 4:3 LCD: live view with 5D2-style
  overlays (quality / battery / shots left, mode / shutter / aperture / ISO, exposure scale,
  AF box, optional 3×3 grid), plus MENU / INFO. / ▶ / 🗑 / 🔍 / SET buttons, the main dial,
  the quick-control dial and the shutter — all clickable.
- **MENU** has 4 tabs (Shoot / Playback / Fengniao / Settings): preset, auto-exposure, burst,
  BULB, timelapse, focus aid, composition scoring, video, stacking, reset camera clock, etc.
- **Playback** browses recent shots, zooms 5x/10x, deletes with confirmation.
- **AI sidebar (风鸟 AI)**: latest thumbnail (click → playback), chat, input box, quick phrases.

What you can say to it:

- **Closed loop**: *"this one is too dark"* / *"too bright"* / *"a bit blurry"* / *"retake"* / *"happy with it"*
  → it changes exposure compensation (shutter in manual, then ISO at the limit), shoots again,
  measures median luma / sharpness (centre Laplacian variance) and reports real numbers, up to 3 rounds.
- **Direct parameter setting**: *"set aperture to 5.6"*, *"ISO 400"*, *"shutter 1/125"*,
  *"reset exposure compensation"*, *"ISO one stop up"*, *"quality RAW+L"*, *"switch to M"*.
  Values are matched against the camera's **actual** choices — if the lens tops out at f/4 it answers
  *"can't set f/2.8, max is f/4"* instead of pretending. Success is only reported after the camera
  **reads back** the value.
- **Agents / models** (sidebar → Settings): create multiple agents — Auto / rules-only offline /
  local Ollama / DeepSeek / any OpenAI-compatible endpoint — each with model, base URL, API key and
  persona. Config lives in `~/.config/fengniao/ai.json` (chmod 600, keys never in the repo).
  Intent parsing runs on offline rules first; the model is only a fallback.

## AI agent takeover (CLI)

`docs/hermes-skill.md` is a skill for [Hermes Agent](https://hermes-agent.nousresearch.com/docs) —
drop it into `~/.hermes/skills/` and just say:

> "Shoot the clouds with fengniao for 40 minutes, then make the video."
> "The snow is too bright — pull exposure down and pick the best of 5 shots."
> "Start the star timelapse at 21:00, 300 frames, then stack and denoise."

The agent handles `doctor` → preset → closed-loop exposure → timelapse → compose / stack → report.

## Scene presets

| Preset | Settings | Notes |
|---|---|---|
| `bird` | M · 1/1000 · f/5.6 · ISO 400 | AI Servo + burst on the body; USB trigger has ~1 s lag |
| `moon` | M · 1/125 · f/8 · ISO 200 | Looney 11; spot metering on the body (evaluative blows out the moon) |
| `stars` | M · 20 s · f/2.8 · ISO 3200 · 3800 K | manual ∞ focus, 500-rule max exposure |
| `snow` | Av · f/8 · ISO 400 · +1.3 EV · 6500 K | snow under-exposes and turns blue; verify with `auto` |
| `portrait` | Av · f/2.8 · ISO 400 | skip the closed loop; AF on the body, then switch to MF |
| `traffic` | M · 2 s · f/8 · ISO 100 | timelapse interval = shutter + ~1 s |

Presets are semantic values matched against the camera's real `choices`; anything that doesn't match
is reported as `skipped: xxx (reason)` instead of being silently ignored.

## Status & limits

v0.2.0 — 144 offline tests pass (mock 5D2 + fake python-gphoto2, macOS/Linux CI). Verified on a real
5D2: detect / info / preview / shoot / auto / bulb / timelapse / video / gif / zoom / focus / web /
desktop app / AI chat (closed loop and direct parameter setting with read-back).
Known limits (measured, not sugar-coated):

- USB2 cadence: JPEG 5-7 MB ≈ 2-3 s/frame, RAW 25 MB ≈ 6-8 s/frame (`--card` gets to ~2 s intervals).
- No metering readout and no metering mode over PTP; set it on the body.
- Remote focus is coarse steps only; moving subjects rely on the body's AI Servo.
- 5D2 exposures beyond 30 s need BULB (`fengniao bulb`).
- Hour-long timelapses: use the AC adapter (ACK-E6); an LP-E6 is good for ~850 shots.

## Tests

```bash
python -m unittest discover -s tests -v   # 144 offline cases
python tests/live_smoke.py                # real camera smoke test with timings
```

`tests/mock_gphoto2.py` emulates a 5D2's PTP behaviour (config/choices, synthetic JPEG brightness
from current settings), so closed-loop exposure, timelapse resume, retries, video and stacking are
all testable without hardware. CI runs ubuntu/macos × py3.10/3.12.

License: MIT
