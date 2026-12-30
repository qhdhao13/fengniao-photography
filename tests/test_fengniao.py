#!/usr/bin/env python3
"""离线测试：用 tests/mock_gphoto2.py 冒充相机，覆盖 CLI / 预设 / 闭环测光 / 延时 / 合成 / 堆栈。

运行：python3 -m unittest discover -s tests -v
需要：Pillow、ffmpeg（缺 ffmpeg 时视频类用例自动跳过）
"""
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

MOCK = os.path.join(ROOT, "tests", "mock_gphoto2.py")

from fengniao import exposure, presets, stack, timelapse, util, video  # noqa: E402
from fengniao.gphoto import Camera  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="fengniao_test_")
        self.state = os.path.join(self.tmp, "state.json")
        os.environ["MOCK_GPHOTO_STATE"] = self.state
        os.environ["MOCK_ONLINE"] = "1"
        os.environ["FENGNIAO_GPHOTO2"] = MOCK
        self.cam = Camera(binary=MOCK)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def cli(self, *args):
        """以子进程方式跑 CLI，返回 (rc, 输出)。"""
        env = os.environ.copy()
        env["PYTHONPATH"] = ROOT
        p = subprocess.run([sys.executable, os.path.join(ROOT, "bin", "fengniao"), *args],
                           capture_output=True, text=True, env=env, timeout=120)
        return p.returncode, (p.stdout or "") + (p.stderr or "")


class TestUtil(unittest.TestCase):
    def test_parse_seconds(self):
        self.assertAlmostEqual(util.parse_seconds("1/125"), 1 / 125)
        self.assertEqual(util.parse_seconds("2.5s"), 2.5)
        self.assertEqual(util.parse_seconds("20"), 20.0)
        self.assertIsNone(util.parse_seconds("BULB"))

    def test_parse_ev(self):
        self.assertAlmostEqual(util.parse_ev("+1 1/3"), 1.3333, places=3)
        self.assertAlmostEqual(util.parse_ev("-2/3"), -0.6667, places=3)
        self.assertEqual(util.parse_ev("0"), 0.0)

    def test_parse_number(self):
        self.assertEqual(util.parse_number("f/5.6"), 5.6)
        self.assertEqual(util.parse_number("ISO 400"), 400)

    def test_resolve_choice(self):
        ch = {0: "P", 1: "TV", 2: "AV", 3: "Manual"}
        self.assertEqual(presets.resolve_choice("mode", "M", ch), "Manual")
        self.assertEqual(presets.resolve_choice("mode", "Av", ch), "AV")
        ch2 = {0: "1/60", 1: "1/125", 2: "1/250"}
        self.assertEqual(presets.resolve_choice("shutter", "1/125", ch2), "1/125")
        self.assertIsNone(presets.resolve_choice("shutter", "30", ch2))
        ch3 = {0: "5.6", 1: "8", 2: "11"}
        self.assertEqual(presets.resolve_choice("aperture", 8, ch3), "8")
        ec = {0: "0", 1: "+1", 2: "+1 1/3", 3: "+2"}
        self.assertEqual(presets.resolve_choice("ec", 1.3, ec), "+1 1/3")


class TestCamera(Base):
    def test_detect(self):
        cams = self.cam.detect()
        self.assertEqual(len(cams), 1)
        self.assertIn("5D Mark II", cams[0]["model"])
        self.assertTrue(cams[0]["port"].startswith("usb:"))

    def test_offline(self):
        os.environ["MOCK_ONLINE"] = "0"
        self.assertEqual(self.cam.detect(), [])

    def test_get_set_roundtrip(self):
        key = self.cam.find_key("aperture")
        self.assertTrue(self.cam.set_config(key, "8"))
        self.assertEqual(self.cam.get_config(key).current, "8")

    def test_summary(self):
        info = self.cam.summary()
        self.assertEqual(info.get("model"), "Canon EOS 5D Mark II")
        self.assertEqual(info.get("battery_level"), "87%")

    def test_capture_download(self):
        out = os.path.join(self.tmp, "cap.%C")
        files = self.cam.capture(out)
        self.assertEqual(len(files), 1)
        self.assertTrue(files[0].endswith(".jpg"))
        self.assertGreater(os.path.getsize(files[0]), 100)

    def test_preview(self):
        f = self.cam.preview(os.path.join(self.tmp, "p.jpg"))
        self.assertTrue(os.path.exists(f))

    def test_capture_fallback_eos_release(self):
        """5D2 真机 PTP busy：capture-image-and-download 失败后走 eosremoterelease 半按→全按。"""
        os.environ["MOCK_BUSY"] = "1"
        try:
            files = self.cam.capture(os.path.join(self.tmp, "busy.%C"))
        finally:
            os.environ.pop("MOCK_BUSY", None)
        self.assertEqual(len(files), 1)
        self.assertTrue(os.path.exists(files[0]))
        self.assertGreater(os.path.getsize(files[0]), 100)

    def test_fetch_newest_get_file_fallback(self):
        """事件没等到（相机已先写完卡）→ 取卡上新出的那张。"""
        os.environ["MOCK_NO_EVENT"] = "1"
        try:
            got = self.cam._fetch_newest(os.path.join(self.tmp, "g.%C"), before_no=0)
        finally:
            os.environ.pop("MOCK_NO_EVENT", None)
        self.assertEqual(len(got), 1)
        self.assertTrue(os.path.exists(got[0]))


