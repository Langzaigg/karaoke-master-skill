"""Built-in subtitle templates / effects mapped onto the subtitle_render ``Style``.

The catalog combines the upstream factory appearance with skill presets.
Every template only touches appearance fields; layout stays the engine's
N3-like two line default. Fonts are resolved against the installed font list
with fallbacks, so templates work on machines without the first choice.
"""

from __future__ import annotations

import colorsys
import re
from dataclasses import replace
from typing import Any

FONT_FALLBACK = ["UD デジタル 教科書体 N-B", "BIZ UDPGothic", "Yu Gothic UI", "Meiryo", "Noto Sans JP", "MS Gothic"]

NEW_PROJECT_STYLE = {"template": "moonlight", "effect": "starlight", "singer_tints": True}

TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "classic",
        "name": "经典卡拉OK",
        "desc": "白字深蓝描边，唱过变为亮蓝——最常见的 NicoKara 风格",
        "fonts": ["UD デジタル 教科書体 N-B", "BIZ UDPGothic", "Meiryo"],
        "weight": 700, "size": 96, "spacing": 4,
        "before": {"text": "#FFFFFF", "stroke": "#14204A", "stroke2": "#FFFFFF", "shadow": "#000000"},
        "after": {"text": "#2F6BFF", "stroke": "#FFFFFF", "stroke2": "#14204A", "shadow": "#000000"},
        "stroke": 12, "stroke2": 4, "stroke2_on": True, "decoration": "shadow", "shadow_offset": 4,
    },
    {
        "id": "moonlight",
        "name": "月光圆体",
        "desc": "白字彩边随演唱翻转为彩字白边，合唱按角色柔和拼色",
        "fonts": ["FOT-Seurat ProN B", "FOT-Seurat Pro B", "FOT-UDMarugo_Large Pr6N B", "Meiryo"],
        "weight": 400, "size": 88, "spacing": 3,
        "before": {"text": "#FFFFFF", "stroke": "#7666A7", "stroke2": "#28243F", "shadow": "#18162C"},
        "after": {"text": ["#8875B4", "#625893"], "stroke": "#FFFFFF", "stroke2": "#28243F", "shadow": "#18162C"},
        "stroke": 10, "stroke2": 4, "stroke2_on": True, "decoration": "shadow", "shadow_offset": 2,
        "singer_tints": True, "recommended": True,
    },
    {
        "id": "link_v5",
        "name": "Lin-K 蓝粉教科书体",
        "desc": "上游 v5 默认外观，浅蓝渐变走成粉色，注音跟随字号",
        "fonts": ["UD デジタル 教科書体 NK-B", "Noto Sans JP", "Yu Gothic", "Meiryo"],
        "weight": 700, "size": 100, "spacing": 0, "singer_tints": True,
        "before": {"text": ["#FFFFFF", "#A3BEFF"], "stroke": "#24398C", "stroke2": "#FFFFFF", "shadow": "#101830"},
        "after": {"text": ["#FF7A99", "#F02E63"], "stroke": "#A81543", "stroke2": "#FFFFFF", "shadow": "#101830"},
        "stroke": 12, "stroke2": 4, "stroke2_on": True, "decoration": "shadow", "shadow_offset": 4,
    },
    {
        "id": "tactic",
        "name": "TACTIC 蓝白发光",
        "desc": "N3 TACTIC 同款：细描边 + 三档柔光，唱过转为发光蓝",
        "fonts": ["Meiryo", "Yu Gothic UI", "Noto Sans JP"],
        "weight": 700, "size": 92, "spacing": 7,
        "before": {"text": "#FFFFFF", "stroke": "#122348", "stroke2": "#FFFFFF", "shadow": "#FFFFFF"},
        "after": {"text": "#3E8DFF", "stroke": "#122348", "stroke2": "#FFFFFF", "shadow": "#2B72FF"},
        "stroke": 5, "stroke2": 0, "stroke2_on": False, "decoration": "glow", "glow": 12, "glow_level": 1,
    },
    {
        "id": "sakura",
        "name": "樱色偶像",
        "desc": "圆体 + 粉色渐变，白色双描边，适合偶像 / 女声组合",
        "fonts": ["FOT-UDMarugo_Large Pr6N DB", "UD デジタル 教科書体 N-B", "Meiryo"],
        "weight": 700, "size": 94, "spacing": 3,
        "before": {"text": "#FFFFFF", "stroke": "#B03A72", "stroke2": "#FFFFFF", "shadow": "#5A1A3A"},
        "after": {"text": ["#FF4FA0", "#FFC2E0"], "stroke": "#FFFFFF", "stroke2": "#D23C82", "shadow": "#FF8AC4"},
        "stroke": 10, "stroke2": 5, "stroke2_on": True, "decoration": "glow", "glow": 10, "glow_level": 0,
    },
    {
        "id": "neon",
        "name": "霓虹夜",
        "desc": "粗黑体，冷色霓虹辉光，适合电子 / 摇滚 / 夜景素材",
        "fonts": ["Source Han Sans JP Heavy", "Source Han Sans Heavy", "Noto Sans JP", "Meiryo"],
        "weight": 800, "size": 92, "spacing": 2,
        "before": {"text": "#EAF6FF", "stroke": "#0B1530", "stroke2": "#3BE7FF", "shadow": "#3BE7FF"},
        "after": {"text": "#6CF7FF", "stroke": "#0B1530", "stroke2": "#FF4FD8", "shadow": "#00D5FF"},
        "stroke": 9, "stroke2": 3, "stroke2_on": True, "decoration": "glow", "glow": 10, "glow_level": 1,
    },
    {
        "id": "mincho",
        "name": "明朝·抒情",
        "desc": "宋 / 明朝体，金色渐变与柔和阴影，适合抒情 / 叙事曲",
        "fonts": ["Source Han Serif JP Bold", "Yu Mincho Demibold", "Yu Mincho", "BIZ UDPMincho", "MS Mincho"],
        "weight": 700, "size": 92, "spacing": 6,
        "before": {"text": "#FFFDF6", "stroke": "#2A1B05", "stroke2": "#FFFFFF", "shadow": "#000000"},
        "after": {"text": ["#FFE69A", "#E39A2E"], "stroke": "#2A1B05", "stroke2": "#FFF2C8", "shadow": "#7A4A00"},
        "stroke": 7, "stroke2": 0, "stroke2_on": False, "decoration": "shadow", "shadow_offset": 5,
    },
    {
        "id": "anime_op",
        "name": "动画 OP 风",
        "desc": "超粗黑体，黄橙渐变 + 黑白双层描边，冲击力强",
        "fonts": ["Source Han Sans JP Heavy", "FOT-UDKakugo_Large Pr6N E", "Noto Sans JP", "Meiryo"],
        "weight": 900, "size": 100, "spacing": 0,
        "before": {"text": "#FFFFFF", "stroke": "#000000", "stroke2": "#FFFFFF", "shadow": "#000000"},
        "after": {"text": ["#FFF35C", "#FF7A1A"], "stroke": "#000000", "stroke2": "#FFFFFF", "shadow": "#000000"},
        "stroke": 14, "stroke2": 6, "stroke2_on": True, "decoration": "shadow", "shadow_offset": 6,
    },
    {
        "id": "minimal",
        "name": "简洁白",
        "desc": "无粗描边的细字，唱前半透明灰，唱过纯白发光，适合 MV 风素材",
        "fonts": ["Noto Sans JP", "Yu Gothic UI", "Meiryo"],
        "weight": 600, "size": 84, "spacing": 4,
        "before": {"text": "#AEB6C8", "stroke": "#1A1D26", "stroke2": "#FFFFFF", "shadow": "#000000"},
        "after": {"text": "#FFFFFF", "stroke": "#1A1D26", "stroke2": "#FFFFFF", "shadow": "#FFFFFF"},
        "stroke": 3, "stroke2": 0, "stroke2_on": False, "decoration": "glow", "glow": 8, "glow_level": 0,
    },
]

