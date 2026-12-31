"""Job-level access to upstream subtitle styles, layouts and additional KRA tracks."""

from __future__ import annotations

import hashlib
import math
from dataclasses import replace
from pathlib import Path

from .jobstore import read_json, write_json
from .paths import ensure_repo_on_path, km_home

SCANLINES = {"band": "高亮带", "flame": "烈焰棒", "bubble": "水泡", "guiding_star": "引路星", "image": "自定义图片"}


def layout_library():
    from krok_helper.subtitle_render.domain.models import lyrics_layout_to_dict
    from krok_helper.subtitle_render.settings.layout_presets import factory_layout_definitions

    layouts = {p.layout_id: lyrics_layout_to_dict(p) for p in factory_layout_definitions()}
    for path in (km_home() / "layouts").glob("*.json"):
        item = read_json(path)
        if item:
            layouts[item["name"]] = item
    return layouts


def catalog():
    ensure_repo_on_path()
    from . import styles
    from krok_helper.subtitle_render.domain.band_presets import BAND_PRESETS
    from krok_helper.subtitle_render.domain.effect_catalog import ENTRY_ANIMATION_OPTIONS, EXIT_ANIMATION_OPTIONS
    from krok_helper.subtitle_render.domain.timing import POST_FILTER_LABELS
    from krok_helper.subtitle_render.domain.paint import MATERIAL_KIND_LABELS

    return {
        "bands": {band.preset_id: band.label for band in BAND_PRESETS if band.path.is_file()},
        "scanlines": SCANLINES,
        "entry": {key: name for name, key in ENTRY_ANIMATION_OPTIONS},
        "exit": {key: name for name, key in EXIT_ANIMATION_OPTIONS},
        "effects": {e["id"]: e["name"] for e in styles.EFFECTS},
        "templates": {t["id"]: t["name"] for t in styles.TEMPLATES},
        "materials": MATERIAL_KIND_LABELS,
        "filters": POST_FILTER_LABELS,
        "layouts": {key: value["name"] for key, value in layout_library().items()},
    }