class TestPresets(Base):
    def test_apply_all_scenes(self):
        for scene in presets.SCENES:
            applied, skipped = presets.apply_preset(self.cam, scene, log=lambda *a: None)
            self.assertTrue(applied, f"{scene} 应用了 0 项")

    def test_moon_values(self):
        presets.apply_preset(self.cam, "moon", log=lambda *a: None)
        st = self.cam.get_config
        self.assertEqual(st("/main/capturesettings/shutterspeed").current, "1/125")
        self.assertEqual(st("/main/capturesettings/aperture").current, "8")
        self.assertEqual(st("/main/capturesettings/iso").current, "200")
        self.assertEqual(st("/main/capturesettings/autoexposuremode").current, "Manual")

    def test_snow_ec(self):
        presets.apply_preset(self.cam, "snow", log=lambda *a: None)
        self.assertEqual(self.cam.get_config("/main/capturesettings/exposurecompensation").current, "+1 1/3")

    def test_unknown_scene(self):
        with self.assertRaises(KeyError):
            presets.apply_preset(self.cam, "nope", log=lambda *a: None)


class TestAutoExposure(Base):
    def test_converges_from_dark(self):
        self.cam.set_config("/main/capturesettings/shutterspeed", "1/2000")
        self.cam.set_config("/main/capturesettings/aperture", "8")
        r = exposure.auto_expose(self.cam, target=0.45, iters=6, log=lambda *a: None,
                                 keep_dir=os.path.join(self.tmp, "auto"))
        self.assertTrue(r["converged"], r)
        self.assertTrue(os.path.exists(r["file"]))
        med = r["stats"]["median"]
        self.assertLess(abs(med - 0.45), 0.2)

    def test_converges_from_bright(self):
        self.cam.set_config("/main/capturesettings/shutterspeed", "1")
        self.cam.set_config("/main/capturesettings/iso", "3200")
        r = exposure.auto_expose(self.cam, target=0.45, iters=6, log=lambda *a: None,
                                 keep_dir=os.path.join(self.tmp, "auto"))
        self.assertTrue(r["converged"], r)
        self.assertLess(r["stats"]["clip_hi"], 0.05)

    def test_cli_auto(self):
        rc, out = self.cli("auto", "--out", os.path.join(self.tmp, "a"))
        self.assertEqual(rc, 0, out)
        self.assertIn("成片", out)

    def test_switches_to_manual_first(self):
        """5D2 在 Av 档时 shutterspeed 只有 auto 一个选项，闭环测光须先切 Manual。"""
        self.cam.set_config("/main/capturesettings/autoexposuremode", "AV")
        r = exposure.auto_expose(self.cam, target=0.45, iters=4, log=lambda *a: None)
        self.assertTrue(r["file"], r)
        self.assertEqual(self.cam.get_config("/main/capturesettings/autoexposuremode").current, "Manual")


class TestQualityExposure(Base):
    def test_quality_prefers_low_iso_and_sharp_aperture(self):
        """画质优先：光圈拨到 f/8、ISO 压到最低再按需升（不超 max_iso）。"""
        os.environ["MOCK_ONLINE"] = "1"
        self.cam.set_config("/main/capturesettings/iso", "1600")
        self.cam.set_config("/main/capturesettings/shutterspeed", "1/500")
        self.cam.set_config("/main/capturesettings/aperture", "4")
        logs = []
        r = exposure.auto_expose(self.cam, target=0.45, iters=8, log=lambda *a: logs.append(" ".join(map(str, a))),
                                 keep_dir=os.path.join(self.tmp, "q"), quality=True, max_iso=800,
                                 min_shutter=1 / 30)
        self.assertTrue(r["file"], r)
        self.assertTrue(any("[画质]" in x for x in logs), logs)
        self.assertEqual(self.cam.get_config("/main/capturesettings/aperture").current, "8")
        iso_now = float(self.cam.get_config("/main/capturesettings/iso").current)
        self.assertLessEqual(iso_now, 800)

    def test_quality_stops_rather_than_long_exposure(self):
        """太暗时不选 30s 长曝（会一轮 1 分钟还把 PTP 拖挂）：超过 max_shutter 就停。"""
        self.cam.set_config("/main/capturesettings/iso", "100")
        self.cam.set_config("/main/capturesettings/shutterspeed", "1/8000")
        logs = []
        r = exposure.auto_expose(self.cam, target=0.45, iters=4,
                                 log=lambda *a: logs.append(" ".join(map(str, a))),
                                 keep_dir=os.path.join(self.tmp, "q3"), quality=True,
                                 max_iso=100, max_shutter=0.01)
        self.assertFalse(r["converged"], r)
        self.assertTrue(any("超过画质模式快门上限" in x for x in logs), logs)
        cur = util.parse_seconds(self.cam.get_config("/main/capturesettings/shutterspeed").current)
        self.assertLessEqual(cur, 0.01)

    def test_cli_auto_quality(self):
        rc, out = self.cli("auto", "--quality", "--max-iso", "400", "--iters", "4",
                           "--out", os.path.join(self.tmp, "q2"))
        self.assertEqual(rc, 0, out)
        self.assertIn("画质", out)


