import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kmlib import render, studio, styles, tracks
from kmlib.jobstore import JobStore, write_json


class StudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        render.qt_app()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = JobStore(self.root)
        self.state = {
            "id": "test",
            "song": {"title": "Test", "singers": []},
            "options": {"background": {"type": "color"}},
            "media": {"source": {"duration": 10}},
            "lyrics": {"lines": []},
            "render": {},
            "exports": [],
        }
        write_json(self.store.state_path, self.state)

    def test_font_layout_and_presets(self):
        from krok_helper.subtitle_render.domain.paint import MATERIAL_KIND_LABELS

        tpl = self.root / "test.tpl"
        with zipfile.ZipFile(tpl, "w") as archive:
            archive.writestr(
                "0",
                json.dumps(
                    {
                        "Guid": "example",
                        "SettingsName": "test",
                        "Synchronize": True,
                        "BrushInfos": [],
                        "FontInfos": [{"FontName": "Georgia", "CharSize": {"Size": 96, "Ratio": 96 / 1080}}],
                    }
                ),
            )
        with patch.object(studio, "km_home", return_value=self.root):
            studio.apply(self.store, {"tpl": str(tpl), "layout": "builtin-2", "save_layout": "测试布局"})
            self.assertIn("测试布局", studio.catalog()["layouts"])
            state = self.store.load()
            self.assertTrue(state["options"]["studio"]["font_scheme"])
            style = render.build_style(state, 1080)
            options = studio.catalog()
            self.assertIn("aurora", options["bands"])
            self.assertIn("guiding_star", options["scanlines"])
            for band in options["bands"]:
                self.assertEqual(studio.decorate(style, {"band": band}).line_band_image, "preset:" + band)
            for material in MATERIAL_KIND_LABELS:
                self.assertEqual(
                    studio.decorate(style, {"material": material}).karaoke_colors.after.text.material_kind,
                    material,
                )
            for kind in options["filters"]:
                self.assertEqual(studio.decorate(style, {"filter": kind}).post_filters[0].kind, kind)
            self.assertEqual(
                studio.decorate(style, {"countdown": True, "bpm": 120}).signals_duration_ms, 2000
            )
            self.assertTrue(studio.decorate(style, {"romaji": True}).lower_ruby_enabled)
            self.assertEqual(
                studio.decorate(style, {"decoration": "both", "feather": 12}).wipe_feather_px, 12
            )

    def test_kra_only_grouped_project(self):
        source = self.root / "input.kra"
        source.write_text(
            "@Artist=Artist\n@Title=Title\n[00:06:00]恋[00:07:00]\n"
            "[00:02:00]歌[00:03:00]\n@Ruby1=恋,こい,[00:06:00],[00:07:00]\n",
            encoding="utf-8",
        )
        opts = studio.apply(self.store, {"kra": str(source), "group": "split"})
        groups = studio.kra_tracks(opts)
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[0].meta.title, "Title")
        self.assertTrue(groups[0].rubies)
        render.cmd_export(self.store, ["sug", "yurika"])
        saved = json.loads(next((self.root / "export").glob("*.yurika")).read_text(encoding="utf-8-sig"))
        self.assertIn("source_line_group", json.dumps(saved))
        self.assertIn("extra_subtitle_sources", json.dumps(saved))
        self.assertTrue(next((self.root / "export").glob("*.sug")).stat().st_size)

    def test_master_tracks_visual_changes(self):
        video = self.root / "master.mp4"
        video.touch()
        stamp = tracks.visual_stamp(self.store, self.state)
        self.state["exports"] = [{"kind": "mp4", "state": "done", "path": str(video), "visual_stamp": stamp}]
        self.assertFalse(tracks.master_stale(self.store, self.state))
        self.state["exports"][0]["visual_stamp"] = tracks.visual_stamp(
            self.store, self.state, revision="d3945c6d5cdf6796e287b62f0c7c0e3a8bb6ed82")
        self.assertFalse(tracks.master_stale(self.store, self.state))
        self.state["options"]["cover"] = {"title": "Short", "time": 1.5}
        self.assertFalse(tracks.master_stale(self.store, self.state))
        self.state["options"]["studio"] = {"band": "stars"}
        self.assertTrue(tracks.master_stale(self.store, self.state))

    def test_singer_outline_swaps_and_survives_material(self):
        self.state["song"]["singers"] = [
            {"id": "a", "name": "A", "color": "#C56369"},
            {"id": "b", "name": "B", "color": "#7461AE"},
            {"id": "c", "name": "C", "color": "#277F84"},
            {"id": "duet", "name": "A＆C"},
            {"id": "trio", "name": "A＆B＆C"},
        ]
        self.state["options"].update(styles.NEW_PROJECT_STYLE, studio={"material": "chrome"})
        write_json(self.store.state_path, self.state)
        style = render.build_style(self.state, 1080)
        self.assertTrue(style.scanline_enabled)
        self.assertEqual(style.sing_fx, "twinkle")
        web = render.write_web_style(self.store, refresh=False)
        for name, n in (("A", 1), ("A＆C", 2), ("A＆B＆C", 3)):
            colors = style.custom_style_schemes[name].karaoke_colors
            self.assertEqual(colors.before.text.color, "#FFFFFF")
            self.assertEqual(colors.after.stroke.color, "#FFFFFF")
            self.assertEqual(colors.before.stroke, colors.after.text)
            self.assertEqual(colors.after.text.mode, "gradient_vertical")
            stops = colors.after.text.gradient_stops
            self.assertEqual(len(stops), 2 * n)
            self.assertEqual(stops, web["by_name"][name]["strokeStops"])
            self.assertEqual(stops, web["by_name"][name]["afterStops"])
            self.assertEqual(stops, sorted(stops))
        self.state["options"] = {"template": "classic", "effect": "classic"}
        legacy = render.build_style(self.state, 1080)
        self.assertFalse(legacy.scanline_enabled)
        self.assertEqual(legacy.custom_style_schemes["A＆C"].karaoke_colors.after.text.mode, "split_vertical")

    def test_v5_appearance_and_response(self):
        self.state["song"]["singers"] = [{"name": "主唱", "id": "a"}, {"name": "应答", "id": "b"}]
        self.state["options"] = {"template": "link_v5", "effect": "guiding_star",
                                 "singer_styles": {"b": {"size_pct": 76, "role_effects": {"sing": "pudding_sing"}}}}
        style = render.build_style(self.state, 1080)
        self.assertEqual(style.scanline_shape, "guiding_star")
        self.assertEqual(style.entry_anim, "star_drop")
        self.assertEqual(style.exit_anim, "star_return")
        response = style.custom_style_schemes["应答"]
        self.assertEqual(response.font_size_px, round(style.font_size_px * .76))
        self.assertEqual(response.role_effects.sing, "pudding_sing")
        self.assertIsNone(style.custom_style_schemes["主唱"].role_effects)

    def test_song_title_precedes_long_artist_list(self):
        self.state["song"].update(title="曲名", artist="歌手甲・歌手乙" * 20)
        name = render._safe_name(self.state)
        self.assertTrue(name.startswith("曲名 - 歌手甲・歌手乙"))
        self.assertLessEqual(len(name), 80)

    def test_cover_on_full_export_and_standalone(self):
        from PyQt6.QtGui import QImage

        self.state["options"]["cover"] = {"title": "Song"}
        write_json(self.store.state_path, self.state)
        render.cmd_export(self.store, ["cover"])
        path = next((self.root / "export").glob("* (封面).jpg"))
        image = QImage(str(path))
        self.assertEqual((image.width(), image.height()), (1920, 1080))
        self.assertTrue(self.store.abs(self.store.load()["exports"][0]["preview"]).exists())
        with patch.object(render, "load_track", return_value=(None, [])), \
                patch.object(render, "_export_mp4"), patch.object(render, "_export_cover") as cover:
            (self.root / "timing").mkdir(exist_ok=True)
            (self.root / "timing/project.sug").touch()
            render.cmd_export(self.store, ["mp4"], clip=1)
            render.cmd_export(self.store, ["mp4"], start=1, end=2)
            cover.assert_not_called()
            render.cmd_export(self.store, ["mp4"])
            cover.assert_called_once()
            self.store.update(lambda s: s["options"].update(cover=False))
            render.cmd_export(self.store, ["mp4"])
            cover.assert_called_once()


if __name__ == "__main__":
    unittest.main()
