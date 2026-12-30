# -*- coding: utf-8 -*-
"""Theme tests for sys-widget (stdlib unittest, no extra dependencies)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import widget  # noqa: E402

FIXED_NOW = datetime(2026, 12, 31, 14, 5, 9)

SYS_KEYS = (
    "id",
    "title",
    "preview_bg",
    "area_alpha",
    "bright",
    "value",
    "muted",
    "faint",
    "accent",
    "warn",
    "crit",
    "panel_top",
    "panel_bottom",
    "shadow",
    "hairline",
    "track",
    "halo",
)

EXPECTED_TITLES = {
    "dark": "Тёмная",
    "mono-dark": "Ч/Б чёрная",
    "mono-light": "Ч/Б белая",
    "light": "Светлая",
    "neon": "Неон",
    "sepia": "Сепия",
}


def frame_for(theme_id: str):
    renderer = widget.Renderer(1.0, theme_id)
    return renderer.preview(widget.demo_snapshot(), FIXED_NOW)


class ThemeRegistryTests(unittest.TestCase):
    def test_registry_order_and_titles(self):
        self.assertEqual(widget.DEFAULT_THEME, "dark")
        self.assertEqual(
            widget.THEME_ORDER,
            ["dark", "mono-dark", "mono-light", "light", "neon", "sepia"],
        )
        self.assertEqual(list(widget.THEMES), widget.THEME_ORDER)
        for tid in widget.THEME_ORDER:
            theme = widget.THEMES[tid]
            self.assertEqual(theme["id"], tid)
            self.assertEqual(theme["title"], EXPECTED_TITLES[tid])
            for key in SYS_KEYS:
                self.assertIn(key, theme, f"{tid}: нет ключа {key}")
            for key in SYS_KEYS:
                if key in ("id", "title", "preview_bg", "area_alpha"):
                    continue
                self.assertEqual(len(theme[key]), 4, f"{tid}[{key}]")
                self.assertTrue(0 <= theme[key][3] <= 255)

    def test_default_theme_matches_legacy_colors(self):
        dark = widget.THEMES["dark"]
        self.assertEqual(dark["accent"], (250, 178, 131, 255))
        self.assertEqual(dark["warn"], (245, 167, 66, 255))
        self.assertEqual(dark["crit"], (224, 108, 117, 255))
        self.assertEqual(dark["panel_top"], (21, 21, 25, 238))
        self.assertEqual(dark["panel_bottom"], (10, 10, 13, 234))
        self.assertEqual(dark["shadow"], (0, 0, 0, 126))
        self.assertEqual(dark["hairline"], (255, 255, 255, 19))
        self.assertEqual(dark["track"], (255, 255, 255, 23))
        self.assertEqual(dark["halo"], (250, 178, 131, 46))

    def test_mono_theme_colors_are_grayscale(self):
        for tid in ("mono-dark", "mono-light"):
            theme = widget.THEMES[tid]
            for key, value in theme.items():
                if isinstance(value, tuple):
                    r, g, b, _a = value
                    self.assertTrue(r == g == b, f"{tid}[{key}] = {value} не серый")


class ThemeRenderTests(unittest.TestCase):
    def test_unknown_theme_falls_back_to_default(self):
        renderer = widget.Renderer(1.0, "nope")
        self.assertEqual(renderer.theme_id, "dark")
        self.assertEqual(renderer.set_theme("light"), "light")
        self.assertEqual(renderer.theme_id, "light")
        self.assertEqual(renderer.set_theme("nope"), "dark")
        self.assertEqual(renderer.theme_id, "dark")

    def test_renderer_set_theme_changes_frame(self):
        renderer = widget.Renderer(1.0)
        dark_before = renderer.preview(widget.demo_snapshot(), FIXED_NOW).tobytes()
        renderer.set_theme("light")
        light = renderer.preview(widget.demo_snapshot(), FIXED_NOW).tobytes()
        self.assertNotEqual(dark_before, light)
        renderer.set_theme("dark")
        self.assertEqual(renderer.preview(widget.demo_snapshot(), FIXED_NOW).tobytes(), dark_before)

    def test_themes_render_distinct_frames(self):
        frames = {tid: frame_for(tid).tobytes() for tid in widget.THEME_ORDER}
        self.assertEqual(len(set(frames.values())), len(widget.THEME_ORDER))

    def test_mono_preview_pixels_are_grayscale(self):
        for tid in ("mono-dark", "mono-light"):
            with self.subTest(theme=tid):
                frame = frame_for(tid)
                bg = widget.make_preview_background(620, 480, widget.THEMES[tid]["preview_bg"])
                composed = bg.copy()
                composed.alpha_composite(frame, (110, 50))
                colors = composed.convert("RGB").getcolors(maxcolors=1 << 24)
                bad = [(count, rgb) for count, rgb in colors if not (rgb[0] == rgb[1] == rgb[2])]
                self.assertEqual(bad, [], f"{tid}: найдены цветные пиксели")

    def test_make_preview_background_default_matches_dark(self):
        self.assertEqual(
            widget.make_preview_background(64, 48).tobytes(),
            widget.make_preview_background(64, 48, "dark").tobytes(),
        )
        self.assertNotEqual(
            widget.make_preview_background(64, 48, "dark").tobytes(),
            widget.make_preview_background(64, 48, "mono-light").tobytes(),
        )

    def test_light_themes_have_visible_dividers(self):
        def lum(pixel):
            return sum(pixel[:3])

        x = widget.IR - 5
        for tid in ("mono-light", "light", "sepia"):
            with self.subTest(theme=tid):
                frame = frame_for(tid)
                line = lum(frame.getpixel((x, widget.Y_DIV1)))
                above = lum(frame.getpixel((x, widget.Y_DIV1 - 8)))
                self.assertLess(line, above - 3, f"{tid}: разделитель не виден")
        frame = frame_for("dark")
        self.assertGreater(
            lum(frame.getpixel((x, widget.Y_DIV1))), lum(frame.getpixel((x, widget.Y_DIV1 - 8))) + 3
        )


class PreviewCliTests(unittest.TestCase):
    def test_run_preview_writes_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "preview.png"
            self.assertEqual(widget.run_preview(str(path), "mono-light"), 0)
            self.assertTrue(path.exists())
            with widget.Image.open(path) as img:
                self.assertEqual(img.size, (620, 480))


class ThemeMenuStateTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self._old_dir, self._old_file = widget.STATE_DIR, widget.STATE_FILE
        widget.STATE_DIR = self.tmp
        widget.STATE_FILE = self.tmp / "state.json"

    def tearDown(self):
        widget.STATE_DIR, widget.STATE_FILE = self._old_dir, self._old_file
        self._tmp.cleanup()

    def test_theme_for_cmd_maps_ids(self):
        for i, tid in enumerate(widget.THEME_ORDER):
            self.assertEqual(widget.theme_for_cmd(widget.IDM_THEME_BASE + i), tid)
        self.assertIsNone(widget.theme_for_cmd(widget.IDM_PIN))
        self.assertIsNone(widget.theme_for_cmd(widget.IDM_THEME_BASE + len(widget.THEME_ORDER)))

    def test_app_state_includes_theme(self):
        app = widget.WidgetApp(widget.Renderer(1.0, "neon"), object(), {"theme": "neon"})
        self.assertEqual(app.theme_id, "neon")
        app._save_state()
        data = json.loads(widget.STATE_FILE.read_text(encoding="utf-8"))
        self.assertEqual(data["theme"], "neon")
        self.assertEqual(set(data), {"x", "y", "pinned", "theme"})

    def test_widget_app_set_theme_persists(self):
        app = widget.WidgetApp(widget.Renderer(1.0), object(), {})
        app.set_theme("sepia")
        self.assertEqual(app.renderer.theme_id, "sepia")
        self.assertEqual(app.theme_id, "sepia")
        data = json.loads(widget.STATE_FILE.read_text(encoding="utf-8"))
        self.assertEqual(data["theme"], "sepia")
        app.set_theme("nope")
        self.assertEqual(app.theme_id, "sepia")
        self.assertEqual(app.renderer.theme_id, "sepia")

    def test_reset_saved_position_keeps_theme(self):
        widget.save_state({"x": 1, "y": 2, "pinned": False, "theme": "mono-light"})
        widget.reset_saved_position()
        data = json.loads(widget.STATE_FILE.read_text(encoding="utf-8"))
        self.assertEqual(data, {"theme": "mono-light"})
        state = widget.load_state()
        app = widget.WidgetApp(widget.Renderer(1.0, state.get("theme")), object(), state)
        self.assertTrue(app.pinned)
        self.assertEqual(app.theme_id, "mono-light")
        self.assertNotEqual((app.x, app.y), (1, 2))


class _FakeUser32:
    def __init__(self, cmd):
        self.cmd = cmd
        self.calls = []

    def CreatePopupMenu(self):
        self.calls.append(("create",))
        return 1000 + len(self.calls)

    def AppendMenuW(self, hmenu, flags, item, text):
        self.calls.append(("append", hmenu, flags, item, text))
        return 1

    def TrackPopupMenu(self, hmenu, flags, x, y, reserved, hwnd, rect):
        self.calls.append(("track", hmenu))
        return self.cmd

    def DestroyMenu(self, hmenu):
        self.calls.append(("destroy", hmenu))
        return 1

    def GetCursorPos(self, ptr):
        return 1

    def SetForegroundWindow(self, hwnd):
        return 1

    def PostMessageW(self, hwnd, msg, wparam, lparam):
        return 1


class ThemeMenuWiringTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self._old_dir, self._old_file = widget.STATE_DIR, widget.STATE_FILE
        widget.STATE_DIR = self.tmp
        widget.STATE_FILE = self.tmp / "state.json"

    def tearDown(self):
        widget.STATE_DIR, widget.STATE_FILE = self._old_dir, self._old_file
        self._tmp.cleanup()

    def _run_menu(self, cmd):
        app = widget.WidgetApp(widget.Renderer(1.0), object(), {})
        fake = _FakeUser32(cmd)
        real = widget.user32
        widget.user32 = fake
        try:
            app._show_menu()
        finally:
            widget.user32 = real
        return app, fake

    def test_menu_has_theme_submenu_and_applies_choice(self):
        idx = widget.THEME_ORDER.index("mono-light")
        app, fake = self._run_menu(widget.IDM_THEME_BASE + idx)
        self.assertEqual(app.theme_id, "mono-light")
        self.assertEqual(app.renderer.theme_id, "mono-light")
        data = json.loads(widget.STATE_FILE.read_text(encoding="utf-8"))
        self.assertEqual(data["theme"], "mono-light")
        appends = [c for c in fake.calls if c[0] == "append"]
        theme_items = [
            c
            for c in appends
            if widget.IDM_THEME_BASE <= c[3] < widget.IDM_THEME_BASE + len(widget.THEME_ORDER)
        ]
        self.assertEqual(
            [c[3] for c in theme_items], [widget.IDM_THEME_BASE + i for i in range(len(widget.THEME_ORDER))]
        )
        self.assertEqual(
            [c[4] for c in theme_items], [widget.THEMES[t]["title"] for t in widget.THEME_ORDER]
        )
        self.assertTrue(theme_items[0][2] & widget.MF_CHECKED)
        self.assertFalse(any(c[2] & widget.MF_CHECKED for c in theme_items[1:]))
        popups = [c for c in appends if c[2] & widget.MF_POPUP]
        self.assertEqual(len(popups), 1)
        self.assertEqual(popups[0][4], "Тема")
        self.assertTrue(any(c[0] == "destroy" for c in fake.calls))

    def test_menu_cancel_keeps_theme(self):
        app, _fake = self._run_menu(0)
        self.assertEqual(app.theme_id, "dark")
        self.assertEqual(app.renderer.theme_id, "dark")
        self.assertFalse(widget.STATE_FILE.exists())


class MalformedThemeTests(unittest.TestCase):
    BAD_VALUES = (["light"], {"id": "light"}, [], {}, 123, True, None, "")

    def test_resolve_theme_rejects_non_strings(self):
        for bad in self.BAD_VALUES:
            with self.subTest(bad=bad):
                self.assertEqual(widget.resolve_theme(bad), "dark")
                self.assertEqual(widget.resolve_theme(bad, "light"), "light")
        self.assertEqual(widget.resolve_theme("sepia"), "sepia")
        self.assertEqual(widget.resolve_theme("nope"), "dark")

    def test_renderer_accepts_only_string_theme_ids(self):
        for bad in self.BAD_VALUES:
            with self.subTest(bad=bad):
                self.assertEqual(widget.Renderer(1.0, bad).theme_id, "dark")
        r = widget.Renderer(1.0, "neon")
        self.assertEqual(r.set_theme(["light"]), "dark")
        self.assertEqual(r.theme_id, "dark")

    def test_run_preview_with_non_string_theme_falls_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "preview.png"
            self.assertEqual(widget.run_preview(str(path), ["light"]), 0)
            self.assertTrue(path.exists())

    def test_app_set_theme_ignores_non_string(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_dir, old_file = widget.STATE_DIR, widget.STATE_FILE
            widget.STATE_DIR, widget.STATE_FILE = Path(tmp), Path(tmp) / "state.json"
            try:
                app = widget.WidgetApp(widget.Renderer(1.0, "light"), object(), {})
                for bad in (["light"], {"id": "light"}, 42):
                    app.set_theme(bad)
                self.assertEqual(app.theme_id, "light")
                self.assertEqual(app.renderer.theme_id, "light")
                self.assertFalse(widget.STATE_FILE.exists())
            finally:
                widget.STATE_DIR, widget.STATE_FILE = old_dir, old_file


if __name__ == "__main__":
    unittest.main(verbosity=2)
