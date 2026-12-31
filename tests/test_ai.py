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


class TestAgentsConfig(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmpdir = tempfile.mkdtemp(prefix="ai_cfg_")
        self.old_path = ai.CONFIG_PATH
        ai.CONFIG_PATH = os.path.join(self.tmpdir, "ai.json")

    def tearDown(self):
        ai.CONFIG_PATH = self.old_path

    def test_defaults_when_no_file(self):
        cfg = ai.load_agents_config()
        self.assertTrue(cfg["agents"])
        self.assertEqual(cfg["active_agent"], cfg["agents"][0]["id"])
        self.assertIn("auto", [a["id"] for a in cfg["agents"]])

    def test_legacy_flat_config_migrates(self):
        import json
        with open(ai.CONFIG_PATH, "w", encoding="utf-8") as fh:
            json.dump({"provider": "deepseek", "api_key": "sk-test", "model": "deepseek-chat"}, fh)
        cfg = ai.load_agents_config()
        self.assertEqual(len(cfg["agents"]), 1)
        a = cfg["agents"][0]
        self.assertEqual(a["provider"], "deepseek")
        self.assertEqual(a["api_key"], "sk-test")
        self.assertEqual(cfg["active_agent"], a["id"])

    def test_upsert_active_delete_roundtrip(self):
        cfg = ai.load_agents_config()
        a = {"id": "agent1", "name": "测光师", "provider": "ollama", "model": "qwen3:14b",
             "base_url": "", "api_key": "", "persona": "只谈曝光"}
        cfg = ai.upsert_agent(a, cfg)
        self.assertEqual(len(cfg["agents"]), 3)
        cfg = ai.set_active_agent("agent1", cfg)
        self.assertEqual(ai.get_active_agent(cfg)["name"], "测光师")
        # 重读文件也还在
        cfg2 = ai.load_agents_config()
        self.assertEqual(cfg2["active_agent"], "agent1")
        self.assertEqual(ai.get_active_agent(cfg2)["model"], "qwen3:14b")
        self.assertEqual(ai.get_active_agent(cfg2)["persona"], "只谈曝光")
        # 改同 id 不新增
        a["model"] = "qwen3:14b-instruct"
        cfg = ai.upsert_agent(a, cfg)
        self.assertEqual(len(cfg["agents"]), 3)
        self.assertEqual(ai.get_active_agent(cfg)["model"], "qwen3:14b-instruct")
        # 删掉当前 agent → 自动换到剩下的第一个
        cfg = ai.delete_agent("agent1", cfg)
        self.assertNotIn("agent1", [x["id"] for x in cfg["agents"]])
        self.assertNotEqual(cfg["active_agent"], "agent1")

    def test_delete_last_keeps_one(self):
        cfg = {"active_agent": "only", "agents": [ai._norm_agent({"id": "only", "name": "唯一"})]}
        cfg2 = ai.delete_agent("only", cfg)
        self.assertEqual(len(cfg2["agents"]), 1)

    def test_new_agent_ids_unique(self):
        a = ai.new_agent(["agent1", "agent2"])
        self.assertEqual(a["id"], "agent3")

    def test_resolve_agent_providers(self):
        r = ai.resolve_agent({"id": "r", "name": "规则", "provider": "none"})
        self.assertEqual(r["provider"], "none")
        r = ai.resolve_agent({"id": "o", "name": "本地", "provider": "ollama", "model": "qwen3:14b"})
        self.assertEqual(r["provider"], "ollama")
        self.assertEqual(r["model"], "qwen3:14b")
        self.assertTrue(r["url"].endswith("/api/chat"))
        r = ai.resolve_agent({"id": "d", "name": "DS", "provider": "deepseek", "api_key": "sk-x"})
        self.assertEqual(r["provider"], "deepseek")
        self.assertEqual(r["base_url"], "https://api.deepseek.com")
        self.assertEqual(r["model"], "deepseek-chat")
        r = ai.resolve_agent({"id": "x", "name": "X", "provider": "openai", "model": "gpt-x",
                              "base_url": "http://localhost:1234/v1", "api_key": "k"})
        self.assertEqual(r["provider"], "openai")
        self.assertEqual(r["base_url"], "http://localhost:1234/v1")
        self.assertEqual(ai.llm_brain_name(r), "X · OpenAI gpt-x")
        self.assertEqual(ai._chat_base("http://localhost:1234/v1"), "http://localhost:1234/v1/chat/completions")

    def test_auto_uses_agent_api_key_when_env_missing(self):
        old = os.environ.pop("DEEPSEEK_API_KEY", None)
        try:
            cfg = ai.resolve_agent({"id": "a", "name": "自动", "provider": "auto", "api_key": "sk-test-auto"})
            self.assertEqual(cfg["provider"], "deepseek")
            self.assertEqual(cfg["api_key"], "sk-test-auto")
        finally:
            if old:
                os.environ["DEEPSEEK_API_KEY"] = old

    def test_persona_goes_into_system_prompt(self):
        captured = {}
        orig = ai.llm_chat
        try:
            def fake(cfg, system, user, timeout=20):
                captured["system"] = system
                return '{"intent":"chat","amount":"normal","reply":"收到"}'
            ai.llm_chat = fake
            cfg = ai.resolve_agent({"id": "p", "name": "测光师", "provider": "ollama",
                                    "model": "qwen2.5:7b", "persona": "只谈曝光"})
            ai.interpret("今天拍得怎么样啊", {"status": {"iso": "400"}}, cfg=cfg)
            self.assertIn("只谈曝光", captured.get("system", ""))
        finally:
            ai.llm_chat = orig


class TestOllamaModels(unittest.TestCase):
    def test_ollama_models_never_raises(self):
        models = ai.ollama_models()
        self.assertIsInstance(models, list)


if __name__ == "__main__":
    unittest.main()
