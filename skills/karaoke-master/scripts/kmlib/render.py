"""Subtitle rendering with the pinned Skia sidecar and Qt compositing.

* stage 1 previews: template / effect / singer galleries rendered by the real
  engine on a frame of the user's own material, using the song's first lines;
* stage 3: engine frames at any time, ``.yurika`` project and MP4 export.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import replace
from pathlib import Path

from . import media, styles, studio
from .jobstore import JobStore, read_json, write_json
from .paths import ensure_repo_on_path, ffmpeg_exe, hidden_subprocess_kwargs

_APP = None


def qt_app():
    """QApplication for off-screen QImage painting.

    On Windows the native ``windows`` platform is used (no window is ever
    shown): the ``offscreen`` plugin there has no system font database and
    renders tofu. Elsewhere / headless, ``offscreen`` + ``QT_QPA_FONTDIR``.
    """
    global _APP
    platform = os.environ.get("KM_QT_PLATFORM")
    if platform:
        os.environ["QT_QPA_PLATFORM"] = platform
    elif os.name != "nt":
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen" and os.name == "nt":
        windows = os.environ.get("WINDIR") or os.environ.get("SystemRoot")
        if windows:
            os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(windows, "Fonts"))
    ensure_repo_on_path()
    from PyQt6.QtWidgets import QApplication

    _APP = QApplication.instance() or QApplication([])
    return _APP


# ----------------------------------------------------------------- style
def build_style(st: dict, height: int, *, include_title: bool = True, first_line_start: float | None = None):
    qt_app()
    from krok_helper.subtitle_render.domain.models import (
        Style,
        TitleOverlay,
        TitleTimeWindow,
        rescale_font_sizes,
        rescale_layout_sizes,
    )

    opts = st.get("options", {})
    tpl = styles.template(opts.get("template"), singer_tints=opts.get("singer_tints"))
    eff = styles.effect(opts.get("effect"))
    style = styles.apply_template(Style(), tpl)
    advanced = opts.get("studio") or {}
    if advanced:
        style = studio.apply_layout_font(style, advanced)
    style = styles.apply_effect(style, eff)
    style = styles.apply_overrides(style, opts.get("overrides"))
    singers = st.get("song", {}).get("singers") or []
    if len(singers) > 1 or (singers and opts.get("singer_styles")):
        schemes = dict(style.custom_style_schemes)
        by_name = {s["name"]: (opts.get("singer_styles") or {}).get(s.get("id"), {}) for s in singers}
        for name, c in styles.singer_colors(singers, opts.get("singer_styles")).items():
            scheme = styles.singer_scheme(tpl, c["color"], c["bands"])
            custom = by_name[name]
            if custom.get("role_effects"):
                from krok_helper.subtitle_render.domain.role_effects import role_effects_from_dict
                scheme = replace(scheme, role_effects=role_effects_from_dict(custom["role_effects"]))
            if "size_pct" in custom:
                scale = int(custom["size_pct"])
                if not 40 <= scale <= 150:
                    raise ValueError("角色字号比例应在 40–150 之间")
                scheme = replace(scheme, font_size_px=round(style.font_size_px * scale / 100))
            schemes[name] = scheme
        style = replace(style, custom_style_schemes=schemes)
    if include_title and opts.get("title", True) and (st.get("song") or {}).get("title"):
        seg = st.get("segment") or {}
        begin = float(seg.get("start") or 0.0)
        end = begin + 7.0
        if first_line_start is not None and first_line_start - begin > 3.0:
            end = min(begin + 9.0, first_line_start - 0.4)
        title = replace(
            style.title_overlays[0] if style.title_overlays else TitleOverlay(),
            enabled=True, text_template="{title}\n{artist}", show_mode="custom",
            font_family=styles.resolve_font(tpl["fonts"]), font_family_latin=styles.resolve_font(tpl["fonts"]),
            font_size_px=46,
            custom_windows=[TitleTimeWindow(begin_ms=int(begin * 1000), end_ms=int(end * 1000),
                                            fade_in_ms=400, fade_out_ms=600)],
        )
        style = replace(style, title_overlays=[title])
    else:
        style = replace(style, title_overlays=[replace(t, enabled=False) for t in style.title_overlays])
    if advanced:
        style = studio.decorate(style, advanced, preserve_roles=bool(tpl.get("singer_tints") and len(singers) > 1))
        style = styles.apply_overrides(style, opts.get("overrides"))
        if advanced.get("intro_top_until"):
            from krok_helper.subtitle_render.domain.models import LyricsLayout

            intro = LyricsLayout(name="片头避让下方署名", layout_id="km-intro-top",
                                 line_y_position="top", line_y_margin_px=132, line_gap_px=42,
                                 line_alignments=["left", "right"])
            style = replace(style, layouts=[*style.layouts, intro])
    style = rescale_layout_sizes(style, height)
    style = rescale_font_sizes(style, height)
    return style


def load_track(sug_path: Path, style, *, ruby: bool = True, advanced: dict | None = None):
    qt_app()
    from krok_helper.subtitle_render.domain.timing import SubtitleLoadingSettings
    from krok_helper.subtitle_render.engine.layout.page.plan import (
        build_page_plan,
        project_page_plan_to_legacy_fields,
    )
    from krok_helper.subtitle_render.sources.sug import load_sug_axis_tracks

    advanced = advanced or {}
    tracks = []
    if sug_path.is_file() and not (advanced.get("kra") and advanced.get("kra_mode") == "primary"):
        tracks = [axis.track for axis in load_sug_axis_tracks(str(sug_path))]
    tracks.extend(studio.kra_tracks(advanced))
    if not tracks:
        raise ValueError("工程尚无字幕源")
    for t in tracks:
        # An untimed closing bracket can make SUG use the next lead onset
        # as the end of a line whose backing vocal is still sounding.
        for line in t.lines:
            release = max((c.pause_release_ms or 0 for c in line.chars), default=0)
            if release > (line.end_ms or 0):
                line.end_ms = release
        if not ruby:
            t.rubies = []
        t.page_plan = build_page_plan(t, SubtitleLoadingSettings(), style)
        if advanced.get("intro_top_until"):
            from krok_helper.subtitle_render.engine.layout.page.plan import (
                renderable_line_indices, set_pages_layout, timing_line_start_ms,
            )

            # Keep the full page together, including its waiting line.
            indices = iter(renderable_line_indices(t))
            pages = (p for section in t.page_plan.sections for p in section.pages)
            top = []
            for n, page in enumerate(pages):
                lines = [t.lines[next(indices)] for _ in range(page.line_count)]
                if lines and timing_line_start_ms(lines[0]) < float(advanced["intro_top_until"]) * 1000:
                    top.append(n)
            set_pages_layout(t, style, top, "km-intro-top")
        project_page_plan_to_legacy_fields(t, style)
    return tracks[0], tracks[1:]


# ------------------------------------------------------------ background
def video_frame(path: Path, t: float, w: int, h: int, cache_dir: Path | None = None):
    from PyQt6.QtGui import QImage

    out = None
    if cache_dir:
        out = cache_dir / f"bg_{abs(hash(str(path))) % 10**8}_{int(t * 10)}_{w}.jpg"
        if out.exists():
            return QImage(str(out))
    target = out or Path(os.environ.get("TEMP", ".")) / f"km_bg_{os.getpid()}.jpg"
    cmd = [ffmpeg_exe(), "-y", "-v", "error", "-ss", f"{max(0.0, t):.3f}", "-i", str(path), "-frames:v", "1",
           "-vf", f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black",
           "-q:v", "2", str(target)]
    subprocess.run(cmd, capture_output=True, **hidden_subprocess_kwargs())
    img = QImage(str(target))
    return img if not img.isNull() else None


BACKGROUND_TYPES = {
    "source": "原视频", "video": "视频", "mv": "可视化", "montage": "混剪", "subs": "仅 KTV 字幕",
    "oped": "OPED 拼接", "color": "纯色", "image": "图片",
}


def background_spec(store: JobStore, st: dict) -> dict:
    """Effective background: {"kind": video|image|color, "path"?, "color"?} plus
    ``design`` (a rendered AMV / montage video), ``pending_design`` (not rendered
    yet: its still stands in) or ``subs`` (subtitles only on a plain colour).

    With ``options.background.visualize`` on, a 视频 / OPED / 图片 background gets the
    乐曲可视化 composited on as one extra layer (see ``_visualize_background``); design
    backgrounds carry their own visualisation layers instead."""
    out = _base_background(store, st)
    return _apply_visualize_bg(store, st, out)


def _base_background(store: JobStore, st: dict) -> dict:
    opts = st.get("options", {})
    bg = dict(opts.get("background") or {})
    has_video = st["media"].get("source", {}).get("has_video")
    kind = bg.get("type") or ("source" if has_video else "mv")
    if kind == "source" and has_video:
        out = {"kind": "video", "path": st["media"]["source"]["path"]}
        if bg.get("offset"):
            out["offset"] = float(bg["offset"])  # 背景从素材的第 N 秒开始（掐掉片头）
        return out
    if kind == "video" and bg.get("path"):
        p = Path(bg["path"])
        p = p if p.is_absolute() else store.abs(bg["path"])
        if p.is_file():
            out = {"kind": "video", "path": str(p), "external": True}
            if bg.get("offset"):
                out["offset"] = float(bg["offset"])
            return out
    if kind in ("mv", "spectrum", "montage") or (kind in ("source", "video") and not has_video):
        from . import mv

        dk = "montage" if kind == "montage" else "mv"  # "spectrum" = older name of the AMV background
        video = mv.design_video(store, st, dk)
        if video is not None:
            return {"kind": "video", "path": str(video), "design": dk}
        still = ((st.get("media") or {}).get("design_still") or {}).get(dk)
        if still and store.abs(still).is_file():
            return {"kind": "image", "path": str(store.abs(still)), "pending_design": dk}
        return {"kind": "color", "color": "#101426", "pending_design": dk}
    if kind == "subs":
        return {"kind": "color", "color": bg.get("color") or "#000000", "subs": True}
    if kind == "oped":
        op = (st.get("media") or {}).get("oped") or {}
        video = op.get("video")
        if video:
            p = Path(video)
            p = p if p.is_absolute() else store.abs(video)
            if p.is_file():
                return {"kind": "video", "path": str(p), "external": True}
        still = op.get("still")
        if still and store.abs(still).is_file():
            return {"kind": "image", "path": str(store.abs(still))}
        return {"kind": "color", "color": "#101426"}
    if kind == "image" and bg.get("path"):
        p = Path(bg["path"])
        return {"kind": "image", "path": str(p if p.is_absolute() else store.abs(bg["path"]))}
    return {"kind": "color", "color": bg.get("color") or "#0E1022"}


# ------------------------------------------------- visualiser as an extra layer
# ``options.background.visualize``: the 乐曲可视化 is an independent layer over whatever
# background plays. How the background is prepared under it follows the material's own
# quality (``options.background.visualize_mode``: auto / overlay / dim / blur).
VISUALIZE_MODES = {"overlay": "直接叠加", "dim": "背景变淡", "blur": "毛玻璃（仅图案覆盖处）"}


def resolve_visualize_mode(bg: dict, h: int, fps: int) -> str:
    """overlay / dim / blur for this background. ``auto`` reads the material: the closer
    it is to the output spec, the less it needs hiding under the visualiser."""
    mode = str(bg.get("visualize_mode") or "auto").lower()
    if mode in VISUALIZE_MODES:
        return mode
    try:
        info = media.probe(bg["path"]) if bg.get("path") else {}
    except Exception:
        return "dim"
    hh = float(info.get("height") or 0)
    if not hh:
        return "dim"
    hr = min(1.0, hh / max(1, h))
    fr = min(1.0, float(info.get("fps") or 0) / max(1, fps)) if info.get("fps") else 1.0
    score = hr * (0.9 + 0.1 * fr)
    return "overlay" if score >= 0.93 else ("dim" if score >= 0.55 else "blur")


def _apply_visualize_bg(store: JobStore, st: dict, out: dict) -> dict:
    bg = dict((st.get("options") or {}).get("background") or {})
    if not bg.get("visualize") or out.get("design") or out.get("pending_design") or out.get("subs"):
        return out
    if out.get("kind") not in ("video", "image") or not out.get("path"):
        return out
    try:
        return _visualize_background(store, st, out, bg.get("visualize_mode"))
    except Exception as exc:  # a failed overlay must never take the export down
        store.log(f"可视化叠加失败，改用未叠加的背景：{exc}")
        return out


def _visualize_background(store: JobStore, st: dict, bg: dict, want_mode: str | None = None) -> dict:
    """Composite the visualiser onto a video / image background (cached).

    One ffmpeg pass per song: prepare the background per the treatment, then screen-blend
    the overlay (rendered once on black — black contributes nothing). The result is a
    plain background file, so nothing downstream needs to know about the visualiser.
    ``blur`` frosts only the area the visualiser covers (the overlay doubles as the
    mask), so whatever shape the agent designed is the shape that gets the glass.
    """
    import hashlib

    from . import mv

    w, h, _ = _output_size(st)
    fps = media.resolve_fps(st)
    # the treatment the user picked lives in ``options.background``, not in the effective dict
    probe = {**bg, "visualize_mode": want_mode} if want_mode else bg
    mode = resolve_visualize_mode(probe, h, fps)
    src = Path(bg["path"])
    # The prepared file plays from 0, so a start offset has to be consumed here ("start
    # N s in" is how a title card is skipped without re-encoding the material).
    off = float(bg.get("offset") or 0.0) if bg["kind"] == "video" else 0.0
    plain = {k: v for k, v in bg.items() if k != "offset"}
    overlay = store.path("render", "visual_overlay.mp4")
    mv.render_overlay(store, st, overlay)      # cached on its own (spec / size / fps / audio)
    try:
        ostamp = f"{overlay.stat().st_mtime_ns}:{overlay.stat().st_size}"
    except OSError:
        ostamp = "0"
    try:
        stamp = f"{src.stat().st_mtime_ns}:{src.stat().st_size}"
    except OSError:
        stamp = "0"
    sig = hashlib.sha1(f"{src}|{stamp}|{mode}|{w}x{h}@{fps}|{off:.3f}|{ostamp}".encode()).hexdigest()[:16]
    dst = store.path("render", f"bg_vis_{mode}.mp4")
    meta = dst.with_suffix(".mp4.sig")
    if dst.is_file() and meta.is_file():
        try:
            if meta.read_text(encoding="utf-8").strip() == sig:
                return {**plain, "path": str(dst), "visualize_mode": mode}
        except OSError:
            pass

    pix = [f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}"] if bg["kind"] == "image" else []
    if mode == "blur":
        # 毛玻璃只落在可视化图案覆盖到的地方：拿叠加层自身当遮罩（转灰度 + 提对比 + 羽化），
        # 图案底下模糊、其余画面保持清晰。图案是什么形状，模糊区就是什么形状。
        base = ";".join([
            "[0:v]" + ",".join(pix + ["format=gbrp", "split=2[b0][b1]"]),
            "[b1]boxblur=18:2,eq=brightness=-0.06:saturation=0.95[bb]",
            "[1:v]format=gbrp,split=2[o][m0]",
            "[m0]format=gray,boxblur=16:2,eq=gamma=2.0,boxblur=4:1[mk]",
            "[b0][bb][mk]maskedmerge,format=gbrp[t]",
        ])
        ovl = "[t][o]blend=all_mode=screen:shortest=1,format=yuv420p[out]"
    else:
        treat = "null" if mode == "overlay" else "eq=brightness=-0.10:saturation=0.90"
        base = "[0:v]" + ",".join(pix + [treat, "format=gbrp[t]"])
        # Screen-blend in RGB: in YUV the chroma planes would be screened too and a black
        # overlay would tint the whole frame instead of adding nothing.
        ovl = "[1:v]format=gbrp[o];[t][o]blend=all_mode=screen:shortest=1,format=yuv420p[out]"
    inputs = (["-loop", "1", "-framerate", str(fps)] if bg["kind"] == "image"
              else (["-ss", f"{off:.3f}"] if off else [])) + ["-i", str(src)]
    cmd = [ffmpeg_exe(), "-v", "error", "-y", *inputs, "-i", str(overlay), "-filter_complex",
           f"{base};{ovl}",
           "-map", "[out]", "-map", "0:a?", "-c:a", "copy", "-c:v", "libx264", "-preset", "veryfast",
           "-crf", "18", "-movflags", "+faststart", str(dst)]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0 or not dst.is_file():
        raise RuntimeError((r.stderr or b"").decode("utf-8", "replace")[-400:])
    meta.write_text(sig, encoding="utf-8")
    store.log(f"乐曲可视化已叠加（{VISUALIZE_MODES[mode]}）：{dst.name}")
    return {**plain, "path": str(dst), "visualize_mode": mode}


def paint_background(img, bg: dict, t: float, cache_dir: Path | None = None):
    from PyQt6.QtCore import QRectF, Qt
    from PyQt6.QtGui import QColor, QImage, QPainter

    w, h = img.width(), img.height()
    painter = QPainter(img)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    painter.fillRect(0, 0, w, h, QColor(bg.get("color") or "#000000"))
    src = None
    if bg["kind"] == "video":
        src = video_frame(Path(bg["path"]), t + float(bg.get("offset") or 0.0), w, h, cache_dir)
    elif bg["kind"] == "image":
        src = QImage(bg["path"])
        if not src.isNull():
            src = src.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
    if src is not None and not src.isNull():
        painter.drawImage(QRectF((w - src.width()) / 2, (h - src.height()) / 2, src.width(), src.height()), src)
    painter.end()


def backend_message(store, message):
    message = str(message)
    store.log(message)
    if "Skia 字幕后端" in message:
        store.update(lambda job: job.setdefault("render", {}).update(backend_status=message))


def skia_frames(track, style, timestamps, w, h, duration, *, extras=(), gpu=False, backend_log=None):
    """Native v5 subtitle layers. Copy each frame before releasing the shared buffer."""
    from functools import partial
    from PyQt6.QtGui import QImage
    from krok_helper.subtitle_render.engine.export.native_export import iter_native_rgba_frames_at_times
    from krok_helper.subtitle_render.native.skia_backend import SkiaRendererProcess, SkiaSelection

    factory = partial(SkiaRendererProcess, selection=SkiaSelection.from_environment(gpu_enabled=gpu),
                      on_backend_info=backend_log)
    frames = iter_native_rgba_frames_at_times(
        track, style, timestamps, width=w, height=h, fps=60, threads=1, chunk_frames=2,
        duration_ms=round(duration * 1000) if duration else None, extra_tracks=list(extras),
        process_factory=factory)
    try:
        for _, pixels in frames:
            yield QImage(pixels, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
    finally:
        frames.close()


def render_frame(track, extras, style, t: float, w: int, h: int, bg: dict, *, duration: float | None = None,
                 cache_dir: Path | None = None, dim: float = 0.0, bg_t: float | None = None, skia: bool = False, backend_log=None):
    qt_app()
    from PyQt6.QtGui import QColor, QImage, QPainter

    frame = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    paint_background(frame, bg, t if bg_t is None else bg_t, cache_dir)
    layer, = skia_frames(track, style, [round(t * 1000)], w, h, duration, extras=extras,
                         gpu=skia, backend_log=backend_log)
    p = QPainter(frame)
    if dim:
        p.fillRect(0, 0, w, h, QColor(0, 0, 0, int(255 * dim)))
    p.drawImage(0, 0, layer)
    p.end()
    return frame


# ------------------------------------------------------------ previews
def _sample_project(store: JobStore, st: dict, n_lines: int = 2, per_line: float = 3.2,
                    singer_ids: list[str] | None = None):
    """A tiny SUG project with synthetic, evenly spread timing built from the
    song's own first included lines (ruby included)."""
    from . import sugbridge

    lines = [l for l in st["lyrics"]["lines"] if l.get("include", True) and l["text"].strip()]
    if not lines:
        lines = [{"text": "サンプル歌詞をここに表示", "ruby": [[3, 4, "かし"], [8, 9, "ひょうじ"]]},
                 {"text": "Karaoke Master プレビュー", "ruby": []}]
    picked = []
    for i in range(n_lines):
        src = lines[i % len(lines)]
        picked.append({"text": src["text"], "ruby": [r[:3] for r in src.get("ruby", [])],
                       "singer": (singer_ids[i] if singer_ids and i < len(singer_ids) else src.get("singer"))})
    singers = st["song"].get("singers") or []
    project = sugbridge.build_project(picked, singers=singers,
                                      meta={"title": st["song"].get("title"), "artist": st["song"].get("artist")})
    t = 2.0
    spans = []
    for sentence in project.sentences:
        cps = sum(max(1, ch.check_count) for ch in sentence.characters if ch.check_count > 0) or 1
        step = per_line / cps
        start = t
        for ch in sentence.characters:
            if ch.check_count <= 0:
                ch.timestamps = []
                continue
            ch.timestamps = [int((t + k * step) * 1000) for k in range(ch.check_count)]
            t += step * ch.check_count
            if ch.is_sentence_end:
                ch.sentence_end_ts = int(t * 1000)
        last = sentence.characters[-1]
        if last.is_sentence_end and last.sentence_end_ts is None:
            last.sentence_end_ts = int(t * 1000)
        spans.append((start, t))
        t += 0.25
    path = store.path("previews", "sample.sug")
    sugbridge.save_project(project, path)
    return path, spans