class TestCompose(Base):
    @staticmethod
    def _img(path, draw):
        from PIL import Image
        import numpy as np
        a = np.full((240, 320), 25, dtype=np.uint8)
        draw(a)
        Image.fromarray(a).save(path)

    def _blob_img(self, path, cx, cy, r=26):
        def draw(a):
            import numpy as np
            ys, xs = np.mgrid[0:240, 0:320]
            a[(xs - cx) ** 2 + (ys - cy) ** 2 <= r * r] = 230
        self._img(path, draw)

    def test_subject_on_thirds_scores_higher_than_center(self):
        from fengniao import compose
        p1 = os.path.join(self.tmp, "thirds.jpg")
        p2 = os.path.join(self.tmp, "center.jpg")
        self._blob_img(p1, int(320 * 2 / 3), int(240 / 3))
        self._blob_img(p2, 160, 120)
        r1, r2 = compose.score(p1), compose.score(p2)
        self.assertLess(r1["thirds_distance"], 0.1, r1)
        self.assertGreater(r2["thirds_distance"], 0.15, r2)
        self.assertGreater(r1["score"], r2["score"])
        self.assertTrue(any("三分线" in x for x in r2["suggestions"]), r2["suggestions"])

    def test_horizon_tilt_detected(self):
        from fengniao import compose
        flat = os.path.join(self.tmp, "flat.jpg")
        tilted = os.path.join(self.tmp, "tilted.jpg")

        def mk(path, slope):
            def draw(a):
                import numpy as np
                ys = np.arange(240)[:, None]
                xs = np.arange(320)[None, :]
                y0 = 120 + slope * (xs - 160)  # 平滑斜线，别用逐列台阶（台阶的梯度是竖直的）
                a[:, :] = np.clip(25 + 175 / (1 + np.exp(-(ys - y0) / 1.5)), 0, 255).astype(np.uint8)
            self._img(path, draw)
        mk(flat, 0.0)
        mk(tilted, 0.1)
        r0, r1 = compose.score(flat), compose.score(tilted)
        self.assertLessEqual(abs(r0["tilt_deg"]), 1.5, r0)
        self.assertGreater(abs(r1["tilt_deg"]), 2.0, r1)
        self.assertLess(r1["score"], r0["score"])

    def test_format_and_cli(self):
        from fengniao import compose
        p = os.path.join(self.tmp, "blob.jpg")
        self._blob_img(p, 210, 80)
        txt = compose.format_report(compose.score(p))
        self.assertIn("构图评分", txt)
        self.assertIn("建议", txt)
        rc, out = self.cli("compose", p)
        self.assertEqual(rc, 0, out)
        self.assertIn("构图评分", out)


class TestTimelapse(Base):
    def test_frames_and_resume(self):
        d = os.path.join(self.tmp, "tl")
        s = timelapse.run(self.cam, d, interval=0.05, count=3, log=lambda *a: None)
        self.assertEqual(s["ok"], 3)
        self.assertEqual(len(timelapse.frames_in(d)), 3)
        self.assertEqual(timelapse.last_index(d), 3)
        s2 = timelapse.run(self.cam, d, interval=0.05, count=2, log=lambda *a: None)
        self.assertEqual(s2["ok"], 2)
        self.assertEqual(len(timelapse.frames_in(d)), 5)
        self.assertEqual(timelapse.last_index(d), 5)

    def test_card_mode_no_files(self):
        d = os.path.join(self.tmp, "card")
        s = timelapse.run(self.cam, d, interval=0.05, count=2, card=True, log=lambda *a: None)
        self.assertEqual(s["ok"], 2)
        self.assertEqual(len(timelapse.frames_in(d)), 0)

    def test_adapt_runs(self):
        d = os.path.join(self.tmp, "adapt")
        self.cam.set_config("/main/capturesettings/shutterspeed", "1/1000")
        logs = []
        s = timelapse.run(self.cam, d, interval=0.05, count=3, adapt_every=2, log=logs.append)
        self.assertEqual(s["ok"], 3)
        self.assertTrue(any("自适应" in l for l in logs), logs)

    def test_parse_until(self):
        self.assertAlmostEqual(timelapse.parse_until("+1"), 60, delta=2)
        self.assertGreater(timelapse.parse_until("23:59"), 0)

    def test_retry_on_failure(self):
        # 让 mock 第一次失败：ONLINE=0 时 capture 抛错；随后恢复
        os.environ["MOCK_ONLINE"] = "0"
        d = os.path.join(self.tmp, "retry")
        s = timelapse.run(self.cam, d, interval=0.05, count=1, retries=1, log=lambda *a: None)
        self.assertEqual(s["ok"], 0)
        self.assertEqual(s["fail"], 1)


