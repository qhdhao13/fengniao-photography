"""gui.py 里的纯函数（不需要 Tk / 相机）。"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fengniao import gui  # noqa: E402


class TestShotSortKey(unittest.TestCase):
    def test_name_timestamp_wins_over_mtime(self):
        # 5D2 回传文件的 mtime 可能是 2000-01-01（机身没对时）；排序必须看文件名里的时间
        old_cam_mtime = time.mktime((2000, 1, 1, 0, 1, 39, 0, 0, 0))
        k_new = gui.shot_sort_key("shot_20261231_154936.jpg", old_cam_mtime)
        k_prev = gui.shot_sort_key("shot_20261230_164021.jpg", old_cam_mtime)
        self.assertGreater(k_new, k_prev)
        self.assertEqual(k_new, "20261231154936")

    def test_falls_back_to_mtime_when_no_name_stamp(self):
        mt = time.mktime((2026, 12, 31, 15, 0, 0, 0, 0, 0))
        self.assertEqual(gui.shot_sort_key("preview.jpg", mt), "20261231150000")
        self.assertEqual(gui.shot_sort_key("weird.jpg", 0), time.strftime("%Y%m%d%H%M%S", time.localtime(0)))

    def test_newest_photo_first(self):
        files = ["shot_20261230_164021.jpg", "shot_20261231_154445.jpg", "shot_20261231_154936.jpg"]
        ts = time.mktime((2000, 1, 1, 0, 0, 0, 0, 0, 0))
        first = sorted(files, key=lambda n: gui.shot_sort_key(n, ts), reverse=True)[0]
        self.assertEqual(first, "shot_20261231_154936.jpg")


class TestConsoleHasSyncClock(unittest.TestCase):
    def test_session_and_console_expose_sync_clock(self):
        from fengniao.eosrpc import Session
        from fengniao.webapp import Console
        self.assertTrue(callable(getattr(Session, "sync_clock", None)))
        self.assertTrue(callable(getattr(Console, "sync_clock", None)))


if __name__ == "__main__":
    unittest.main()