def _preview_background(store: JobStore, st: dict) -> tuple[dict, float]:
    bg = background_spec(store, st)
    seg = st.get("segment") or {}
    dur = st.get("media", {}).get("source", {}).get("duration") or 60
    t_bg = float(seg.get("start", 0)) + (float(seg.get("end", dur)) - float(seg.get("start", 0))) * 0.42
    return bg, t_bg


def studio_sample(store):
    """Render the selected combination once, including the job's real background."""
    st = store.load()
    advanced = st["options"].get("studio") or {}
    path = store.path("previews", "studio_sample.jpg")
    first = _first_line_start(store)
    if first is not None or advanced.get("kra"):
        t = first + 0.6 if first is not None else 2.0
        render_job_frame(store, t, path)
    else:
        sug, spans = _sample_project(store, st)
        try:
            style = build_style(st, 720, include_title=False)
            track, extras = load_track(sug, style, ruby=st["options"].get("ruby", True))
            bg, bg_t = _preview_background(store, st)
            t = sum(spans[0]) / 2
            frame = render_frame(track, extras, style, t, 1280, 720, bg, bg_t=bg_t,
                                 skia=advanced.get("backend") == "skia",
                                 backend_log=lambda m: backend_message(store, m))
            _save_scaled(frame, path, 960)
        finally:
            sug.unlink(missing_ok=True)
    store.update(lambda j: j.setdefault("previews", {}).update(studio_sample={"path":store.rel(path),"t":t,"rev":time.time_ns()}))


