"""A clean frame with the song title and an optional localized title."""

from __future__ import annotations

import os
from pathlib import Path

WIDTH, HEIGHT = 1920, 1080
CROP_WIDTH = HEIGHT * 4 // 3
CROP_LEFT = (WIDTH - CROP_WIDTH) // 2
TITLE_MARGIN = 96


def _score(image):
    """Reject fades, then favour a clear subject and a quiet lower third."""
    import numpy as np
    from PyQt6.QtGui import QImage

    gray = image.convertToFormat(QImage.Format.Format_Grayscale8)
    data = gray.constBits().asstring(gray.sizeInBytes())
    y = np.frombuffer(data, np.uint8).reshape(gray.height(), gray.bytesPerLine())[:, :gray.width()].astype(float)
    center = y[14:125, 42:-42]
    contrast = np.std(center)
    edges = np.mean(np.abs(np.diff(center)))
    clipped = np.mean((center < 9) | (center > 248))
    return float(contrast + 2 * edges - 100 * clipped - 0.28 * np.std(y[133:]))


def _source(store, st, bg, cfg):
    from PyQt6.QtGui import QImage
    from .render import video_frame

    if cfg.get("image"):
        image = QImage(str(store.abs(cfg["image"])))
        if image.isNull():
            raise ValueError("无法打开指定的封面图片")
        return image, None
    media = st.get("media") or {}
    if bg["kind"] == "video":
        video = Path(bg["path"])
        duration = float((media.get("source") or {}).get("duration") or 0)
        offset = float(bg.get("offset") or 0)
        t = cfg.get("time")
        if t is None:
            picks = []
            for fraction in (0.18, 0.32, 0.44, 0.56, 0.71, 0.83):
                at = round(duration * fraction, 3)
                shot = video_frame(video, at + offset, 320, 180)
                if shot is not None:
                    picks.append((_score(shot), at))
            if not picks:
                raise ValueError("未读到清晰的封面候选帧，请指定 cover.image")
            t = max(picks)[1]
        t = float(t)
        if t < 0 or (duration and t >= duration):
            raise ValueError("封面取帧时间超出素材范围")
        zoom = float(cfg.get("zoom", 1))
        # The video scaler and padding filter need even dimensions for 4:2:0 inputs.
        factor = 2 * max(60, min(120, round(60 * zoom)))
        image = video_frame(video, t + offset, 16 * factor, 9 * factor)
        if image is None:
            raise ValueError(f"无法读取 {t:.3f} 秒的封面画面")
        return image, t
    raw = bg.get("path") or media.get("cover") or media.get("thumb")
    return (QImage(str(store.abs(raw))) if raw else QImage()), None