def apply(store, patch):
    ensure_repo_on_path()
    from . import analysis, mv, render
    from krok_helper.subtitle_render.domain.models import lyrics_layout_to_dict
    from krok_helper.subtitle_render.n3.template_import import load_n3_font_template
    from krok_helper.subtitle_render.domain.models import subtitle_style_scheme_to_dict
    from krok_helper.subtitle_render.sources.line_groups import (
        detect_source_line_groups,
        source_line_group_to_dict,
    )

    render.qt_app()
    st = store.load()
    old = st["options"].get("studio", {})
    values = dict(old)
    choices = catalog()
    for key, allowed in (
        ("band", choices["bands"]),
        ("material", choices["materials"]),
        ("filter", choices["filters"]),
        ("backend", ["raster", "skia", "qt"]),
        ("blend", ["normal", "screen", "add"]),
        ("decoration", ["shadow", "glow", "both"]),
        ("kra_mode", ["overlay", "primary"]),
        ("group", ["single", "split"]),
        ("scanline", SCANLINES),
        ("entry", choices["entry"]),
        ("exit", choices["exit"]),
    ):
        if key in patch:
            value = patch[key]
            if key != "backend" and (value in ("", None) or (value == "none" and key not in ("entry", "exit"))):
                values.pop(key, None)
            elif value in allowed:
                values[key] = value
            else:
                raise ValueError(f"{key} 参数无效：{value}")
    for key in ("romaji", "dynamic_notes", "static_notes", "countdown"):
        if key in patch:
            values[key] = bool(patch[key])
    for key, low, high in (
        ("feather", 0, 120),
        ("shadow_blur", 0, 128),
        ("material_speed", 0, 200),
        ("material_scale", 10, 400),
    ):
        if key in patch:
            value = int(patch[key])
            if not low <= value <= high:
                raise ValueError(f"{key} 范围为 {low}–{high}")
            values[key] = value
    if "lamp_count" in patch:
        count = int(patch["lamp_count"])
        if not 1 <= count <= 16:
            raise ValueError("指示灯数量须为 1–16")
        values["lamp_count"] = count
    if "bpm" in patch:
        raw = patch["bpm"]
        if str(raw).lower() == "auto":
            features = mv.features(
                analysis.timing_audio(store, st), cache=store.path("render", "mv_features.npz")
            )
            raw = mv.beat_grid(features)["bpm"]
        bpm = float(raw)
        if not math.isfinite(bpm) or not 10 <= bpm <= 600:
            raise ValueError("BPM 须为 10–600")
        values["bpm"] = bpm
    if "bpm_scale" in patch:
        scale = float(patch["bpm_scale"])
        if scale not in (0.5, 1, 2):
            raise ValueError("BPM 倍率须为 0.5、1 或 2")
        values["bpm_scale"] = scale
    if values.get("countdown") and not 10 <= values.get("bpm", 120) * values.get("bpm_scale", 1) <= 600:
        raise ValueError("倍率调整后 BPM 须为 10–600")
    for key in ("tpl", "scanline_image", "kra"):
        if key not in patch:
            continue
        if not patch[key]:
            values.pop(key, None)
            if key == "tpl":
                values.pop("font_scheme", None)
            continue
        path = Path(patch[key]).expanduser().resolve(strict=True)
        if key == "tpl":
            item = load_n3_font_template(path, target_height=1080)
            values["font_scheme"] = subtitle_style_scheme_to_dict(item.preset.scheme)
        if key == "kra" and path.suffix.lower() != ".kra":
            raise ValueError("请选择 .kra 字幕源")
        values[key] = str(path)
    if values.get("kra") and not store.abs("timing/project.sug").exists():
        values["kra_mode"] = "primary"
    if values.get("kra") and ("kra" in patch or "group" in patch):
        track = load_kra(Path(values["kra"]))
        groups = detect_source_line_groups(track)
        values["groups"] = (
            [source_line_group_to_dict(g) for g in groups] if values.get("group") == "split" else []
        )
        values["kra_group_count"] = len(groups) or 1
    if values.get("scanline") == "image" and not values.get("scanline_image"):
        raise ValueError("图片扫字线需要图片路径")
    if "layout" in patch:
        key = patch["layout"]
        if key:
            values["layout_data"] = layout_library()[key]
        else:
            values.pop("layout_data", None)
        values["layout"] = key
    if (
        values.get("material")
        or values.get("filter")
        or values.get("feather")
        or values.get("shadow_blur")
        or values.get("decoration") == "both"
        or values.get("blend", "normal") != "normal"
    ):
        values.setdefault("backend", "skia")
    if "save_layout" in patch:
        name = str(patch["save_layout"]).strip()
        if not name or name in choices["layouts"]:
            raise ValueError("请使用新的布局名称")
        test_state = {**st, "options": {**st["options"], "studio": values}}
        layout = render.build_style(test_state, 1080).default_layout
        data = lyrics_layout_to_dict(replace(layout, name=name))
        file = km_home() / "layouts" / (hashlib.sha256(name.encode()).hexdigest() + ".json")
        write_json(file, data)
    imported = None
    if values.get("kra") and not store.abs("timing/project.sug").exists():
        from . import sugbridge

        path = store.abs("timing/project.sug")
        project = kra_sug(
            values, path, st.get("song") or {}, (st.get("media", {}).get("source") or {}).get("path")
        )
        view = sugbridge.project_view(project)
        write_json(store.path("timing", "timed.json"), view)
        imported = (view, project)

    def persist(job):
        if imported:
            view, project = imported
            job.update(stage=3)
            job.setdefault("timing", {}).update(sug="timing/project.sug", view="timing/timed.json")
            job["song"].update(
                title=project.metadata.title,
                artist=project.metadata.artist,
                singers=[{"id": s.id, "name": s.name, "color": s.color} for s in project.singers],
            )
            job["lyrics"]["lines"] = [
                {"text": row["text"], "include": True, "ruby": [], "singer": row.get("singer")}
                for row in view["lines"]
            ]
        opts = job["options"]
        opts["studio"] = values
        for key in ("asr_model", "align_model"):
            if key in patch:
                opts[key] = str(patch[key]).strip()
        if "effect" in patch:
            from . import styles

            if patch["effect"] not in {item["id"] for item in styles.EFFECTS}:
                raise ValueError("未知字幕效果")
            opts["effect"] = patch["effect"]

    store.update(persist)
    render.write_web_style(store)
    return values


def apply_layout_font(style, values):
    from krok_helper.subtitle_render.domain.models import (
        lyrics_layout_from_dict,
        subtitle_style_scheme_from_dict,
    )
    from krok_helper.subtitle_render.engine.style.style_semantics import style_scheme_changes

    if values.get("layout_data"):
        style = style.with_default_layout(lyrics_layout_from_dict(values["layout_data"]))
    if values.get("font_scheme"):
        scheme = subtitle_style_scheme_from_dict(values["font_scheme"])
        style = replace(style, **style_scheme_changes(scheme))
    return style


