"""风鸟 AI（fengniao.ai）离线测试：成片体检 / 意图分类 / 参数步进，不需要相机和 Tk。"""
import os
import sys
import unittest

from PIL import Image, ImageDraw, ImageFilter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fengniao import ai  # noqa: E402

EV = ["-2", "-1.6", "-1.3", "-1", "-0.6", "-0.3", "0", "0.3", "0.7", "1", "1.3", "2"]
SH = ["1/30", "1/60", "1/125", "1/250", "1/500", "1/1000"]
ISO = ["Auto", "100", "200", "400", "800", "1600"]


class TestAnalyzePhoto(unittest.TestCase):
    def _save(self, name, im):
        p = os.path.join("/tmp", name)
        im.save(p, "JPEG", quality=92)
        return p

    def test_dark_vs_bright_median(self):
        dark = self._save("ai_dark.jpg", Image.new("RGB", (400, 300), (20, 20, 20)))
        bright = self._save("ai_bright.jpg", Image.new("RGB", (400, 300), (230, 230, 230)))
        md = ai.analyze_photo(dark)["median"]
        mb = ai.analyze_photo(bright)["median"]
        self.assertLess(md, 0.2)
        self.assertGreater(mb, 0.8)

    def test_sharp_vs_blurred(self):
        im = Image.new("RGB", (600, 400), (40, 40, 40))
        d = ImageDraw.Draw(im)
        for i in range(0, 600, 20):
            d.line([(i, 0), (i, 400)], fill=(250, 250, 250), width=4)
        sharp = self._save("ai_sharp.jpg", im)
        blur = self._save("ai_blur.jpg", im.filter(ImageFilter.GaussianBlur(12)))
        s1 = ai.analyze_photo(sharp)["sharp"]
        s2 = ai.analyze_photo(blur)["sharp"]
        self.assertGreater(s1, s2 * 3)

    def test_clip_hi(self):
        white = self._save("ai_white.jpg", Image.new("RGB", (300, 300), (255, 255, 255)))
        self.assertGreater(ai.analyze_photo(white)["clip_hi"], 0.9)


class TestClassify(unittest.TestCase):
    def test_common_phrases(self):
        cases = [
            ("这张拍的有些暗了", "brighter"),
            ("有点暗", "brighter"),
            ("太暗了", "brighter"),
            ("太亮了", "darker"),
            ("有点过曝", "darker"),
            ("有点模糊", "blur"),
            ("糊了", "blur"),
            ("手抖了，重拍", "blur"),
            ("重拍一张", "retake"),
            ("再拍一张", "retake"),
            ("满意了", "satisfied"),
            ("可以了", "satisfied"),
            ("拍一张", "shoot"),
            ("你能干什么", "help"),
        ]
        for text, want in cases:
            got, _ = ai.classify(text)
            self.assertEqual(got, want, text)

    def test_amount(self):
        self.assertEqual(ai.classify("有点暗")[1], "slight")
        self.assertEqual(ai.classify("太暗了")[1], "strong")
        self.assertEqual(ai.classify("暗了")[1], "normal")

    def test_unknown_text_is_none(self):
        self.assertIsNone(ai.classify("今天天气怎么样")[0])
        self.assertIsNone(ai.classify("")[0])