def _save_scaled(img, path: Path, w: int) -> None:
    from PyQt6.QtCore import Qt

    img.scaledToWidth(w, Qt.TransformationMode.SmoothTransformation).save(str(path), quality=88)


def cmd_previews(store: JobStore, only: list[str] | None = None) -> int:
    qt_app()
    from PyQt6.QtGui import QImage, QPainter

    st = store.load()
    only = set(only or ["templates", "effects", "singers"])
    store.set_status("正在用渲染引擎生成样式预览", "working")
    W, H = 1280, 720
    bg, t_bg = _preview_background(store, st)
    cache = store.path("previews", "cache", "x").parent
    sample, spans = _sample_project(store, st)
    (l1s, l1e), (l2s, l2e) = spans[0], spans[1]
    rev = int(time.time())
    previews = dict(st.get("previews") or {})
    opts = st.get("options", {})

    def frame_for(st_variant: dict, t: float, bg_t: float):
        style = build_style(st_variant, H, include_title=False)
        track, extras = load_track(sample, style, ruby=st_variant.get("options", {}).get("ruby", True))
        return render_frame(track, extras, style, t, W, H, {**bg}, cache_dir=cache, duration=l2e + 2, bg_t=bg_t,
                            skia=(st_variant["options"].get("studio") or {}).get("backend") == "skia")

    if "templates" in only:
        out = {}
        for tpl in styles.TEMPLATES:
            variant = json.loads(json.dumps(st))
            variant.setdefault("options", {})["template"] = tpl["id"]
            variant["options"]["effect"] = "classic"
            # overrides（字号 / 底部间距等）保留：模板预览要反映用户当前的字号与间距
            variant["song"]["singers"] = []
            img = frame_for(variant, l1s + (l1e - l1s) * 0.55, t_bg)
            path = store.path("previews", f"tpl_{tpl['id']}.jpg")
            _save_scaled(img, path, 640)
            out[tpl["id"]] = f"previews/tpl_{tpl['id']}.jpg?v={rev}"
            store.log(f"模板预览：{tpl['name']}")
        previews["templates"] = out
    if "effects" in only:
        out = {}
        frames_t = [l1s - 0.55, l1s - 0.15, l1s + (l1e - l1s) * 0.35, l1s + (l1e - l1s) * 0.8,
                    l2s + (l2e - l2s) * 0.5, l2e + 0.05, l2e + 0.35, l2e + 0.9]
        for eff in styles.EFFECTS:
            variant = json.loads(json.dumps(st))
            variant.setdefault("options", {})["effect"] = eff["id"]
            variant["options"].setdefault("template", opts.get("template") or "classic")
            fw, fh = 480, 270
            strip = QImage(fw * len(frames_t), fh, QImage.Format.Format_RGB32)
            p = QPainter(strip)
            for k, t in enumerate(frames_t):
                img = frame_for(variant, t, t_bg)
                p.drawImage(k * fw, 0, img.scaled(fw, fh))
            p.end()
            path = store.path("previews", f"fx_{eff['id']}.jpg")
            strip.save(str(path), quality=85)
            out[eff["id"]] = {"sprite": f"previews/fx_{eff['id']}.jpg?v={rev}", "frames": len(frames_t)}
            store.log(f"特效预览：{eff['name']}")
        previews["effects"] = out
    singers = st["song"].get("singers") or []
    if "singers" in only and singers:
        out = {}
        for k, s in enumerate(singers):
            ids = [s["id"], s["id"]]
            sample_k, spans_k = _sample_project(store, st, n_lines=2, singer_ids=ids)
            style = build_style(st, H, include_title=False)
            track, extras = load_track(sample_k, style, ruby=opts.get("ruby", True))
            a, b = spans_k[0]
            img = render_frame(track, extras, style, a + (b - a) * 0.6, W, H, bg, cache_dir=cache, duration=b + 6,
                               bg_t=t_bg, skia=(opts.get("studio") or {}).get("backend") == "skia")
            crop = img.copy(0, int(H * 0.52), W, int(H * 0.48))
            path = store.path("previews", f"singer_{s['id']}.jpg")
            _save_scaled(crop, path, 640)
            out[s["id"]] = f"previews/singer_{s['id']}.jpg?v={rev}"
        previews["singers"] = out
        sample.unlink(missing_ok=True)
    previews["catalog"] = styles.catalog()
    store.update(lambda s: s.update(previews=previews))
    write_web_style(store)
    store.set_status("样式预览已更新", "working")
    return 0