def decorate(style, values, *, preserve_roles=False):
    from krok_helper.subtitle_render.domain.band_presets import band_preset
    from krok_helper.subtitle_render.domain.models import PostFilterEntry, resolve_lit_bpm_timing

    changes = {}
    for phase in ("entry", "exit"):
        if phase in values:
            changes[phase + "_anim"] = values[phase]
    band = band_preset(values.get("band", ""))
    if band:
        changes.update(
            line_band_enabled=True,
            line_band_image=band.image_spec,
            line_band_include_ruby=band.include_ruby,
            line_band_mid_mode=band.default_mid_mode or style.line_band_mid_mode,
            line_band_fill_mode=band.default_fill_mode,
            line_band_opacity_pct=band.default_opacity_pct,
            line_band_tint=band.default_tint,
            line_band_tint_strength_pct=band.default_tint_strength_pct,
            line_band_line_color=band.default_line_color,
            line_band_clef_color=band.default_clef_color,
            line_band_dynamic_notes_enabled=values.get("dynamic_notes", True),
            line_band_static_notes_enabled=values.get("static_notes", True),
        )
        for key in (
            "cap_left_px",
            "cap_right_px",
            "pad_top_px",
            "pad_bottom_px",
            "pad_left_px",
            "pad_right_px",
        ):
            changes["line_band_" + key] = getattr(band, key)
    if "romaji" in values:
        changes["lower_ruby_enabled"] = values["romaji"]
    if values.get("scanline"):
        changes.update(
            scanline_enabled=True,
            scanline_shape=values["scanline"],
            scanline_image_path=values.get("scanline_image", ""),
        )
    for option, field in (
        ("feather", "wipe_feather_px"),
        ("blend", "scanline_blend_mode"),
        ("shadow_blur", "shadow_blur_px"),
    ):
        if option in values:
            changes[field] = values[option]
    if values.get("decoration"):
        changes.update(decoration_kind=values["decoration"], decoration_kind_before=values["decoration"])
    if values.get("filter"):
        changes.update(post_filter_enabled=True, post_filters=(PostFilterEntry(kind=values["filter"]),))
    if values.get("countdown"):
        changes.update(
            lit_enabled=True,
            lit_bpm_enabled=True,
            lit_number=values.get("lamp_count", 4),
            lit_bpm=float(values.get("bpm", 120)) * values.get("bpm_scale", 1),
        )
    if values.get("material"):

        def material(owner):
            colors = owner.karaoke_colors
            if colors is None:
                return owner
            # A material replaces the fill shader. Preserve hard singer bands on harmony.
            if colors.after.text.mode == "split_vertical":
                return owner
            after = replace(
                colors.after,
                text=replace(
                    colors.after.text,
                    mode="material",
                    material_kind=values["material"],
                    material_speed_pct=values.get("material_speed", 40),
                    material_scale_pct=values.get("material_scale", 100),
                ),
            )
            return replace(owner, karaoke_colors=replace(colors, after=after))

        style = material(style)
        if not preserve_roles:  # A material would erase the singer gradients during the wipe.
            changes["custom_style_schemes"] = {
                key: material(role) for key, role in style.custom_style_schemes.items()
            }
    return resolve_lit_bpm_timing(replace(style, **changes))


def kra_text(path):
    from strange_uta_game.backend.infrastructure.parsers.encoding import decode_lyric_bytes

    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
        if chr(0) not in text:
            return text
    except UnicodeDecodeError:
        pass
    return decode_lyric_bytes(raw)[0]


def load_kra(path):
    from strange_uta_game.backend.infrastructure.parsers.lyric_parser import NicokaraParser
    from krok_helper.subtitle_render.sources.subtitles import timing_track_from_nicokara_text
    from krok_helper.subtitle_render.sources.kra import load_kra_timing_track

    text = kra_text(path)
    if NicokaraParser.is_nicokara_format(text):
        return timing_track_from_nicokara_text(text, base_dir=path.parent)
    return load_kra_timing_track(path)


def kra_tracks(values):
    from krok_helper.subtitle_render.sources.line_groups import (
        source_line_group_from_dict,
        select_source_line_group,
    )

    if not values.get("kra"):
        return []
    original = load_kra(Path(values["kra"]))
    return [
        select_source_line_group(original, source_line_group_from_dict(group))
        for group in values.get("groups", [])
    ] or [original]


def kra_sug(values, path, song, media_path):
    """Provide an editable SUG companion to the native KRA rendering source."""
    from . import sugbridge
    from strange_uta_game.backend.domain import Project
    from strange_uta_game.backend.infrastructure.persistence.sug_io import SugProjectParser
    from strange_uta_game.frontend.editor.timing.lyric_loader import parse_lyric_content

    sugbridge.setup()
    source = Path(values["kra"])
    text = kra_text(source)
    project = Project()
    sentences, _, singers, _ = parse_lyric_content(
        text,
        project.singers[0].id,
        list(project.singers),
        software_compensation_ms=0,
        user_dict=[],
        skip_settings_sync=True,
    )
    project.sentences = sentences
    for singer in singers:
        project.add_singer(singer)
    meta = load_kra(source).meta
    project.metadata.title = meta.title or song.get("title") or ""
    project.metadata.artist = meta.artist or song.get("artist") or ""
    tags = {
        "title": project.metadata.title,
        "artist": project.metadata.artist,
        "custom": list(meta.custom),
        "offset": str(meta.offset_ms),
        "head_offset": str(meta.head_offset_ms),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    SugProjectParser.save(project, str(path), nicokara_tags=tags, media_path=media_path)
    return project