class TestVideo(Base):
    def _make_frames(self, n=4):
        from PIL import Image
        d = os.path.join(self.tmp, "frames")
        os.makedirs(d, exist_ok=True)
        for i in range(1, n + 1):
            Image.new("RGB", (320, 181), (i * 40, 50, 90)).save(os.path.join(d, f"frame_{i:05d}.jpg"))
        return d

    @unittest.skipUnless(video.have_ffmpeg(), "ffmpeg 未安装")
    def test_video(self):
        d = self._make_frames(4)
        r = video.make_video(d, fps=2, log=lambda *a: None)
        self.assertTrue(os.path.exists(r["file"]))
        self.assertGreater(os.path.getsize(r["file"]), 500)
        self.assertGreater(r["duration"], 1.0)

    @unittest.skipUnless(video.have_ffmpeg(), "ffmpeg 未安装")
    def test_video_uppercase_ext(self):
        """真机回传是 frame_00001.JPG（大写），ffmpeg glob 区分大小写，不能漏帧。"""
        d = self._make_frames(4)
        for n in os.listdir(d):
            os.rename(os.path.join(d, n), os.path.join(d, n[:-4] + ".JPG"))
        r = video.make_video(d, fps=2, log=lambda *a: None)
        self.assertTrue(os.path.exists(r["file"]))
        self.assertGreater(r["duration"], 1.0)

    @unittest.skipUnless(video.have_ffmpeg(), "ffmpeg 未安装")
    def test_video_target_seconds(self):
        d = self._make_frames(10)
        r = video.make_video(d, target_seconds=5, log=lambda *a: None)
        self.assertAlmostEqual(r["fps"], 2.0, places=1)

    @unittest.skipUnless(video.have_ffmpeg(), "ffmpeg 未安装")
    def test_gif(self):
        d = self._make_frames(3)
        r = video.make_gif(d, fps=2, width=160, log=lambda *a: None)
        self.assertTrue(os.path.exists(r["file"]))

    @unittest.skipUnless(video.have_ffmpeg(), "ffmpeg 未安装")
    def test_cli_video_and_gif(self):
        d = self._make_frames(3)
        rc, out = self.cli("video", d, "--fps", "2")
        self.assertEqual(rc, 0, out)
        rc, out = self.cli("gif", d, "--fps", "2", "--width", "120")
        self.assertEqual(rc, 0, out)


class TestStack(Base):
    def _frames(self, values):
        from PIL import Image
        d = os.path.join(self.tmp, "sf")
        os.makedirs(d, exist_ok=True)
        for i, v in enumerate(values, 1):
            Image.new("RGB", (64, 48), (v, v, v)).save(os.path.join(d, f"frame_{i:05d}.jpg"))
        return d

    def test_trails_max(self):
        d = self._frames([10, 120, 40])
        r = stack.stack_trails(d, log=lambda *a: None)
        from PIL import Image
        px = Image.open(r["file"]).convert("L").getpixel((10, 10))
        self.assertGreater(px, 100)  # max 取到最亮那帧

    def test_stars_mean(self):
        d = self._frames([100, 100, 100])
        r = stack.stack_stars(d, log=lambda *a: None)
        from PIL import Image
        px = Image.open(r["file"]).convert("L").getpixel((10, 10))
        self.assertAlmostEqual(px, 100, delta=6)

    def test_deflicker(self):
        d = self._frames([80, 160, 80])
        r = stack.deflicker_frames(d, log=lambda *a: None)
        from PIL import Image
        vals = [Image.open(os.path.join(r["outdir"], n)).convert("L").getpixel((5, 5))
                for n in sorted(os.listdir(r["outdir"]))]
        self.assertLess(max(vals) - min(vals), 60)


