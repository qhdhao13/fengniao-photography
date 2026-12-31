"""panel5d2（5D2 机背仿真渲染层）的离线测试：不需要 Tk、不需要相机。"""
import os
import sys
import unittest

from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fengniao import panel5d2 as p5  # noqa: E402

STATUS = {
    "cameramodel": "Canon EOS 5D Mark II", "batterylevel": "66%", "shutterspeed": "1/125",
    "aperture": "8.0", "iso": "400", "imageformat": "L", "autoexposuremode": "Manual",
    "exposurecompensation": "0.0", "availableshots": "123", "lensname": "EF24-105mm f/4L IS USM",
}


def snap(**kw):
    s = {"mode": "live", "status": dict(STATUS), "info_level": 0, "grid": False, "lcd_filter": True,
         "zoom": 0, "pages": [], "menu": {"page": 0, "sel": 0, "edit": False, "pending": None, "scroll": 0},
         "play": {"name": "", "info": 0, "index": 0, "count": 0, "exif": {}}}
    s.update(kw)
    return s


def frame(w=1024, h=680):
    im = Image.new("RGB", (w, h), (70, 110, 90))
    d = ImageDraw.Draw(im)
    d.rectangle([300, 200, 700, 480], fill=(180, 150, 90))
    return im


def pages():
    return [
        {"title": "拍摄", "rows": [
            {"label": "光圈", "value": "8.0", "help": "实时取景里转盘也能改"},
            {"label": "快门速度", "value": "1/125", "help": "主转盘也能改"},
            {"label": "ISO 感光度", "value": "400", "help": ""}]},
        {"title": "回放", "rows": [{"label": "浏览照片", "value": "12 张", "help": ""}]},
        {"title": "风鸟", "rows": [{"label": f"动作 {i}", "value": "", "help": ""} for i in range(10)]},
        {"title": "设置", "rows": [{"label": "网格线", "value": "开", "help": ""}]},
    ]


class TestLayout(unittest.TestCase):
    def test_lcd_is_4_by_3_inside_design(self):
        x, y, w, h = p5.LCD
        self.assertAlmostEqual(w / h, 4 / 3, places=3)
        self.assertGreaterEqual(x, 0)
        self.assertGreaterEqual(y, 0)
        self.assertLessEqual(x + w, p5.DESIGN_W)
        self.assertLessEqual(y + h, p5.DESIGN_H)
        bx, by, bw, bh = p5.BEZEL
        self.assertTrue(bx <= x and by <= y and bx + bw >= x + w and by + bh >= y + h)

    def test_buttons_inside_design_and_not_on_lcd(self):
        x, y, w, h = p5.LCD
        for name, (cx, cy, r) in p5.ROUND.items():
            self.assertTrue(0 < cx - r and cx + r < p5.DESIGN_W, name)
            self.assertTrue(0 < cy - r and cy + r < p5.DESIGN_H, name)
            on_lcd = (x < cx < x + w) and (y < cy < y + h)
            self.assertFalse(on_lcd, f"{name} 压在液晶屏上了")

    def test_hit_test_every_control(self):
        for name, (cx, cy, r) in p5.ROUND.items():
            self.assertEqual(p5.hit_test(cx, cy), name)
        cx, cy, ro, ri = p5.QCD
        self.assertEqual(p5.hit_test(cx - (ri + ro) / 2, cy), "ring-")
        self.assertEqual(p5.hit_test(cx + (ri + ro) / 2, cy), "ring+")
        mx, my, mw, mh = p5.MAIN_DIAL
        self.assertEqual(p5.hit_test(mx + mw * 0.25, my + mh / 2), "dial-")
        self.assertEqual(p5.hit_test(mx + mw * 0.75, my + mh / 2), "dial+")

    def test_hit_test_misses(self):
        x, y, w, h = p5.LCD
        self.assertIsNone(p5.hit_test(x + w / 2, y + h / 2))     # 液晶中间不是按键
        cx, cy, ro, ri = p5.QCD
        self.assertIsNone(p5.hit_test(cx, cy - (ri - 10)))       # 转盘内孔（SET 之外）也不算转盘
        self.assertIsNone(p5.hit_test(-50, -50))


