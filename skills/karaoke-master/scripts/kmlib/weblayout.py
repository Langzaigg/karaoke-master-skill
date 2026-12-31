"""Static before/after glyphs and timing from the v5 Skia scene for the workbench."""

from __future__ import annotations

import hashlib
import time

import numpy as np

from .jobstore import JobStore, read_json, write_json


def _alpha_bbox(img) -> tuple[int, int, int, int] | None:
    ptr = img.constBits()
    ptr.setsize(img.sizeInBytes())
    arr = np.frombuffer(ptr, np.uint8).reshape(img.height(), img.bytesPerLine() // 4, 4)[:, : img.width(), 3]
    ys, xs = np.nonzero(arr > 3)
    if len(xs) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _sig(*parts) -> str:
    return hashlib.md5("|".join(repr(p) for p in parts).encode("utf-8", "replace")).hexdigest()[:12]


def _clocks(cells, intervals, x0, offset):
    """Convert Skia's resolved glyph intervals, including held notes, to web wipe keys."""
    keys = []
    for cell, interval in zip(cells, intervals):
        if not interval or interval[0] is None:
            continue
        a, b = interval
        left, right = cell.get("wipe_left"), cell.get("wipe_right")
        if None in (left, right, b):
            continue
        keys += [[a / 1000, round(left + offset - x0, 2)], [b / 1000, round(right + offset - x0, 2)]]
    return keys


def _sprites(track, style, ir, indices, w, h):
    """Render two clean states per uncached row in a single native process.

    All geometry comes from the complete page plan. Give each row a private
    display slot in a disposable scene so adjacent lines never leak into a PNG.
    """
    from copy import deepcopy
    from PyQt6.QtGui import QImage
    from krok_helper.subtitle_render.engine.export.native_export import iter_native_rgba_frames_at_times
    from krok_helper.subtitle_render.native.skia_backend import SkiaRendererProcess, SkiaSelection

    if not indices:
        return
    scene = deepcopy(ir)
    times = []
    start = 0
    for i, line in enumerate(scene["track"]["lines"]):
        intervals = line.get("resolved_intervals") or []
        if not intervals:
            continue
        offset = start + 400 - min(a for a, b in intervals)
        end = offset + max(b for a, b in intervals)
        line.update(display_start_ms=start, display_end_ms=end+500, end_ms=end,
                    entry_anim="none", exit_anim="none", karaoke_anim="none",
                    entry_duration_ms=0, exit_duration_ms=0, layout_offset_windows=[])
        if i in indices:
            times.extend([start+100, end+300])
        start = end + 600
        for char in line["chars"]:
            for key in ("start_ms", "pause_release_ms", "source_span_start_ms", "source_span_end_ms"):
                if char.get(key) is not None:
                    char[key] += offset
        line["resolved_intervals"] = [[a+offset, b+offset] for a,b in intervals]
        for ruby in scene["track"]["rubies"]:
            if ruby.get("target_line_index") == i:
                ruby["pos_start_ms"] += offset
                ruby["pos_end_ms"] += offset
        for group in scene["skia_layout"]["lines"][i].get("ruby_groups", []):
            for unit in group["units"]:
                unit["interval_ms"] = [t+offset for t in unit["interval_ms"]]

    class Prepared(SkiaRendererProcess):
        def configure(self, *args, **kwargs):
            self._send({"cmd": "configure", "ir": scene})
            return self._expect_ok(self._read_until_event("configured", timeout_s=self.configure_timeout_s))

    def factory(*a, **kw):
        return Prepared(*a, selection=SkiaSelection.from_environment(gpu_enabled=False), **kw)

    for _, pixels in iter_native_rgba_frames_at_times(
            track, style, times, width=w, height=h, fps=60, threads=1, chunk_frames=2, process_factory=factory):
        yield QImage(pixels, w, h, w*4, QImage.Format.Format_RGBA8888).copy()


def build(store: JobStore) -> dict:
    from dataclasses import replace
    from . import render

    render.qt_app()
    from krok_helper.subtitle_render.native.skia_scene import prepare_skia_scene_ir
    from krok_helper.subtitle_render.native.skia_process import resolve_skia_renderer_path

    st = store.load()
    sug = store.dir / "timing/project.sug"
    studio = st["options"].get("studio") or {}
    if not sug.is_file() and not studio.get("kra"):
        return {}
    W, H, _ = render._output_size(st)
    style = render.build_style(st, H, first_line_start=render._first_line_start(store))
    track, _ = render.load_track(sug, style, ruby=st["options"].get("ruby", True), advanced=studio)
    duration = float(st["media"]["source"]["duration"])
    # Keep glyphs still. Full motion, animated bands and extra tracks are seen in an engine frame.
    plain = replace(style, entry_anim="none", exit_anim="none", karaoke_anim="none",
                    scanline_enabled=False, sing_fx="none", line_band_enabled=False,
                    post_filter_enabled=False, lit_enabled=False, volume_enabled=False, title_overlays=[],
                    custom_style_schemes={k: replace(v, role_effects=None)
                                          for k, v in style.custom_style_schemes.items()})
    ir = prepare_skia_scene_ir(track, plain, executable=resolve_skia_renderer_path(),
                               width=W, height=H, fps=60, duration_ms=round(duration*1000))
    sprite_dir = store.dir / "render/web_sprites"
    sprite_dir.mkdir(parents=True, exist_ok=True)
    rev = int(time.time()*1000)
    prev = read_json(store.path("render", "web_layout.json")) or {}
    cached = {l["sig"]: l for l in prev.get("lines", []) if l.get("sig")
              and all(store.abs(l[k].split("?")[0]).is_file() for k in ("before", "after"))}
    style_sig = _sig("skia-v5", plain, W, H)
    pending = {}
    lines_out = []
    for index, (line, geom) in enumerate(zip(ir["track"]["lines"], ir["skia_layout"]["lines"], strict=True)):
        if line["is_blank"] or line.get("display_start_ms") is None or not geom.get("cells"):
            continue
        sig = _sig(style_sig, index, line, geom)
        if sig in cached:
            lines_out.append(cached[sig])
        else:
            pending[index] = (sig, line, geom)
    frames = _sprites(track, plain, ir, pending, W, H)
    try:
        for idx, (sig, line, geom) in pending.items():
            before, after = next(frames), next(frames)
            boxes = [box for box in (_alpha_bbox(before), _alpha_bbox(after)) if box]
            if not boxes:
                raise RuntimeError(f"第 {idx+1} 行未生成字图")
            x0 = max(0, min(b[0] for b in boxes)-2)
            y0 = max(0, min(b[1] for b in boxes)-2)
            x1 = min(W, max(b[2] for b in boxes)+2)
            y1 = min(H, max(b[3] for b in boxes)+2)
            box = [x0, y0, x1-x0, y1-y0]
            item = {"i": idx, "sig": sig, "lane": line["lane"], "box": box,
                    "start": line["display_start_ms"]/1000, "end": line["display_end_ms"]/1000}
            for key, img in (("before", before), ("after", after)):
                name = f"l{idx:03}_{sig}_{key[0]}.png"
                if not img.copy(*box).save(str(sprite_dir / name)):
                    raise OSError(f"无法保存字图 {name}")
                item[key] = f"render/web_sprites/{name}?v={rev}"
            offset = line.get("layout_offset_x", 0)
            wipe = _clocks(geom["cells"], line["resolved_intervals"], x0, offset)
            rubies, split = [], None
            for group in geom.get("ruby_groups", []):
                units = group["units"]
                keys = _clocks(units, [u.get("interval_ms") for u in units], x0, offset)
                if keys:
                    rubies.append({"left": keys[0][1], "right": keys[-1][1], "keys": keys})
                    split = max(split or 0, max(u["baseline_y"] for u in units)
                                + line.get("layout_offset_y", 0) - y0 + style.ruby_font_size_px*.18)
            item.update(left=wipe[0][1] if wipe else None, wipe=wipe, rubies=rubies, split=split)
            lines_out.append(item)
    finally:
        frames.close()
    lines_out.sort(key=lambda x: x["i"])
    data = {"version": 2, "w": W, "h": H, "rev": rev, "lines": lines_out,
            "entry_ms": style.entry_lead_ms, "exit_ms": style.exit_fade_ms}
    if st["options"].get("effect") == "starlight":
        data["starlight"] = {"width": style.scanline_width_px*H/1080, "highlight": style.scanline_color,
                            "colors": [style.fx_particle_color, style.fx_particle_color2],
                            "size": style.fx_particle_size_em*style.font_size_px, "count": style.fx_particle_count}
    data["title"] = _title_sprite(store, track, style, W, H, duration, rev)
    # lines wider than the frame (the renderer clips them) → split_line
    data["overflow"] = [l["i"] for l in lines_out if l["box"][0] <= 1 or l["box"][0] + l["box"][2] >= W - 1]
    keep = {"title.png"} | {l[k].split("/")[-1].split("?")[0] for l in lines_out for k in ("before", "after")}
    for f in sprite_dir.glob("*.png"):  # sprites of lines that changed
        if f.name not in keep:
            f.unlink(missing_ok=True)
    write_json(store.path("render", "web_layout.json"), data)
    store.update(lambda s: s.setdefault("render", {}).update(web_layout="render/web_layout.json", layout_rev=rev))
    return data


def _title_sprite(store, track, style, W, H, duration, rev):
    """Title card: render the title overlay alone (track without lyric lines)."""
    from copy import copy

    from PyQt6.QtCore import QRect
    from . import render

    overlays = [t for t in (style.title_overlays or []) if t.enabled and t.custom_windows]
    if not overlays:
        return None
    win = overlays[0].custom_windows[0]
    empty = copy(track)
    empty.lines = []
    empty.rubies = []
    mid = (win.begin_ms + win.end_ms) // 2
    img, = render.skia_frames(empty, style, [mid], W, H, duration)
    box = _alpha_bbox(img)
    if not box:
        return None
    x0, y0, x1, y1 = box
    img.copy(QRect(x0, y0, x1 - x0, y1 - y0)).save(str(store.dir / "render" / "web_sprites" / "title.png"))
    return {"src": f"render/web_sprites/title.png?v={rev}", "box": [x0, y0, x1 - x0, y1 - y0],
            "start": win.begin_ms / 1000.0, "end": win.end_ms / 1000.0,
            "fade_in": (win.fade_in_ms or 0) / 1000.0, "fade_out": (win.fade_out_ms or 0) / 1000.0}


def refresh(store: JobStore) -> None:
    """Best-effort rebuild after timing / style changes (never breaks the caller)."""
    try:
        build(store)
    except Exception as exc:  # pragma: no cover - diagnostics only
        store.log(f"网页预览布局刷新失败（引擎帧预览不受影响）：{exc}")
