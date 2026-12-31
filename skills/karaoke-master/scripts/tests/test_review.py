import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kmlib import commands, render, review, tracks
from kmlib.jobstore import JobStore, write_json


class ReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = JobStore(tmp.name)
        self.store.create("demo", {})
        self.store.patch(stage=3, song={"title": "Title</script>", "singers": []},
                         media={"source": {"duration": 8}},
                         options={"background": {"type": "color"}})
        self.lines = [{"text": "A", "start": 1.25, "qa": {"flag": "warn", "notes": ["换人"]}},
                      {"text": "B", "start": 4.5, "qa": {"flag": "ok"}}]
        write_json(self.store.path("timing", "timed.json"), {"lines": self.lines})
        for name in ("on.mp4", "off.mp4"):
            self.store.path("export", name).write_bytes(b"fixture")
        self.store.patch(exports=[
            dict(kind="mp4", state="done", path="export/on.mp4",
                 visual_stamp=tracks.visual_stamp(self.store, self.store.load())),
            dict(kind="onoff", state="done", files=["export/on.mp4", "export/off.mp4"]),
        ])

    def test_silent_and_workbench(self):
        args = SimpleNamespace(job=str(self.store.dir), kinds="mp4,onoff", start=0, end=None,
                               clip=None, cast_delay=None)
        self.assertEqual(self.store.load()["mode"], "silent")
        with patch.object(render, "cmd_export", return_value=0), patch.object(review, "build") as build, \
                patch.object(commands, "_p"):
            commands.cmd_export(args)
            build.assert_called_once()
            build.reset_mock()
            args.clip = 2
            commands.cmd_export(args)
            args.clip = None
            args.kinds = "cover"
            commands.cmd_export(args)
            args.kinds = "mp4"
            self.store.patch(mode="workbench")
            commands.cmd_export(args)
            build.assert_not_called()

    def test_review_without_transcode(self):
        result = review.build(self.store)
        self.assertEqual(result["pending"], 1)
        html = Path(result["page"]).read_text(encoding="utf-8")
        self.assertNotIn("Title</script>", html)
        self.assertIn("换人", html)
        self.assertIn("off.mp4", html)
        self.assertIsNone(review.served_file(self.store, "../job.json"))
        self.assertTrue(review.served_file(self.store, "on").is_file())
        self.store.abs("export/on.mp4").write_bytes(b"replacement")
        self.assertIsNone(review.served_file(self.store, "on"))

    def test_explicit_points_and_bad_input(self):
        review.build(self.store, points=[{"line": 2, "status": "confirmed"}])
        self.assertEqual(review.build(self.store)["pending"], 0)
        data = review.normalize([{"line": 2, "status": "confirmed"},
                                 {"time": .8, "label": "A"}], self.lines, 8)
        self.assertEqual([p["time"] for p in data], [.8, 4.5])
        self.assertEqual(data[1]["status"], "已确认")
        self.assertEqual(review.normalize([], self.lines, 8), [])
        for item in [{"line": 0}, {"line": 3}, {"time": -1}, {"time": float("nan")},
                     {"time": 9}, {"line": 1, "status": "ok?"}]:
            with self.assertRaises(ValueError):
                review.normalize([item], self.lines, 8)

    def test_stale_or_missing_export_cannot_replace_review(self):
        result = review.build(self.store)
        prev = Path(result["page"]).read_bytes()
        self.store.path("timing", "project.sug").write_text("changed")
        with self.assertRaises(ValueError):
            review.build(self.store)
        self.assertEqual(Path(result["page"]).read_bytes(), prev)
        self.store.patch(exports=[])
        with self.assertRaises(ValueError):
            review.build(self.store)


if __name__ == "__main__":
    unittest.main()