def write_web_style(store: JobStore, refresh: bool = True) -> dict:
    qt_app()
    st = store.load()
    opts = st.get("options", {})
    tpl = styles.template(opts.get("template"), singer_tints=opts.get("singer_tints"))
    eff = styles.effect(opts.get("effect"))
    singers = st["song"].get("singers") or []
    colors = styles.singer_colors(singers, opts.get("singer_styles"))
    singers = [dict(s, **colors[s["name"]]) for s in singers]
    ws = styles.web_style(tpl, eff, singers, opts.get("overrides"), font=styles.resolve_font(tpl["fonts"]))
    ws["ruby"] = opts.get("ruby", True)
    ws["by_name"] = {s["name"]: ws["singers"][s["id"]] for s in singers}
    ws["rev"] = int(time.time() * 1000)
    write_json(store.path("render", "web_style.json"), ws)
    store.update(lambda s: s.setdefault("render", {}).update(web_style="render/web_style.json", rev=ws["rev"]))
    if refresh:
        from . import weblayout

        weblayout.refresh(store)  # no-op before timing exists
    return ws


# --------------------------------------------------------------- frames
def _output_size(st: dict) -> tuple[int, int, int]:
    opts = st.get("options", {})
    res = str(opts.get("resolution") or "1920x1080")
    w, h = (int(x) for x in res.lower().split("x"))
    return w, h, media.resolve_fps(st)


