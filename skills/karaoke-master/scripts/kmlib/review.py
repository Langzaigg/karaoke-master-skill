"""Make a lightweight acceptance page from finished exports. Never transcode here."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

from .jobstore import JobStore, _atomic_write_text, read_json, write_json
from .paths import WEB_DIR

LABELS = {"pending": "待确认", "confirmed": "已确认", "sample": "抽查"}
MEDIA = {".mp4", ".mkv", ".webm", ".mov", ".m4v"}


def normalize(points, lines, duration):
    """Use editorial notes when supplied, otherwise surface actual QA findings."""
    if points is None:
        points = []
        for number, line in enumerate(lines, 1):
            qa = line.get("qa") or {}
            if qa.get("flag") in ("warn", "bad") and line.get("start") is not None:
                points.append({"line": number, "label": line["text"],
                               "detail": "；".join(qa.get("notes") or [])})
    if isinstance(points, dict):
        points = points.get("points", points.get("cues"))
    if not isinstance(points, list):
        raise ValueError("验收点应为数组")
    rows = []
    for index, item in enumerate(points, 1):
        if isinstance(item, list) and 2 <= len(item) <= 3:
            item = {"time": item[0], "label": item[1], "status": item[2] if len(item) == 3 else "sample"}
        if not isinstance(item, dict):
            raise ValueError(f"第 {index} 个验收点格式错误")
        number = item.get("line")
        line = {}
        if number is not None:
            if type(number) is not int or not 1 <= number <= len(lines):
                raise ValueError(f"第 {index} 个验收点的行号超出范围")
            line = lines[number - 1]
        t = item.get("time", line.get("start"))
        if type(t) not in (int, float) or not math.isfinite(t) or t < 0 or (duration and t >= duration):
            raise ValueError(f"第 {index} 个验收点需提供有效秒数或已打轴行号")
        label = item.get("label") or line.get("text")
        status = item.get("status", "pending")
        status = LABELS.get(status, status)
        if not isinstance(label, str) or not label.strip() or status not in LABELS.values():
            raise ValueError(f"第 {index} 个验收点缺少说明或状态无效")
        rows.append({"time": round(t, 3), "line": number, "label": label.strip(),
                     "detail": str(item.get("detail") or ""), "status": status})
    return sorted(rows, key=lambda p: p["time"])


def _stamp(path):
    stat = path.stat()
    return [stat.st_size, stat.st_mtime_ns]


def _exports(store, state, kinds):
    from . import tracks
    done = {e["kind"]: e for e in state.get("exports", []) if e.get("state") == "done"}
    if any(e.get("state") == "running" and e.get("kind") in ("mp4", "onoff", "hires")
           for e in state.get("exports", [])):
        raise ValueError("成片仍在导出中")
    if "mp4" in done and tracks.master_stale(store, state):
        raise ValueError("成片与工程版本不一致，请重新导出成片")
    options = []
    for kind in ("onoff", "hires", "mp4"):
        if kinds is not None and kind not in kinds:
            continue
        entry = done.get(kind) or {}
        names = entry.get("files") or ([entry["path"]] if entry.get("path") else [])
        paths = [store.abs(name) for name in names[:2]]
        if paths and all(p.is_file() and p.suffix.lower() in MEDIA for p in paths):
            options.append(paths)
    if not options:
        raise ValueError("验收需要正式成片，请先完成导出")
    files = max(options, key=lambda group: group[0].stat().st_mtime_ns)
    assets = dict(zip(("on", "off"), files))
    cover = done.get("cover", {}).get("path")
    if cover and store.abs(cover).is_file() and Path(cover).suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}:
        assets["cover"] = store.abs(cover)
    return assets


def build(store: JobStore, *, points=None, preview_on=None, preview_off=None, kinds=None):
    state = store.load()
    assets = _exports(store, state, kinds)
    lines = (read_json(store.dir / "timing/timed.json") or {}).get("lines", [])
    if (state.get("timing", {}).get("qa_summary") or {}).get("bad"):
        raise ValueError("仍有打轴错误，先修正后再生成验收页")
    duration = (state.get("media", {}).get("source") or {}).get("duration")
    supplied = points is not None
    point_file = store.dir / "drafts/review_points.json"
    if not supplied:
        points = read_json(point_file)
    rows = normalize(points, lines, duration)
    for key, preview in (("on", preview_on), ("off", preview_off)):
        if not preview:
            continue
        from .media import probe
        path = Path(preview).resolve()
        if key not in assets or not path.is_file() or path.suffix.lower() not in MEDIA:
            raise ValueError("缺少配套成片或有效预览文件")
        data = probe(path)
        if not data["has_audio"] or not data["has_video"] or abs(data["duration"] - probe(assets[key])["duration"]) > .25:
            raise ValueError("预览需包含完整成片的画面和声音")
        assets[key] = path
    desc = {key: {"path": store.rel(p), "stamp": _stamp(p)} for key, p in assets.items()}
    song = state.get("song") or {}
    model = {"title": song.get("title") or state["id"], "artist": song.get("artist", ""),
             "points": rows, "lines": len(lines), "edit": bool(lines and state.get("stage") == 3),
             "roles": [{"name": s["name"], "color": s["color"]} for s in song.get("singers", [])
                       if s.get("color") and s.get("name") and not s.get("colors")],
             "media": {k: v.as_uri() for k, v in assets.items()},
             "version": hashlib.sha256(json.dumps([state["id"], desc, rows], sort_keys=True).encode()).hexdigest()[:16]}
    page = store.path("review", "index.html")
    template = (WEB_DIR / "review.html").read_text(encoding="utf-8")
    data = json.dumps(model, ensure_ascii=False).replace("<", "\\u003c")
    _atomic_write_text(page, template.replace("__REVIEW_DATA__", data))
    if supplied:
        write_json(point_file, points)
    result = {"page": store.rel(page), "assets": desc, "points": len(rows),
              "pending": sum(p["status"] == "待确认" for p in rows)}
    store.patch(review=result)
    store.log(f"已生成验收页，{result['pending']} 处待确认")
    return {"page": str(page), "points": result["points"], "pending": result["pending"]}


def served_file(store: JobStore, key: str) -> Path | None:
    """Only expose the fixed page and its registered media, never an arbitrary URL path."""
    review = store.load().get("review") or {}
    if not key:
        return store.dir / "review/index.html" if review.get("page") else None
    if key not in ("on", "off", "cover"):
        return None
    file = review.get("assets", {}).get(key)
    if file:
        path = store.abs(file["path"])
        if path.is_file() and _stamp(path) == file["stamp"]:
            return path
    return None