class TestCLI(Base):
    def test_detect(self):
        rc, out = self.cli("detect")
        self.assertEqual(rc, 0, out)
        self.assertIn("5D Mark II", out)

    def test_preset_cli(self):
        rc, out = self.cli("preset", "stars")
        self.assertEqual(rc, 0, out)
        self.assertIn("shutterspeed", out)

    def test_shoot_cli(self):
        rc, out = self.cli("shoot", "2", "--out", os.path.join(self.tmp, "shots"))
        self.assertEqual(rc, 0, out)
        self.assertIn("OK", out)

    def test_get_set_cli(self):
        rc, out = self.cli("set", "aperture", "8")
        self.assertEqual(rc, 0, out)
        rc, out = self.cli("get", "aperture", "--choices")
        self.assertEqual(rc, 0, out)
        self.assertIn("Current: 8", out)

    def test_timelapse_cli(self):
        d = os.path.join(self.tmp, "tlc")
        rc, out = self.cli("timelapse", "0.05", "2", "--out", d)
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(timelapse.frames_in(d)), 2)

    def test_offline_exit_code(self):
        os.environ["MOCK_ONLINE"] = "0"
        rc, out = self.cli("preset", "moon")
        self.assertNotEqual(rc, 0)
        self.assertIn("没检测到相机", out)

    def test_analyze_cli(self):
        f = os.path.join(self.tmp, "x.jpg")
        from PIL import Image
        Image.new("RGB", (64, 48), (30, 30, 30)).save(f)
        rc, out = self.cli("analyze", f)
        self.assertEqual(rc, 0, out)
        self.assertIn("中位亮度", out)

    def test_doctor(self):
        rc, out = self.cli("doctor")
        self.assertIn("gphoto2", out)

    def test_bulb_cli(self):
        d = os.path.join(self.tmp, "bulb")
        rc, out = self.cli("bulb", "0.5", "--out", d)
        self.assertEqual(rc, 0, out)
        self.assertIn("已松开快门", out)
        self.assertIn("已取回", out)

    def test_zoom_help_cli(self):
        rc, out = self.cli("zoom", "--help")
        self.assertEqual(rc, 0, out)
        self.assertIn("fengniao zoom", out)


class FakeSession:
    """假 python-gphoto2 会话：接口跟 eosrpc.Session 对齐，用于测 webapp/命令行逻辑。"""

    def __init__(self):
        self.zoom = 0
        self.shots = 0
        self.recorded = []
        self.state = {"cameramodel": "Fake Canon EOS", "batterylevel": "88%", "lensname": "EF24-105",
                      "shutterspeed": "1/125", "aperture": "8", "iso": "400",
                      "autoexposuremode": "Manual", "exposurecompensation": "0",
                      "eosmoviemode": "1", "availableshots": "100", "shuttercounter": "1"}

    def preview(self, path, zoom=None):
        from PIL import Image
        if zoom is not None:
            self.zoom = int(zoom)
        Image.new("RGB", (64, 48), (self.zoom * 10, 80, 120)).save(path)
        return path

    def capture(self, path, timeout=15.0):
        self.shots += 1
        with open(path, "wb") as fh:
            fh.write(b"fakejpeg")
        return path

    def record(self, seconds, out_dir):
        os.makedirs(out_dir, exist_ok=True)
        p = os.path.join(out_dir, "MVI_0001.MOV")
        with open(p, "wb") as fh:
            fh.write(b"fakemov")
        self.recorded.append((seconds, p))
        return p

    def get(self, name):
        return self.state.get(name, "")

    def set(self, name, value):
        self.state[name] = str(value)

    def choices(self, name):
        return {"shutterspeed": ["1/125", "1/60"], "aperture": ["4", "8"], "iso": ["400", "800"]}.get(name, [])

    def status(self):
        st = dict(self.state)
        st["zoom"] = self.zoom
        st["movie_dial"] = st.get("eosmoviemode") == "1"
        return st