EFFECTS: list[dict[str, Any]] = [
    {"id": "classic", "name": "经典淡入淡出", "desc": "整行淡入，逐字擦色，唱完淡出",
     "fields": {"entry_anim": "fade", "exit_anim": "fade", "karaoke_anim": "none", "sing_fx": "none"}},
    {"id": "starlight", "name": "星光扫字", "desc": "一束细光沿笔画扫过，金白星点随走字飘起",
     "fields": {"entry_anim": "fade", "exit_anim": "fade", "karaoke_anim": "none", "sing_fx": "twinkle",
                "scanline_enabled": True, "scanline_width_px": 13, "scanline_glow_px": 6,
                "scanline_color": "#FFFDE9", "fx_particle_count": 8, "fx_particle_size_em": 0.30,
                "fx_particle_color_mode": "color", "fx_particle_color": "#FFEB97",
                "fx_particle_color2": "#FFFFFF"}, "recommended": True},
    {"id": "utopia", "name": "Utopia 柔光擦色", "desc": "N3 Utopia：擦色边缘带柔光过渡",
     "fields": {"entry_anim": "fade", "exit_anim": "fade", "karaoke_anim": "utopia", "sing_fx": "none"}},
    {"id": "char_fade", "name": "逐字浮现", "desc": "文字逐个渐显入场，逐个渐隐退场",
     "fields": {"entry_anim": "char_fade", "exit_anim": "char_fade", "karaoke_anim": "none", "sing_fx": "none"}},
    {"id": "glow", "name": "辉光", "desc": "辉光浮现入场 / 辉光消散，唱到的字放光",
     "fields": {"entry_anim": "glow_in", "exit_anim": "glow_out", "karaoke_anim": "utopia", "sing_fx": "none"}},
    {"id": "sparkle", "name": "星光闪烁", "desc": "星光入场，演唱时字上闪烁星点",
     "fields": {"entry_anim": "sparkle", "exit_anim": "fade", "karaoke_anim": "none", "sing_fx": "twinkle"}},
    {"id": "petal", "name": "花瓣飘落", "desc": "花瓣飘入，演唱时洒落花瓣，适合抒情 / 春日",
     "fields": {"entry_anim": "petal", "exit_anim": "petal", "karaoke_anim": "none", "sing_fx": "petal",
                "fx_particle_color_mode": "sakura"}},
    {"id": "scanline", "name": "扫描光", "desc": "擦色前沿带一条发光扫描线",
     "fields": {"entry_anim": "fade", "exit_anim": "fade", "karaoke_anim": "scanline", "sing_fx": "none"}},
    {"id": "zoom_pulse", "name": "跳动放大", "desc": "唱到的字轻微放大回弹，节奏感强",
     "fields": {"entry_anim": "rise", "exit_anim": "fade", "karaoke_anim": "zoom_pulse", "sing_fx": "none"}},
    {"id": "notes", "name": "音符飘出", "desc": "音符入场，演唱时飘出音符粒子",
     "fields": {"entry_anim": "note", "exit_anim": "fade", "karaoke_anim": "none", "sing_fx": "note",
                "fx_particle_color_mode": "follow_after"}},
    {"id": "wave", "name": "波浪 + 粒子消散", "desc": "波浪上浮入场，唱完化为粒子消散",
     "fields": {"entry_anim": "wave_in", "exit_anim": "dissolve_out", "karaoke_anim": "none", "sing_fx": "none"}},
]