def _first_line_start(store: JobStore) -> float | None:
    view = read_json(store.dir / "timing" / "timed.json")
    if not view:
        return None
    return next((l["start"] for l in view["lines"] if l.get("start") is not None), None)


def render_job_frame(store: JobStore, t: float, out: Path) -> Path:
    st = store.load()
    w, h, _ = _output_size(st)
    style = build_style(st, h, first_line_start=_first_line_start(store))
    track, extras = load_track(store.dir / "timing" / "project.sug", style, ruby=st.get("options", {}).get("ruby", True), advanced=st.get("options", {}).get("studio"))
    bg = background_spec(store, st)
    duration = st["media"].get("source", {}).get("duration")
    img = render_frame(track, extras, style, t, w, h, bg, duration=duration,
                       cache_dir=store.path("previews", "cache", "x").parent,
                       skia=(st["options"].get("studio") or {}).get("backend") == "skia",
                       backend_log=lambda message: backend_message(store, message))
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(out))
    return out


# --------------------------------------------------------------- export
def output_dir(store: JobStore, st: dict) -> Path:
    """Finished files go to ``options.output_dir`` (e.g. an output folder next to
    the user's media) or the project's ``export`` folder."""
    out = (st.get("options") or {}).get("output_dir")
    path = Path(out) if out else store.dir / "export"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _safe_name(st: dict) -> str:
    song = st.get("song", {})
    base = " - ".join(x for x in (song.get("title"), song.get("artist")) if x) or st["id"]
    return re.sub(r"[\\/:*?\"<>|]+", "_", base).strip()[:80]


def _record_export(store: JobStore, kind: str, **fields) -> None:
    def apply(st: dict) -> None:
        items = [e for e in st.get("exports", []) if e.get("kind") != kind]
        items.append({"kind": kind, **fields})
        order = ["preview", "sug", "yurika", "lrc", "mp4", "alpha", "onoff", "mv", "hires", "cover"]
        items.sort(key=lambda e: order.index(e["kind"]) if e["kind"] in order else 9)
        st["exports"] = items

    store.update(apply)