class TestInterpret(unittest.TestCase):
    def test_rule_hit_skips_llm(self):
        r = ai.interpret("有点暗", {}, cfg={"provider": "none"})
        self.assertEqual(r["intent"], "brighter")
        self.assertEqual(r["amount"], "slight")
        self.assertEqual(r["source"], "rule")
        self.assertTrue(r["reply"])

    def test_no_llm_unknown_gives_help(self):
        r = ai.interpret("嗯……随便说点什么", {}, cfg={"provider": "none"})
        self.assertEqual(r["intent"], "help")
        self.assertIn("可以说", r["reply"])

    def test_llm_path_parses_json(self):
        orig = ai.llm_chat
        try:
            ai.llm_chat = lambda cfg, system, user, timeout=20: '{"intent":"brighter","amount":"strong","reply":"好，提亮一点"}'
            r = ai.interpret("画面有点闷", {"status": {"iso": "400"}}, cfg={"provider": "ollama", "model": "x"})
            self.assertEqual(r["intent"], "brighter")
            self.assertEqual(r["amount"], "strong")
            self.assertEqual(r["reply"], "好，提亮一点")
            self.assertEqual(r["source"], "ollama")
            # 大模型乱回（不是 JSON 里的合法意图）→ 不能瞎跑，回帮助
            ai.llm_chat = lambda cfg, system, user, timeout=20: "not json at all"
            r2 = ai.interpret("画面有点闷", {}, cfg={"provider": "ollama"})
            self.assertIn(r2["intent"], ("chat", "help"))
        finally:
            ai.llm_chat = orig

    def test_llm_failure_falls_back(self):
        orig = ai.llm_chat
        try:
            ai.llm_chat = lambda *a, **k: None
            r = ai.interpret("画面有点闷", {}, cfg={"provider": "deepseek", "api_key": "x"})
            self.assertIn(r["intent"], ("chat", "help"))
        finally:
            ai.llm_chat = orig


class TestPlanSteps(unittest.TestCase):
    def test_ev_step(self):
        self.assertEqual(ai.plan_ev_step("0", EV, +1, "slight"), "0.3")
        self.assertEqual(ai.plan_ev_step("0", EV, +1, "normal"), "0.7")
        self.assertEqual(ai.plan_ev_step("0", EV, -1, "normal"), "-0.6")
        self.assertEqual(ai.plan_ev_step("0.3", EV, -1, "slight"), "0")
        self.assertIsNone(ai.plan_ev_step("2", EV, +1))
        self.assertIsNone(ai.plan_ev_step("-2", EV, -1))
        self.assertIsNone(ai.plan_ev_step("auto", EV, +1))
        self.assertIsNone(ai.plan_ev_step("0", [], +1))

    def test_ev_step_fraction_labels(self):
        # 有的机型标签是 '+1 1/3' 这类分数
        choices = ["-1", "-2/3", "-1/3", "0", "+1/3", "+2/3", "+1"]
        self.assertEqual(ai.plan_ev_step("0", choices, +1, "slight"), "+1/3")

    def test_shutter_step(self):
        self.assertEqual(ai.plan_shutter_step("1/125", SH, -1), "1/250")   # 变快
        self.assertEqual(ai.plan_shutter_step("1/125", SH, +1), "1/60")    # 变慢
        self.assertIsNone(ai.plan_shutter_step("1/1000", SH, -1))
        self.assertIsNone(ai.plan_shutter_step("1/30", SH, +1))
        self.assertIsNone(ai.plan_shutter_step("auto", SH, -1))
        self.assertIsNone(ai.plan_shutter_step("1/125", ["auto"], -1))

    def test_iso_step(self):
        self.assertEqual(ai.plan_iso_step("200", ISO, +1), "400")
        self.assertEqual(ai.plan_iso_step("200", ISO, -1), "100")
        self.assertEqual(ai.plan_iso_step("400", ISO, +1, "strong"), "1600")
        self.assertIsNone(ai.plan_iso_step("Auto", ISO, +1))
        self.assertIsNone(ai.plan_iso_step("1600", ISO, +1))
        self.assertIsNone(ai.plan_iso_step("100", ISO, -1))


class TestLlmConfig(unittest.TestCase):
    def test_brain_name(self):
        self.assertIn("DeepSeek", ai.llm_brain_name({"provider": "deepseek", "model": "deepseek-chat"}))
        self.assertIn("本地", ai.llm_brain_name({"provider": "ollama", "model": "qwen2.5:7b"}))
        self.assertIn("规则", ai.llm_brain_name({"provider": "none"}))

    def test_load_config_never_raises(self):
        cfg = ai.load_llm_config()
        self.assertIn("provider", cfg)
        self.assertIn(cfg["provider"], ("deepseek", "ollama", "none"))


if __name__ == "__main__":
    unittest.main()