class TestChrome(unittest.TestCase):
    def test_render_chrome_size_and_cached(self):
        im = p5.render_chrome()
        self.assertEqual(im.size, (p5.DESIGN_W, p5.DESIGN_H))
        self.assertIs(im, p5.render_chrome())   # lru_cache

    def test_chrome_has_lcd_black_area_and_buttons(self):
        im = p5.render_chrome()
        lx, ly, lw, lh = p5.LCD
        self.assertEqual(im.getpixel((lx + lw // 2, ly + lh // 2)), (0, 0, 0))
        # 按键圆心比机身底色亮（按钮面）
        body = im.getpixel((600, 700))
        for name in ("menu", "play", "set"):
            cx, cy, r = p5.ROUND[name]
            px = im.getpixel((cx, cy))
            self.assertGreater(sum(px), sum(body), name)


class TestGrade(unittest.TestCase):
    def test_lcd_grade_keeps_size_and_is_subtle(self):
        im = Image.new("RGB", (320, 240), (128, 128, 128))
        out = p5.lcd_grade(im)
        self.assertEqual(out.size, im.size)
        self.assertEqual(out.mode, "RGB")
        center = out.getpixel((160, 120))
        corner = out.getpixel((2, 2))
        # 轻微暗角：角落比中心暗，但不能黑到离谱
        self.assertLess(sum(corner), sum(center))
        self.assertGreater(sum(corner), sum(center) * 0.75)
        # 中心接近原色（不要整体偏色太狠）
        for a, b in zip(center, (128, 128, 128)):
            self.assertLess(abs(a - b), 16)


class TestLive(unittest.TestCase):
    def test_render_live_size_and_letterbox(self):
        out = p5.render_live(672, 504, snap(), frame())
        self.assertEqual(out.size, (672, 504))
        # 3:2 帧进 4:3：上下应有黑边
        top = out.getpixel((336, 4))
        self.assertLess(sum(top), 60)
        mid = out.getpixel((336, 252))
        self.assertGreater(sum(mid), 60)

    def test_render_live_info_levels_and_grid(self):
        imgs = {}
        for lvl in (0, 1, 2):
            im = p5.render_live(672, 504, snap(info_level=lvl), frame())
            self.assertEqual(im.size, (672, 504))
            imgs[lvl] = im
        # 全显/精简 有叠层（底部参数条），关 = 只有画面
        band_y = 504 - 30
        dark_full = sum(imgs[0].getpixel((500, band_y)))
        dark_off = sum(imgs[2].getpixel((500, band_y)))
        self.assertLess(dark_full, dark_off)
        g = p5.render_live(672, 504, snap(grid=True), frame())
        self.assertTrue(g.tobytes() != imgs[2].tobytes())

    def test_lcd_filter_changes_pixels(self):
        on = p5.render_live(672, 504, snap(lcd_filter=True, info_level=2), frame())
        off = p5.render_live(672, 504, snap(lcd_filter=False, info_level=2), frame())
        self.assertTrue(on.tobytes() != off.tobytes())

    def test_render_live_no_camera(self):
        im = p5.render_live(672, 504, snap(), None)
        self.assertEqual(im.size, (672, 504))
        # 中间要有字（不是全黑）
        self.assertGreater(sum(im.getpixel((336, 252))), 100)

    def test_zoom_badge_and_af_frame(self):
        base = p5.render_live(672, 504, snap(zoom=0, info_level=0), frame())
        zoomed = p5.render_live(672, 504, snap(zoom=5, info_level=0), frame())
        self.assertTrue(base.tobytes() != zoomed.tobytes())


class TestMenu(unittest.TestCase):
    def _render(self, **menu):
        m = {"page": 0, "sel": 0, "edit": False, "pending": None, "scroll": 0}
        m.update(menu)
        return p5.render_menu(672, 504, snap(mode="menu", pages=pages(), menu=m))

    def test_menu_renders_with_selection_and_edit(self):
        a = self._render()
        b = self._render(sel=1)
        c = self._render(sel=1, edit=True, pending="1/250")
        self.assertEqual(a.size, (672, 504))
        self.assertTrue(a.tobytes() != b.tobytes())
        self.assertTrue(b.tobytes() != c.tobytes())

    def test_menu_scroll_and_pages(self):
        im = self._render(page=2, sel=9, scroll=4)
        self.assertEqual(im.size, (672, 504))
        im2 = self._render(page=3, sel=0)
        self.assertEqual(im2.size, (672, 504))

    def test_menu_empty_pages_placeholder(self):
        im = p5.render_menu(672, 504, snap(mode="menu", pages=[]))
        self.assertEqual(im.size, (672, 504))

    def test_menu_hit_matches_layout(self):
        n = 4
        mm = p5.menu_metrics(672, 504, n)
        # 页签：第 2 个页签的中间点
        x = 12 * mm["s"] + 1 * (mm["tab_w"] + mm["gap"]) + mm["tab_w"] / 2
        y = mm["tab_y0"] + mm["tab_h"] / 2
        self.assertEqual(p5.menu_hit(x, y, n), ("tab", 1))
        # 行：第 0 / 2 / 5 行
        for k in (0, 2, 5):
            self.assertEqual(p5.menu_hit(300, mm["top"] + (k + 0.5) * mm["rowh"], n), ("row", k))
        # 底部说明区不是行
        self.assertIsNone(p5.menu_hit(300, 504 - 30, n))
        # 页签右边的页码区不是页签
        self.assertIsNone(p5.menu_hit(668, y, n))

    def test_menu_hit_scales_with_size(self):
        mm = p5.menu_metrics(1344, 1008, 4)
        self.assertAlmostEqual(mm["rowh"], p5.menu_metrics(672, 504, 4)["rowh"] * 2, places=3)
        # 放大 2 倍后，原来在 (300, 100) 的命中也放大 2 倍
        self.assertEqual(p5.menu_hit(600, 200, 4, 1344, 1008), p5.menu_hit(300, 100, 4, 672, 504))

    def test_menu_small_size_does_not_crash(self):
        m = {"page": 0, "sel": 0, "edit": False, "pending": None, "scroll": 0}
        im = p5.render_menu(320, 240, snap(mode="menu", pages=pages(), menu=m))
        self.assertEqual(im.size, (320, 240))


class TestPlay(unittest.TestCase):
    def _snap(self, zoom=0, info=0):
        return snap(mode="play", zoom=zoom, pages=pages(), play={
            "name": "shot_20261231_101010.jpg", "info": info, "index": 0, "count": 12,
            "exif": {"model": "EOS 5D Mark II", "shutter": "1/125", "aperture": "F8", "iso": "ISO 400"}})

    def test_play_with_and_without_image(self):
        a = p5.render_play(672, 504, self._snap(), frame())
        b = p5.render_play(672, 504, self._snap(), None)
        self.assertEqual(a.size, (672, 504))
        self.assertTrue(a.tobytes() != b.tobytes())

    def test_play_zoom_crops_and_info_off(self):
        a = p5.render_play(672, 504, self._snap(zoom=0, info=1), frame())
        b = p5.render_play(672, 504, self._snap(zoom=5, info=1), frame())
        c = p5.render_play(672, 504, self._snap(zoom=0, info=0), frame())
        self.assertTrue(a.tobytes() != b.tobytes())
        self.assertTrue(a.tobytes() != c.tobytes())


class TestDispatchAndFormat(unittest.TestCase):
    def test_render_screen_dispatches(self):
        live = p5.render_screen(672, 504, snap(), frame())
        menu = p5.render_screen(672, 504, snap(mode="menu", pages=pages()))
        play = p5.render_screen(672, 504, snap(mode="play", pages=pages()), None, frame())
        for im in (live, menu, play):
            self.assertEqual(im.size, (672, 504))

    def test_fmt_shutter(self):
        self.assertEqual(p5.fmt_shutter("1/125"), "1/125")
        self.assertEqual(p5.fmt_shutter(0.008), "1/125")
        self.assertEqual(p5.fmt_shutter("2"), "2s")
        self.assertEqual(p5.fmt_shutter("BULB"), "BULB")
        self.assertEqual(p5.fmt_shutter(""), "–")

    def test_fmt_aperture_and_battery(self):
        self.assertEqual(p5._fmt_ap("8.0"), "F8.0")
        self.assertEqual(p5._fmt_ap("f/2.8"), "F2.8")
        self.assertEqual(p5._battery_pct("66%"), 66)
        self.assertEqual(p5._battery_pct("Full"), 100)
        self.assertEqual(p5._battery_pct(""), 0)

    def test_mode_short(self):
        self.assertEqual(p5._mode_short("Manual"), "M")
        self.assertEqual(p5._mode_short("Av"), "Av")

    def test_to_float(self):
        self.assertEqual(p5._to_float("+0.3"), 0.3)
        self.assertEqual(p5._to_float("-1 1/3"), -1.0)
        self.assertIsNone(p5._to_float(""))


if __name__ == "__main__":
    unittest.main()