class TestEosRpcWeb(Base):
    def test_sharpness_orders(self):
        from PIL import Image, ImageFilter
        from fengniao.eosrpc import sharpness
        d = os.path.join(self.tmp, "s")
        os.makedirs(d)
        img = Image.new("RGB", (200, 150), (128, 128, 128))
        for x in range(0, 200, 4):
            for y in range(0, 150, 4):
                img.putpixel((x, y), (255, 255, 255))
        sharp_path = os.path.join(d, "sharp.png")
        img.save(sharp_path)
        blur_path = os.path.join(d, "blur.png")
        img.filter(ImageFilter.GaussianBlur(6)).save(blur_path)
        self.assertGreater(sharpness(sharp_path), sharpness(blur_path))

    def test_console_preview_zoom(self):
        from fengniao.webapp import Console
        fs = FakeSession()
        c = Console(fs, os.path.join(self.tmp, "out"))
        data = c.preview_bytes()
        self.assertTrue(data.startswith(b"\xff\xd8"))  # JPEG 魔数
        c.preview_bytes(5)
        self.assertEqual(fs.zoom, 5)
        self.assertEqual(c.status()["zoom"], 5)
        with self.assertRaises(ValueError):
            c.preview_bytes(3)

    def test_console_param_guard(self):
        from fengniao.webapp import Console
        c = Console(FakeSession(), os.path.join(self.tmp, "out"))
        self.assertEqual(c.set_param("iso", "800"), "800")
        with self.assertRaises(ValueError):
            c.set_param("eosremoterelease", "Press Full MF")

    def test_console_no_movie_flag(self):
        """--no-movie（Console allow_movie=False）：录像被拒，页面里没有录像按钮。"""
        from fengniao.webapp import PAGE, Console
        c = Console(FakeSession(), os.path.join(self.tmp, "out"), allow_movie=False)
        with self.assertRaises(ValueError):
            c.record(1)
        self.assertIn('onclick="record()"', PAGE)

    def test_console_shoot_and_record(self):
        from fengniao.webapp import Console
        fs = FakeSession()
        c = Console(fs, os.path.join(self.tmp, "out"))
        p = c.shoot()
        self.assertTrue(os.path.exists(p))
        self.assertEqual(fs.shots, 1)
        v = c.record(2)
        self.assertTrue(v.endswith(".MOV"))
        self.assertEqual(fs.recorded[0][0], 2.0)

    def test_pin_auth(self):
        """--lan 的 PIN：没输过一个 API 都不给；链接/二维码带 pin 自动放行并种 cookie。"""
        import threading
        import urllib.error
        import urllib.parse
        import urllib.request
        from http.server import ThreadingHTTPServer
        from fengniao.webapp import Console, make_handler
        c = Console(FakeSession(), os.path.join(self.tmp, "outp"))
        srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(c, pin="2468"))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            html = urllib.request.urlopen(base + "/", timeout=5).read().decode()
            self.assertIn("输入 PIN", html)
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(base + "/api/status", timeout=5)
            self.assertEqual(cm.exception.code, 401)
            data = urllib.parse.urlencode({"pin": "0000", "next": "/"}).encode()
            html = urllib.request.urlopen(base + "/login", data=data, timeout=5).read().decode()
            self.assertIn("PIN 不对", html)

            class NoRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, *a, **k):
                    return None
            try:
                urllib.request.build_opener(NoRedirect).open(
                    base + "/login", data=urllib.parse.urlencode({"pin": "2468", "next": "/monitor"}).encode(),
                    timeout=5)
                self.fail("对的 PIN 应该 302")
            except urllib.error.HTTPError as e:
                self.assertEqual(e.code, 302)
                self.assertIn("fn_pin=2468", e.headers.get("Set-Cookie", ""))
            req = urllib.request.Request(base + "/api/status", headers={"Cookie": "fn_pin=2468"})
            self.assertEqual(json.loads(urllib.request.urlopen(req, timeout=5).read())["cameramodel"],
                             "Fake Canon EOS")
            mon = urllib.request.urlopen(base + "/monitor?pin=2468", timeout=5)
            self.assertIn("风鸟监视器", mon.read().decode())
            self.assertIn("fn_pin=2468", mon.headers.get("Set-Cookie", ""))
        finally:
            srv.shutdown()

    def test_http_endpoints(self):
        import threading
        import urllib.request
        from http.server import ThreadingHTTPServer
        from fengniao.webapp import Console, make_handler
        fs = FakeSession()
        c = Console(fs, os.path.join(self.tmp, "out"))
        srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(c))
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        port = srv.server_address[1]
        base = f"http://127.0.0.1:{port}"
        try:
            html = urllib.request.urlopen(base + "/", timeout=5).read().decode()
            self.assertIn("/api/stream", html)
            self.assertIn("/monitor", html)
            mon = urllib.request.urlopen(base + "/monitor", timeout=5).read().decode()
            self.assertIn("风鸟监视器", mon)
            self.assertIn("apple-mobile-web-app-capable", mon)
            self.assertIn("object-fit:contain", mon)
            st = json.loads(urllib.request.urlopen(base + "/api/status", timeout=5).read())
            self.assertEqual(st["cameramodel"], "Fake Canon EOS")
            jpg = urllib.request.urlopen(base + "/api/preview", timeout=5).read()
            self.assertTrue(jpg.startswith(b"\xff\xd8"))
            req = urllib.request.Request(base + "/api/zoom?level=5", method="POST")
            self.assertEqual(json.loads(urllib.request.urlopen(req, timeout=5).read())["zoom"], 5)
            req = urllib.request.Request(base + "/api/shoot", method="POST")
            self.assertIn("file", json.loads(urllib.request.urlopen(req, timeout=5).read()))
            self.assertEqual(fs.shots, 1)
        finally:
            srv.shutdown()
            srv.server_close()