for effect_id, label in (("snow", "镂空雪花"), ("snow_solid", "实心雪花"), ("ripple", "涟漪"),
                         ("heart", "爱心"), ("flame", "火焰"), ("feather", "羽毛"), ("lightning", "闪电")):
    EFFECTS.append({"id": effect_id, "name": label, "desc": f"{label}入退场及唱字粒子",
                    "fields": {"entry_anim": effect_id, "exit_anim": effect_id, "sing_fx": effect_id}})
EFFECTS.append({"id": "noise", "name": "噪点溶解", "desc": "颗粒与竖纹溶解入退场",
                "fields": {"entry_anim": "noise", "exit_anim": "noise", "sing_fx": "none"}})

EFFECTS.extend([
    {"id": "guiding_star", "name": "引路星", "desc": "星光垂落入场，走字带星尾，星光回掠退场",
     "fields": {"entry_anim": "star_drop", "exit_anim": "star_return", "karaoke_anim": "none",
                "scanline_enabled": True, "scanline_shape": "guiding_star", "sing_fx": "none"}},
    {"id": "pudding", "name": "布丁弹字", "desc": "字底固定，随演唱节奏轻轻回弹",
     "fields": {"entry_anim": "fade", "exit_anim": "fade", "karaoke_anim": "pudding_sing",
                "pudding_strength_pct": 65, "sing_fx": "none"}},
])
for effect_id, label in (("moonbeam", "月光显影"), ("firefly_dance", "流萤夜舞"),
                         ("iridescent_dust", "幻彩星尘"), ("text_scramble", "乱码重组")):
    EFFECTS.append({"id": effect_id, "name": label, "desc": f"{label}入退场，正文保持逐字扫色",
                    "fields": {"entry_anim": effect_id, "exit_anim": effect_id,
                               "karaoke_anim": "none", "sing_fx": "none"}})