def _title(painter, text, align, subtitle=""):
    from PyQt6.QtCore import QPointF
    from PyQt6.QtGui import QColor, QFont, QLinearGradient, QPainterPath, QPen
    from .styles import resolve_font

    latin = text.isascii()
    font = QFont(resolve_font(["Georgia", "Times New Roman"] if latin else
                              ["FOT-Seurat ProN B", "Yu Gothic", "Noto Sans JP"]))
    font.setItalic(latin)
    font.setPixelSize(330 if latin else 200)
    letters = QPainterPath()
    letters.addText(QPointF(0, 0), font, text)
    bounds = letters.boundingRect()
    if bounds.isEmpty():
        return
    # The same 16:9 upload may also be shown in a centred 4:3 slot.
    safe_width = CROP_WIDTH - 2 * TITLE_MARGIN
    scale = min(1, safe_width / bounds.width(), 253 / bounds.height())
    w, h = bounds.width() * scale, bounds.height() * scale
    inset = CROP_LEFT + TITLE_MARGIN
    left = {"left": inset, "center": (WIDTH - w) / 2, "right": WIDTH - inset - w}[align]
    bottom = 858 if subtitle else 974
    shade = QLinearGradient(0, bottom - h - 184, 0, 1080)
    shade.setColorAt(0, QColor(16, 18, 52, 0))
    shade.setColorAt(0.60, QColor(24, 24, 58, 138))
    shade.setColorAt(1, QColor(13, 15, 45, 201))
    painter.fillRect(0, 0, 1920, 1080, shade)
    painter.save()
    painter.translate(left - bounds.left() * scale, bottom - bounds.bottom() * scale)
    painter.scale(scale, scale)
    painter.fillPath(letters.translated(0, 7), QColor(22, 16, 54, 100))
    painter.fillPath(letters, QColor("#FFFDF6"))
    painter.restore()
    if subtitle:
        secondary = QFont(resolve_font(["Noto Sans CJK SC", "Microsoft YaHei", "PingFang SC", "Noto Sans SC"]))
        secondary.setWeight(QFont.Weight.Bold)
        secondary.setPixelSize(98)
        secondary.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 9)
        path = QPainterPath()
        path.addText(QPointF(0, 0), secondary, subtitle)
        rect = path.boundingRect()
        if rect.isEmpty():
            return
        k = min(1, 89 / rect.height(), safe_width / rect.width())
        width = rect.width() * k
        x = {"left": inset, "center": (WIDTH - width) / 2, "right": WIDTH - inset - width}[align]
        painter.save()
        painter.translate(x - rect.left() * k, 987 - rect.bottom() * k)
        painter.scale(k, k)
        painter.fillPath(path.translated(0, 4), QColor(22, 16, 54, 125))
        painter.fillPath(path, QColor("#FFE4ED"))
        painter.restore()
        if align == "center" and width + 320 <= safe_width:
            painter.setPen(QPen(QColor(255, 228, 237, 180), 3))
            for side in (-1, 1):
                painter.drawLine(round(960 + side * (width / 2 + 42)), 943,
                                 round(960 + side * (width / 2 + 150)), 943)
    elif align == "center" and w + 2 * 203 <= safe_width:
        # Small four-point glints leave space for faces above the title.
        for side in (-1, 1):
            painter.save()
            painter.translate(960 + side * (w / 2 + 68), 974 - h * 0.60)
            painter.setPen(QPen(QColor(255, 247, 228, 190), 2))
            painter.drawLine(side * 28, 0, side * 135, 0)
            path = QPainterPath()
            path.moveTo(0, -24)
            for x, y in [(16, 0), (0, 24), (-16, 0), (0, -24)]:
                path.quadTo(0, 0, x, y)
            painter.fillPath(path, QColor("#FFF2CC"))
            painter.restore()


def _save_image(canvas, target: Path):
    tmp = target.with_suffix(".part.jpg")
    if not canvas.save(str(tmp), "JPG", 96):
        raise OSError("无法写入封面图片")
    os.replace(tmp, target)


def save_cover(store, st, bg, target: Path):
    from .render import qt_app
    qt_app()
    from PyQt6.QtCore import QRectF, Qt
    from PyQt6.QtGui import QColor, QImage, QLinearGradient, QPainter

    cfg = st["options"].get("cover") or {}
    image, time = _source(store, st, bg, cfg)
    canvas = QImage(WIDTH, HEIGHT, QImage.Format.Format_RGB32)
    painter = QPainter(canvas)
    painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
    try:
        base = QLinearGradient(0, 0, 1920, 1080)
        base.setColorAt(0, QColor("#766599"))
        base.setColorAt(1, QColor("#214E68"))
        painter.fillRect(canvas.rect(), base)
        if not image.isNull():
            zoom = max(1.0, float(cfg.get("zoom", 1)))
            factor = max(1920 / image.width(), 1080 / image.height()) * zoom
            w, h = image.width() * factor, image.height() * factor
            x = (1920 - w) * max(0, min(1, float(cfg.get("x", 0.5))))
            y = (1080 - h) * max(0, min(1, float(cfg.get("y", 0.5))))
            painter.drawImage(QRectF(x, y, w, h), image)
        text = cfg.get("title", st.get("song", {}).get("title") or st["id"])
        if text:
            _title(painter, " ".join(text.split()), cfg.get("align", "center"),
                   " ".join((cfg.get("subtitle") or "").split()))
    finally:
        painter.end()
    _save_image(canvas, target)
    files = [store.rel(target)]
    if cfg.get("export_4_3"):
        cropped = target.with_name(target.stem.removesuffix(" (封面)") + " (封面 4×3).jpg")
        _save_image(canvas.copy(CROP_LEFT, 0, CROP_WIDTH, HEIGHT), cropped)
        files.append(store.rel(cropped))
    thumb = store.path("render", "cover_preview.jpg")
    canvas.scaledToWidth(640, Qt.TransformationMode.SmoothTransformation).save(str(thumb), quality=92)
    return {"frame_time": time, "files": files, "preview": store.rel(thumb), "revision": target.stat().st_mtime_ns}