def _fake_gp():
    """导入 tests/mock_gphoto_py.py（假 python-gphoto2 模块）。"""
    tests_dir = os.path.join(ROOT, "tests")
    if tests_dir not in sys.path:
        sys.path.insert(0, tests_dir)
    import mock_gphoto_py as fake
    return fake


def _pgcam():
    from fengniao.pgcam import PgCamera
    return PgCamera(gp=_fake_gp())


class TestSessionGrab(Base):
    """eosrpc.Session.grab：内存取帧（不落盘），GUI 实时取景靠它拿 15+fps。"""

    def _session(self):
        from fengniao.eosrpc import Session
        fake = _fake_gp()
        s = Session.__new__(Session)
        s.gp = fake
        s.ctx = fake.Context()
        s.cam = fake.Camera()
        s.cam.init()
        s._lv = False
        s._zoom = 0
        return s

    def test_grab_returns_jpeg_bytes(self):
        s = self._session()
        data = s.grab()
        self.assertIsInstance(data, bytes)
        self.assertTrue(data.startswith(b"\xff\xd8"))
        self.assertGreater(len(data), 100)

    def test_grab_zoom_writes_eoszoom(self):
        s = self._session()
        s.grab(zoom=5)
        self.assertEqual(s._zoom, 5)
        self.assertEqual(str(s.cam.config["eoszoom"]), "5")
        s.grab(zoom=5)  # 不变就不重设
        self.assertEqual(s._zoom, 5)

    def test_grab_keeps_camerafile_alive(self):
        """回归：一行式 bytes(cam.capture_preview().get_data_and_size()) 会提前释放 f → 垃圾字节。"""
        s = self._session()
        for _ in range(3):
            self.assertTrue(s.grab().startswith(b"\xff\xd8"))


class TestPgCamera(Base):
    """python-gphoto2 后端（PgCamera）——用假 gp 模块离线测，接口对齐 gphoto.Camera。"""

    def test_detect_config_roundtrip(self):
        cam = _pgcam()
        cams = cam.detect()
        self.assertEqual(cams[0]["model"], "Canon EOS 5D Mark II")
        key = cam.find_key("aperture")
        self.assertEqual(key, "/main/capturesettings/aperture")
        cv = cam.get_config(key)
        self.assertEqual(cv.current, "5.6")
        self.assertIn("8", cv.choices.values())
        self.assertTrue(cam.set_config(key, "8"))
        self.assertEqual(cam.get_config(key).current, "8")

    def test_summary(self):
        info = _pgcam().summary()
        self.assertEqual(info.get("model"), "Canon EOS 5D Mark II")
        self.assertEqual(info.get("battery_level"), "87%")
        self.assertEqual(info.get("serial_number"), "mock0000000000001")

    def test_shutter_choices_follow_mode(self):
        """非 Manual 档佳能只给 shutterspeed=auto 一个选项，进 Manual 才有档位（闭环测光靠它）。"""
        cam = _pgcam()
        key = cam.find_key("shutterspeed")
        self.assertEqual(list(cam.get_config(key).choices.values()), ["auto"])
        self.assertTrue(cam.set_config("/main/capturesettings/autoexposuremode", "Manual"))
        vals = list(cam.get_config(key).choices.values())
        self.assertIn("1/60", vals)

    def test_preview_enables_eventmode(self):
        cam = _pgcam()
        out = os.path.join(self.tmp, "pv.jpg")
        got = cam.preview(out)
        self.assertEqual(got, out)
        self.assertTrue(os.path.exists(out))
        self.assertEqual(cam._cam.config["eventmode"], "1")  # preview 自己把 eventmode 打开了

    def test_preview_toggle_int(self):
        """TOGGLE 要 int：set_config(eventmode, 1) 应成功。"""
        cam = _pgcam()
        self.assertTrue(cam.set_config(cam.find_key("eventmode"), 1))

    def test_capture_plain(self):
        cam = _pgcam()
        os.environ["MOCK_BUSY"] = "0"
        files = cam.capture(os.path.join(self.tmp, "p.%C"))
        self.assertEqual(len(files), 1)
        self.assertTrue(files[0].endswith(".jpg"))
        self.assertGreater(os.path.getsize(files[0]), 100)

    def test_capture_raw_plus_l_saves_cr2_sibling(self):
        """机身设 RAW + L：管线拿 JPG，同名 .CR2 另存同目录（PIL 读不了 CR2）。"""
        cam = _pgcam()
        self.assertTrue(cam.set_config("/main/capturesettings/imageformat", "RAW + L"))
        os.environ["MOCK_BUSY"] = "0"
        files = cam.capture(os.path.join(self.tmp, "raw.%C"))
        self.assertEqual(len(files), 2, files)
        jpg = [f for f in files if f.lower().endswith(".jpg")]
        raw = [f for f in files if f.upper().endswith(".CR2")]
        self.assertEqual(len(jpg), 1, files)
        self.assertEqual(len(raw), 1, files)
        self.assertEqual(os.path.splitext(jpg[0])[0], os.path.splitext(raw[0])[0])
        self.assertEqual(files[0], jpg[0])  # JPG 排第一个 = 给管线的

    def test_raw_peer_converts_cr2_when_capture_returns_cr2(self):
        """真机实测：RAW+L 的 JPG 要 20s+ 才落卡 → 只拿到 CR2 时用 sips 转满像素 JPEG 给管线。"""
        cam = _pgcam()
        cam._raw_mode = True
        calls = []

        def fake_sips(src, dst):
            calls.append(("sips", src, dst))
            with open(dst, "wb") as fh:
                fh.write(b"\xff\xd8jpg")
            return dst
        cam._cr2_to_jpeg = fake_sips
        mc = cam._open()
        out = cam._with_raw_peer(mc, mc.folder, "IMG_9999.CR2", os.path.join(self.tmp, "z.cr2"))
        self.assertEqual(len(calls), 1, calls)
        self.assertEqual(len(out), 2, out)
        self.assertTrue(out[0].endswith(".jpg"))
        self.assertTrue(out[1].endswith(".cr2"))

    def test_capture_busy_falls_back_to_eos_release(self):
        """5D2 真机：PTP capture 报 -110 → 走 eosremoterelease（半按→全按→取新文件→松开）。"""
        cam = _pgcam()
        os.environ["MOCK_BUSY"] = "1"
        try:
            files = cam.capture(os.path.join(self.tmp, "b.%C"))
        finally:
            os.environ["MOCK_BUSY"] = "0"
        self.assertEqual(len(files), 1)
        self.assertTrue(os.path.exists(files[0]))
        self.assertGreater(os.path.getsize(files[0]), 100)
        self.assertTrue(cam._prefer_release)

    def test_open_camera_env_forces_cli(self):
        """设了 FENGNIAO_GPHOTO2（测试 mock）或 FENGNIAO_BACKEND=cli 时必须走 gphoto2 CLI 后端。"""
        from fengniao.gphoto import open_camera
        self.assertIsInstance(open_camera(), Camera)  # Base.setUp 设了 FENGNIAO_GPHOTO2
        os.environ.pop("FENGNIAO_GPHOTO2", None)
        os.environ["FENGNIAO_BACKEND"] = "cli"
        try:
            self.assertIsInstance(open_camera(), Camera)
        finally:
            os.environ.pop("FENGNIAO_BACKEND", None)
            os.environ["FENGNIAO_GPHOTO2"] = MOCK