def template(tid: str | None, *, singer_tints: bool | None = None) -> dict:
    tpl = next((t for t in TEMPLATES if t["id"] == tid), TEMPLATES[0])
    return tpl if singer_tints is None else {**tpl, "singer_tints": singer_tints}


def effect(eid: str | None) -> dict:
    return next((e for e in EFFECTS if e["id"] == eid), EFFECTS[0])


def catalog() -> dict:
    strip = lambda d: {k: v for k, v in d.items() if k not in ("fields",)}  # noqa: E731
    return {"templates": [strip(t) for t in TEMPLATES], "effects": [strip(e) for e in EFFECTS]}


# ------------------------------------------------------------------ fonts
_FAMILIES: set[str] | None = None


def resolve_font(candidates: list[str]) -> str:
    global _FAMILIES
    if _FAMILIES is None:
        from PyQt6.QtGui import QFontDatabase

        _FAMILIES = set(QFontDatabase.families())
    for name in list(candidates) + FONT_FALLBACK:
        if name in _FAMILIES:
            return name
    return candidates[0]


# ------------------------------------------------------------------ colors
def _fill(value):
    from krok_helper.subtitle_render.domain.paint import PaintFill

    if isinstance(value, dict) and value.get("gradient"):
        stops = value["gradient"]
        return replace(_fill([stops[0][1], stops[-1][1]]), gradient_stops=stops)
    if isinstance(value, dict) and value.get("split"):  # 拼色: hard-edged bands, top to bottom
        cols = list(value["split"])
        n = len(cols)
        stops = [(round(100.0 * k / n, 3), c) for k, c in enumerate(cols)] + [(100, cols[-1])]
        return PaintFill(mode="split_vertical", color=cols[0], start_color=cols[0], end_color=cols[-1],
                         gradient_stops=[(0, cols[0]), (100, cols[-1])], split_top_color=cols[0],
                         split_bottom_color=cols[-1], split_position_pct=100.0 / n, split_stops=stops)
    if isinstance(value, (list, tuple)):
        a, b = value[0], value[-1]
        return PaintFill(mode="gradient_vertical", color=a, start_color=a, end_color=b,
                         gradient_stops=[(0, a), (100, b)], split_top_color=a, split_bottom_color=b,
                         split_stops=[(0, a), (50, b), (100, b)])
    return PaintFill(mode="solid", color=value, start_color=value, end_color=value,
                     gradient_stops=[(0, value), (100, value)], split_top_color=value,
                     split_bottom_color=value, split_stops=[(0, value), (50, value), (100, value)])


def karaoke_colors(before: dict, after: dict):
    from krok_helper.subtitle_render.domain.paint import KaraokeColors, KaraokeColorState

    def state(d):
        return KaraokeColorState(text=_fill(d["text"]), stroke=_fill(d["stroke"]),
                                 stroke2=_fill(d["stroke2"]), shadow=_fill(d["shadow"]))

    return KaraokeColors(before=state(before), after=state(after))


def _rgb(hex_color: str) -> tuple[float, float, float]:
    h = hex_color.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]


def _hex(rgb) -> str:
    return "#" + "".join(f"{max(0, min(255, round(c * 255))):02X}" for c in rgb)


def shade(hex_color: str, light: float = 0.0, sat: float = 1.0) -> str:
    r, g, b = _rgb(hex_color)
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    l = max(0.0, min(1.0, l + light))
    s = max(0.0, min(1.0, s * sat))
    return _hex(colorsys.hls_to_rgb(h, l, s))


