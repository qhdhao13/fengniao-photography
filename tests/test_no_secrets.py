"""护栏：仓库里不许出现真 API key（长 sk- token）。"""
import os
import re
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEY_RE = re.compile(r"sk" + r"-[A-Za-z0-9_\-]{20,}")


class TestNoSecretsInRepo(unittest.TestCase):
    def test_no_long_sk_token(self):
        hits = []
        for root, dirs, files in os.walk(REPO):
            dirs[:] = [d for d in dirs if d not in (".git", "__pycache__")]
            for f in files:
                p = os.path.join(root, f)
                if f.endswith((".jpg", ".png", ".pyc", ".so", ".icns")):
                    continue
                try:
                    if os.path.getsize(p) > 2_000_000:
                        continue
                    t = open(p, "rb").read().decode("utf-8", "ignore")
                except Exception:
                    continue
                if KEY_RE.search(t):
                    hits.append(os.path.relpath(p, REPO))
        self.assertEqual(hits, [], "仓库里出现了疑似 API key 的长 sk- token：" + ", ".join(hits))

    def test_gitignore_covers_local_secret_files(self):
        gi = open(os.path.join(REPO, ".gitignore"), encoding="utf-8").read().splitlines()
        for need in ("ai.json", ".env"):
            self.assertIn(need, gi)


if __name__ == "__main__":
    unittest.main()