def _export_cover(store, st, bg):
    from .cover import save_cover

    out = output_dir(store, st) / f"{_safe_name(st)} (封面).jpg"

    def generate():
        fields = save_cover(store, st, bg, out)
        _record_export(store, "cover", state="done", label="歌曲封面", path=store.rel(out), **fields)
        store.log(f"已生成封面：{out.name}")

    _guarded(store, "cover", "歌曲封面", generate)


def cmd_export(store: JobStore, kinds: list[str], *, clip: float | None = None, start: float = 0.0, end: float | None = None) -> int:
    """Export deliverables. ``clip`` (seconds) renders only the beginning of the
    karaoke video as a quick preview (``<name> (preview).mp4``)."""
    from . import sugbridge

    st = store.load()
    if kinds == ["cover"]:
        if clip is not None or start or end is not None:
            raise ValueError("单独导出封面时请用 cover.time 指定取帧位置")
        _export_cover(store, st, _base_background(store, st))
        return 0
    sug_src = store.dir / "timing" / "project.sug"
    advanced = st["options"].get("studio") or {}
    if not sug_src.is_file() and not advanced.get("kra"):
        raise SystemExit("尚未完成打轴")
    duration = float(st["media"]["source"]["duration"])
    if clip is not None and (end is not None or start):
        raise ValueError("--clip 与起止时间不能混用")
    if end is not None or start or clip is not None:
        end = min(duration, clip) if clip is not None else duration if end is None else end
        if not 0 <= start < end <= duration:
            raise ValueError("时间范围须位于歌曲内，且结束时间晚于开始时间")
        clip = end - start
    name = _safe_name(st)
    out_dir = output_dir(store, st)
    source = st["media"].get("source", {}).get("path")
    sug_out = sug_src
    if not clip and any(kind in kinds for kind in ("sug", "lrc", "yurika")):
        sug_out = out_dir / f"{name}.sug"
        if advanced.get("kra") and (advanced.get("kra_mode") == "primary" or not sug_src.is_file()):
            project = studio.kra_sug(advanced, sug_out, st.get("song") or {}, source)
        else:
            project = sugbridge.load_project(sug_src)
            sugbridge.save_project(project, sug_out, media_path=source)
        if "sug" in kinds:
            _record_export(store, "sug", state="done", path=store.rel(sug_out), label="SUG 打轴工程")
        if "lrc" in kinds:
            lrc = sugbridge.export_lyrics(project, out_dir / f"{name}.lrc", "LRC (逐字)")
            _record_export(store, "lrc", state="done", path=store.rel(lrc), label="逐字 LRC")
    preview_suffix = f" ({start:.3f}-{end:.3f}s)" if start else " (preview)"
    w, h, fps = _output_size(st)
    style = build_style(st, h, first_line_start=_first_line_start(store))
    track, extras = load_track(sug_out, style, ruby=st.get("options", {}).get("ruby", True), advanced=st.get("options", {}).get("studio"))
    bg = background_spec(store, st)
    if "yurika" in kinds and not clip:
        path = _save_yurika(store, st, out_dir / f"{name}.yurika", sug_out, track, extras, style, bg, w, h, fps)
        _record_export(store, "yurika", state="done", path=store.rel(path), label="字幕渲染工程（.yurika）")
        store.log(f"已导出字幕工程：{path.name}")
    design = bg.get("pending_design") or bg.get("design")
    # on / off vocal 与 Hi-Res 混流只复制母版的视频流再换音轨（见 versions.py）：母版过期
    # 的时候它们会静默沿用旧画面，所以先确认母版是当前时间轴渲出来的，不然先重渲成品。
    from . import tracks as _tracks

    stale_master = not clip and any(k in kinds for k in ("onoff", "hires")) and _tracks.master_stale(store, st)
    if stale_master:
        store.log("时间轴在上次成品导出之后有改动：先重新渲染成品 MP4，再生成依赖它的版本"
                  if _tracks.master_mp4(store, st) else "还没有成品 MP4：先渲染成品，再生成依赖它的版本")
    if design and ("mv" in kinds or (("mp4" in kinds or "hires" in kinds or stale_master) and bg.get("pending_design"))):
        from . import mv

        if clip and not start:
            clip_bg = mv.render_video(store, kind=design, seconds=clip + 1)
            bg = {"kind": "video", "path": str(clip_bg), "design": design}
        elif bg.get("pending_design"):
            mv.render_video(store, kind=design)
            st = store.load()
            bg = background_spec(store, st)
    if "mp4" in kinds or (clip and "hires" in kinds):
        out = out_dir / (f"{name}{preview_suffix}.mp4" if clip else f"{name}.mp4")
        _export_mp4(store, st, out, track, extras, style, bg, w, h, fps, clip=clip, start=start)
    elif stale_master:
        store.set_status("时间轴有改动，正在重新渲染成品 MP4", "working")
        _export_mp4(store, st, out_dir / f"{name}.mp4", track, extras, style, bg, w, h, fps)
    if "alpha" in kinds:
        out = out_dir / (f"{name} (透明字幕){preview_suffix}.mov" if clip else f"{name} (透明字幕).mov")
        _guarded(store, "alpha", "透明字幕层（ProRes 4444 MOV）",
                 lambda: _export_alpha(store, st, out, track, extras, style, w, h, fps, clip=clip, start=start))
    if clip:
        if "hires" in kinds:
            from . import hires
            clip_master = out_dir / f"{name}{preview_suffix}.mp4"
            hires.cmd_hires(store, video=str(clip_master), clip_start=start, clip_duration=clip)
        return 0
    if "onoff" in kinds:
        from . import versions

        _guarded(store, "onoff", "on / off vocal 双版本", lambda: versions.cmd_versions(store))
    if "mv" in kinds and bg.get("design"):
        from . import mv, versions

        mv_out = out_dir / (f"{name} (混剪).mp4" if bg["design"] == "montage" else f"{name} (MV).mp4")
        shutil.copy2(bg["path"], mv_out)
        label = f"{mv.KIND_LABEL[bg['design']]}（无字幕版）"
        _guarded(store, "mv", label, lambda: versions.cmd_versions(store, video=str(mv_out), kind="mv"))
    if "hires" in kinds:
        from . import hires

        try:
            hires.cmd_hires(store)
        except BaseException as exc:
            _record_export(store, "hires", state="error", label="Hi-Res 混流（MKV）", path="", error=str(exc))
            store.set_status(f"Hi-Res 混流失败：{exc}", "error")
            raise
    if "cover" in kinds or (st["options"].get("cover") is not False and
                            set(kinds).intersection({"mp4", "onoff", "alpha", "mv", "hires"})):
        _export_cover(store, st, bg)
    return 0