# ------------------------------------------------------------------ build
def apply_template(style, tpl: dict):
    font = resolve_font(tpl["fonts"])
    if tpl["id"] == "link_v5":
        from krok_helper.subtitle_render.settings.factory_style import with_factory_appearance
        return replace(with_factory_appearance(style), font_family=font, font_family_latin=font)
    fields = dict(
        font_family=font,
        font_family_latin=font,
        font_weight=tpl.get("weight", 700),
        font_size_px=tpl.get("size", 96),
        letter_spacing_px=tpl.get("spacing", 0),
        stroke_width_px=tpl.get("stroke", 10),
        stroke2_enabled=bool(tpl.get("stroke2_on")),
        stroke2_width_px=tpl.get("stroke2", 0),
        decoration_kind=tpl.get("decoration", "shadow"),
        karaoke_colors=karaoke_colors(tpl["before"], tpl["after"]),
        base_color=tpl["before"]["text"],
        fill_color=tpl["after"]["text"] if isinstance(tpl["after"]["text"], str) else tpl["after"]["text"][0],
        stroke_color=tpl["before"]["stroke"],
        ruby_font_size_px=int(tpl.get("size", 96) * 0.45),
        ruby_stroke_width_px=max(2, int(tpl.get("stroke", 10) * 0.6)),
        ruby_stroke2_enabled=bool(tpl.get("stroke2_on")),
        ruby_stroke2_width_px=max(0, int(tpl.get("stroke2", 0) * 0.6)),
        ruby_colors_follow_main=True,
    )
    if tpl.get("decoration") == "glow":
        g = tpl.get("glow", 10)
        fields.update(glow_radius_px=g, glow_before_radius_px=g, glow_after_radius_px=g,
                      glow_concentration_level=tpl.get("glow_level", 0))
    else:
        off = tpl.get("shadow_offset", 4)
        fields.update(shadow_offset_x=off, shadow_offset_y=off)
    return replace(style, **fields)


# karaoke animations that scale the glyphs (engine: Utopia intro 130 % / wipe 115 %, zoom pulse);
# the furigana does not move with them, so give it room or the popping glyph runs into it
POP_ANIMS = {"utopia", "zoom_pulse", "pudding_sing"}
POP_RUBY_GAP = 0.16  # x font size: clears the 130 % intro pop of a full-height glyph


def apply_effect(style, eff: dict):
    fields = dict(eff["fields"])
    if fields.get("karaoke_anim") == "scanline" and hasattr(style, "scanline_enabled"):
        fields.update(karaoke_anim="none", scanline_enabled=True)
    style = replace(style, **fields)
    if style.karaoke_anim in POP_ANIMS:
        gap = round(style.font_size_px * POP_RUBY_GAP)
        style = replace(style, ruby_gap_px=max(int(style.ruby_gap_px or 0), gap))
    return style


def singer_colors(singers: list[dict], custom: dict | None = None) -> dict[str, dict]:
    """name -> {"color", "bands"} for every singer. ``bands`` (2+ colours) means 拼色: parts sung
    together show each member's colour as a horizontal band of the glyph. Explicit ``colors`` on
    the singer win; a singer named after other singers (「A＆B」, "A&B", "A・B") gets theirs."""
    custom = custom or {}
    base = {s["name"]: (custom.get(s.get("id")) or {}).get("color") or s.get("color") or "#FF5FA2"
            for s in singers}
    out = {}
    for s in singers:
        bands = [c for c in (s.get("colors") or []) if c]
        if not bands:
            parts = [p.strip() for p in re.split(r"[＆&・+＋]", s["name"]) if p.strip()]
            if len(parts) > 1 and all(p in base for p in parts):
                bands = [base[p] for p in parts]
        out[s["name"]] = {"color": base[s["name"]], "bands": bands if len(bands) > 1 else []}
    return out


def blend(colors: list[str]) -> str:
    rgb = [_rgb(c) for c in colors]
    return _hex(tuple(sum(c[i] for c in rgb) / len(rgb) for i in range(3)))


def _singer_stops(colors: list[str]) -> list[tuple[float, str]]:
    """Keep a plateau for each member, with a short blend at the boundaries."""
    palette = []
    for color in colors:
        hue, light, sat = colorsys.rgb_to_hls(*_rgb(color))
        # Keep light and neon colours legible against the white half of the pair.
        palette.append(_hex(colorsys.hls_to_rgb(hue, min(0.58, light), min(0.58, sat))))
    if len(palette) == 1:
        return [(0, shade(palette[0], 0.035)), (100, shade(palette[0], -0.035))]
    half = min(16.0, 40.0 / len(palette))
    stops = [(0, palette[0])]
    for i, color in enumerate(palette[1:], 1):
        edge = 100 * i / len(palette)
        stops.extend([(round(edge - half, 3), palette[i - 1]), (round(edge + half, 3), color)])
    return [*stops, (100, palette[-1])]