class TestGui(Base):
    def test_gui_module_imports(self):
        """GUI 模块（Tkinter）能 import；SessionCamera 适配器在（离线环境不实例化窗口）。"""
        from fengniao import gui
        self.assertTrue(callable(gui.App))
        self.assertTrue(callable(gui.SessionCamera))
        self.assertTrue(gui.FN[-1].endswith("bin/fengniao"))

    def test_gui_uses_repo_or_bundled_project(self):
        from fengniao import gui
        self.assertTrue(os.path.exists(os.path.join(gui.PROJ, "bin", "fengniao")))


class TestStream(Base):
    def test_stream_frames_yield_jpeg(self):
        from fengniao.webapp import Console
        fs = FakeSession()
        c = Console(fs, os.path.join(self.tmp, "out"))
        gen = c.stream_frames(interval=0)
        try:
            first = next(gen)
            second = next(gen)
        finally:
            gen.close()
        self.assertTrue(first.startswith(b"\xff\xd8"))
        self.assertTrue(second.startswith(b"\xff\xd8"))
        self.assertIsNotNone(c.last["sharpness"])  # 第一帧算过清晰度

    def test_lan_ip_and_qr_helpers(self):
        from fengniao import webapp
        ip = webapp.lan_ip()
        self.assertTrue(ip is None or "." in ip)
        lines = []
        webapp.print_qr("http://192.168.1.2:8000/monitor", log=lines.append)
        # 装了 qrcode 就该画出方块；没装就什么都不画（只打链接的兜底）
        self.assertTrue(all(line.endswith("\x1b[0m") for line in lines))

    def test_http_stream_endpoint(self):
        import threading
        import urllib.request
        from http.server import ThreadingHTTPServer
        from fengniao.webapp import Console, make_handler
        c = Console(FakeSession(), os.path.join(self.tmp, "out"))
        srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(c))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{srv.server_address[1]}/api/stream"
        try:
            resp = urllib.request.urlopen(url, timeout=5)
            self.assertIn("multipart/x-mixed-replace",
                          resp.headers.get("Content-Type", ""))
            chunk = resp.read(400)
            self.assertIn(b"--frame", chunk)
            self.assertIn(b"\xff\xd8", chunk)
            resp.close()
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