def _guarded(store: JobStore, kind: str, label: str, fn) -> None:
    try:
        fn()
    except BaseException as exc:
        _record_export(store, kind, state="error", label=label, path="", error=str(exc))
        store.set_status(f"{label}失败：{exc}", "error")
        raise


def _background_source(bg: dict):
    from krok_helper.subtitle_render.domain.background import BackgroundSource

    if bg["kind"] == "video":
        return BackgroundSource(kind="video", path=Path(bg["path"]),
                                video_offset_ms=int(round(float(bg.get("offset") or 0.0) * 1000)))
    if bg["kind"] == "image":
        return BackgroundSource(kind="image", path=Path(bg["path"]), image_fit="cover")
    return BackgroundSource(kind="solid", color=bg.get("color") or "#000000")


def _save_yurika(store, st, path: Path, sug: Path, track, extras, style, bg, w, h, fps) -> Path:
    from krok_helper.subtitle_render.project.session import SubtitleProjectDocument
    from krok_helper.subtitle_render.project.store import project_output_payload, save_render_project
    from krok_helper.subtitle_render.settings.screen import ScreenSettings, screen_settings_to_dict

    source = _background_source(bg)
    audio = None
    if bg["kind"] != "video" or bg.get("external") or st["media"].get("hires"):  # Lin-K Lyrics: a video background only plays its own audio track
        from .analysis import timing_audio

        audio = timing_audio(store, st) if st["media"].get("audio") else None
    roles = sorted({c.role_label for line in track.lines for c in line.chars if getattr(c, "role_label", None)})
    from krok_helper.subtitle_render.project.session import ExtraSubtitleSource
    advanced = st["options"].get("studio") or {}
    kra = Path(advanced["kra"]) if advanced.get("kra") else None
    only_kra = kra and (advanced.get("kra_mode") == "primary" or not sug.is_file())
    axes = []
    if not only_kra:
        from krok_helper.subtitle_render.sources.sug import load_sug_axis_tracks
        axes = load_sug_axis_tracks(str(sug))
    secondary = []
    for index, extra in enumerate(extras, 1):
        axis = axes[index] if index < len(axes) else None
        path_ref = sug if axis else kra
        secondary.append(ExtraSubtitleSource(getattr(axis, "name", None) or f"字幕轨 {index+1}",
                                             path_ref.resolve(), extra, getattr(axis, "singer_ids", None)))
    doc = SubtitleProjectDocument(
        timing_track=track, subtitle_path=(kra if only_kra else sug).resolve(), extra_sources=secondary,
        subtitle_axis_singer_ids=axes[0].singer_ids if axes and axes[0].is_split else None,
        video_path=Path(bg["path"]) if bg["kind"] == "video" else None,
        background_source=source, audio_path=audio, style=style, role_names=roles)
    preset = "hdtv_1080" if (w, h) == (1920, 1080) else "custom"
    fps = max(fps, 1)
    data = doc.to_project_data(
        screen=screen_settings_to_dict(ScreenSettings(preset_key=preset, width=w, height=h, fps=fps)),
        selected_scheme_key="global",
        output=project_output_payload(encoder_mode=_encoder(st), codec=_codec(st), crf=18, preset="medium",
                                      output_path=str(path.with_suffix(".mp4"))),
    )
    save_render_project(path, data)
    return path


def _encoder(st: dict) -> str:
    """User choice, else the acceleration profile's hardware encoder (NVENC / QSV /
    AMF); the renderer falls back to libx264 if the hardware encoder fails."""
    from . import accel

    return (st.get("options") or {}).get("encoder") or accel.profile().get("encoder") or "cpu"


def _codec(st: dict) -> str:
    """Video codec for the MP4 export: ``h264`` (default) or ``hevc``."""
    from . import accel

    value = (st.get("options") or {}).get("codec") or accel.profile().get("codec") or "h264"
    return "hevc" if str(value).lower() == "hevc" else "h264"