def singer_scheme(tpl: dict, color: str, bands: list[str] | None = None):
    """Tint both states by role in new projects. Legacy presets keep their original waiting fill."""
    from krok_helper.subtitle_render.domain.models import SubtitleStyleScheme

    after = dict(tpl["after"])
    before = dict(tpl["before"])
    if tpl.get("singer_tints"):
        paint = {"gradient": _singer_stops(bands or [color])}
        before.update(text="#FFFFFF", stroke=paint)
        after.update(text=paint, stroke="#FFFFFF")
    elif bands:
        after["text"] = {"split": [shade(c, 0.06) for c in bands]}
    else:
        after["text"] = [shade(color, 0.12), shade(color, -0.08, 1.1)]
    if tpl.get("decoration") == "glow":
        after["shadow"] = color
    return SubtitleStyleScheme(karaoke_colors=karaoke_colors(before, after), fill_color=color)


def apply_overrides(style, overrides: dict | None):
    if not overrides:
        return style
    valid = {k: v for k, v in overrides.items() if hasattr(style, k)}
    style = replace(style, **valid)
    sung = overrides.get("sung_color")
    # 唱过色（文字 + 辉光）：重建 karaoke_colors 的 after 态；模板的多歌手拼色仍优先生效
    if sung and style.karaoke_colors is not None:
        from krok_helper.subtitle_render.domain.paint import KaraokeColorState, KaraokeColors

        kc = style.karaoke_colors
        after = KaraokeColorState(
            text=_fill([shade(sung, 0.12), shade(sung, -0.08, 1.1)]),
            stroke=kc.after.stroke, stroke2=kc.after.stroke2, shadow=_fill(sung))
        style = replace(style, karaoke_colors=KaraokeColors(before=kc.before, after=after),
                        fill_color=sung)
    return style


def web_style(tpl: dict, eff: dict, singers: list[dict], overrides: dict | None, *, font: str) -> dict:
    """Simplified description for the browser overlay preview."""
    def first(v):
        return v if isinstance(v, str) else v[0]

    def last(v):
        return v if isinstance(v, str) else v[-1]

    def singer_preview(s):
        color = s["color"]
        bands = s.get("bands") or []
        data = {"name": s["name"], "color": color, "top": shade(color, 0.12),
                "bottom": shade(color, -0.08, 1.1), "bands": [shade(c, 0.06) for c in bands]}
        if tpl.get("singer_tints"):
            stops = _singer_stops(bands or [color])
            data.update(bands=bands, strokeStops=stops, afterStops=stops,
                        top=stops[0][1], bottom=stops[-1][1])
        return data

    o = overrides or {}
    return {
        "font": font,
        "weight": o.get("font_weight", tpl.get("weight", 700)),
        "size": o.get("font_size_px", tpl.get("size", 96)),
        "spacing": o.get("letter_spacing_px", tpl.get("spacing", 0)),
        "before": {"top": first(tpl["before"]["text"]), "bottom": last(tpl["before"]["text"]),
                   "stroke": tpl["before"]["stroke"], "stroke2": tpl["before"]["stroke2"]},
        "after": {"top": first(tpl["after"]["text"]), "bottom": last(tpl["after"]["text"]),
                  "stroke": tpl["after"]["stroke"], "stroke2": tpl["after"]["stroke2"],
                  "glow": tpl["after"]["shadow"] if tpl.get("decoration") == "glow" else None},
        "stroke": o.get("stroke_width_px", tpl.get("stroke", 10)),
        "stroke2": o.get("stroke2_width_px", tpl.get("stroke2", 0)) if tpl.get("stroke2_on") else 0,
        "glow": tpl.get("glow", 0) if tpl.get("decoration") == "glow" else 0,
        "shadow": tpl.get("shadow_offset", 0) if tpl.get("decoration") != "glow" else 0,
        "entry": eff["fields"].get("entry_anim"),
        "exit": eff["fields"].get("exit_anim"),
        "singers": {s["id"]: singer_preview(s) for s in singers},
    }
