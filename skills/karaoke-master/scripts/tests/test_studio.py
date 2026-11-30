import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kmlib import render, studio, tracks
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
            for band in studio.BANDS:
                self.assertEqual(studio.decorate(style, {"band": band}).line_band_image, "preset:" + band)
            for material in MATERIAL_KIND_LABELS:
                self.assertEqual(
                    studio.decorate(style, {"material": material}).karaoke_colors.after.text.material_kind,
                    material,
                )
            for kind in studio.FILTERS:
                self.assertEqual(studio.decorate(style, {"filter": kind}).post_filter_kind, kind)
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
        self.state["options"]["studio"] = {"band": "stars"}
        self.assertTrue(tracks.master_stale(self.store, self.state))


if __name__ == "__main__":
    unittest.main()