def _render_workers() -> int:
    """Renderer processes: ``render_workers`` setting, else a conservative half of
    the cores (max 4) so exporting never saturates the machine."""
    from . import accel

    value = accel.profile().get("render_workers")
    if value:
        return max(1, int(value))
    return max(1, min(4, (os.cpu_count() or 2) // 2))


def _export_backend(store, st):
    from krok_helper.subtitle_render.native.skia_process import resolve_skia_renderer_path
    resolve_skia_renderer_path()
    gpu = (st["options"].get("studio") or {}).get("backend") == "skia"
    store.update(lambda job: job.setdefault("render", {}).update(backend_status="Skia GPU" if gpu else "Skia CPU"))
    return {"gpu_export_enabled": gpu}


def _export_alpha(store, st, out: Path, track, extras, style, w, h, fps, *, clip: float | None = None, start: float = 0.0) -> Path:
    """Subtitles alone with an alpha channel (ProRes 4444 MOV + PCM audio) for
    compositing in an editor (PR / AE / DaVinci)."""
    from krok_helper.subtitle_render.engine.export.render_job import OUTPUT_FORMAT_MOV_TRANSPARENT, RenderJob
    from krok_helper.subtitle_render.engine.renderer import render_subtitle_video

    from .analysis import timing_audio

    duration = float(st["media"].get("source", {}).get("duration") or 0)
    audio = timing_audio(store, st) if st["media"].get("audio") else None
    from . import tracks

    if audio is not None and tracks.cast_delay_ms(st):
        audio = tracks.delayed_audio(store, audio, tracks.cast_delay_ms(st))
    job = RenderJob(
        track=track, style=style, background_video_path=None, background_source=None, audio_path=audio,
        output_path=out, width=w, height=h, fps=fps, duration_ms=int(duration * 1000),
        include_audio=audio is not None, output_format=OUTPUT_FORMAT_MOV_TRANSPARENT,
        extra_tracks=tuple(extras), **_export_backend(store, st),
        export_start_ms=round(start * 1000), export_end_ms=round((start + clip) * 1000) if clip else None,
        render_workers=_render_workers(),
    )
    label = "透明字幕层（ProRes 4444 MOV）"
    t0, last = time.time(), [0.0]
    _record_export(store, "alpha", state="running", progress=0.0, path=store.rel(out), label=label)
    store.set_status("正在渲染透明字幕层", "working")

    def on_progress(done: int, total: int) -> None:
        now = time.time()
        if now - last[0] < 1.0 and done < total:
            return
        last[0] = now
        frac = done / max(1, total)
        eta = (now - t0) / max(1e-3, frac) - (now - t0) if frac > 0.02 else None
        _record_export(store, "alpha", state="running", progress=round(frac, 4), path=store.rel(out), label=label,
                       eta=None if eta is None else round(eta), frames=f"{done}/{total}")

    render_subtitle_video(job, logger=lambda m: backend_message(store, "渲染：" + str(m)), on_progress=on_progress)
    _record_export(store, "alpha", state="done", progress=1.0, path=store.rel(out), label=label,
                   size=out.stat().st_size if out.exists() else 0, seconds=round(time.time() - t0),
                   notes=["带透明通道，导入 PR / AE / 达芬奇等剪辑软件叠加使用；普通播放器可能显示为黑底",
                          "ProRes 4444 体积较大（整首歌通常数 GB）"])
    store.set_status(f"透明字幕层已导出（用时 {time.time() - t0:.0f} 秒）", "done")
    return out


def _export_mp4(store, st, out: Path, track, extras, style, bg, w, h, fps, *, clip: float | None = None, start: float = 0.0) -> Path:
    from krok_helper.subtitle_render.engine.export.render_job import RenderJob
    from krok_helper.subtitle_render.engine.renderer import render_subtitle_video

    duration = float(st["media"].get("source", {}).get("duration") or 0)
    if bg.get("design"):
        from . import media

        duration = max(duration, media.probe(bg["path"])["duration"])
    from . import tracks
    from .analysis import timing_audio

    delay = tracks.cast_delay_ms(st)
    audio = None
    post_audio = None  # muxed in after the render (stream copy of the video)
    if bg["kind"] != "video":
        audio = timing_audio(store, st)
        if delay:  # 投屏延迟: the sound comes `delay` ms after the picture
            audio = tracks.delayed_audio(store, audio, delay)
    elif bg.get("external") or delay or st["media"].get("hires"):
        # the engine only plays a video background's own track: render with it, then put the song
        # audio (external MV: picture only / Hi-Res source / 投屏延迟) in with a remux
        post_audio = tracks.delayed_audio(store, timing_audio(store, st), delay)
    job = RenderJob(
        track=track, style=style,
        background_video_path=Path(bg["path"]) if bg["kind"] == "video" else None,
        background_source=_background_source(bg), audio_path=audio,
        output_path=out, width=w, height=h, fps=fps, duration_ms=int(duration * 1000),
        include_audio=True, encoder_mode=_encoder(st), codec=_codec(st), crf=18, preset="medium",
        extra_tracks=tuple(extras), **_export_backend(store, st),
        export_start_ms=round(start * 1000), export_end_ms=round((start + clip) * 1000) if clip else None,
        render_workers=_render_workers(),
    )
    kind, label = ("preview", "试看片段") if clip else ("mp4", "成品 MP4")
    preview_jpg = store.path("render", "export_preview.jpg")
    visual_stamp = tracks.visual_stamp(store, st)
    stamp = tracks.sug_stamp(store)  # 这一版画面是从哪一版时间轴渲出来的
    t0 = time.time()
    last = [0.0]
    _record_export(store, kind, state="running", progress=0.0, path=store.rel(out), label=label,
                   preview="render/export_preview.jpg", sug_stamp=stamp, visual_stamp=visual_stamp)
    store.set_status("正在渲染成品 MP4", "working")

    def on_progress(done: int, total: int) -> None:
        now = time.time()
        if now - last[0] < 1.0 and done < total:
            return
        last[0] = now
        frac = done / max(1, total)
        eta = (now - t0) / max(1e-3, frac) - (now - t0) if frac > 0.02 else None
        _record_export(store, kind, state="running", progress=round(frac, 4), path=store.rel(out),
                       label=label, eta=None if eta is None else round(eta), preview="render/export_preview.jpg",
                       frames=f"{done}/{total}", sug_stamp=stamp, visual_stamp=visual_stamp)

    try:
        render_subtitle_video(job, logger=lambda m: backend_message(store, "渲染：" + str(m)), on_progress=on_progress,
                              preview_image_path=preview_jpg, preview_width=640)
    except Exception as exc:
        _record_export(store, kind, state="error", path=store.rel(out), label=label, error=str(exc))
        store.set_status(f"MP4 导出失败：{exc}", "error")
        raise
    if post_audio is not None:
        from .versions import remux_audio

        store.set_status("正在写入歌曲音轨", "working")
        tmp = out.with_name(out.stem + ".part.mp4")
        from krok_helper.subtitle_render.engine.export.export_range import resolve_export_range
        span = resolve_export_range(round(duration * 1000), fps, round(start * 1000), round((start + clip) * 1000) if clip else None)
        remux_audio(out, Path(post_audio), tmp, start=span.start_seconds, duration=span.duration_seconds)
        os.replace(tmp, out)
    size = out.stat().st_size if out.exists() else 0
    _record_export(store, kind, state="done", progress=1.0, path=store.rel(out), label=label,
                   size=size, seconds=round(time.time() - t0), sug_stamp=stamp, visual_stamp=visual_stamp,
                   clip_start=start if clip else None, clip_end=start + clip if clip else None, revision=time.time_ns())
    store.set_status(f"成品 MP4 已导出（用时 {time.time() - t0:.0f} 秒）", "done")
    return out
