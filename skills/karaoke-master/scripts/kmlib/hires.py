"""Mux the original FLAC packets or losslessly encode other source audio for each MKV."""

from __future__ import annotations

import os
import subprocess
import tempfile
import time
from pathlib import Path

from . import media
from .jobstore import JobStore
from .paths import ffmpeg_exe
from .tracks import cast_delay_ms, estimate_shift, master_mp4, resolve_tracks


def _original(store, media_state, track, resolved):
    if track in resolved.originals:
        return resolved.originals[track]
    registered = media_state.get("hires") or {}
    aligned_key = store.rel(track)
    entry = (registered.get("sources") or {}).get(aligned_key)
    if entry and store.abs(entry["path"]).is_file():
        return store.abs(entry["path"]), float(entry["shift"])
    # Older projects store the source and aligned WAV without a numeric offset.
    pairs = [(registered.get("on"), registered.get("src_on"))]
    pairs.extend(zip(registered.get("offs") or [], registered.get("src_offs") or []))
    for key, src in pairs:
        if key == aligned_key and src and store.abs(src).is_file():
            path = store.abs(src)
            if media.probe(path).get("audio_codec") == "flac":
                alignment = estimate_shift(track, path, log=store.log)
                if alignment["consistent"] and alignment["confidence"] >= 0.2:
                    return path, alignment["shift"]
                raise ValueError("旧版工程无法确认 FLAC 偏移，请重新登记 Hi-Res 音源")
    return track, 0.0


def mux_lossless(video, source, output, offset, *, start=0.0, duration=None):
    """Preserve FLAC packets and place them on the video timeline with container timestamps."""
    info = media.probe(source)
    if not info.get("has_audio"):
        raise ValueError(f"音源没有音轨：{source}")
    use_copy = info.get("audio_codec") == "flac"
    seek = max(0.0, start-offset)
    delay = max(0.0, offset-start)
    cmd = [ffmpeg_exe(), "-nostdin", "-y", "-v", "error", "-i", str(video)]
    if seek:
        cmd += ["-ss", f"{seek:.6f}"]
    if delay:
        cmd += ["-itsoffset", f"{delay:.6f}"]
    cmd += ["-i", str(source), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy"]
    if use_copy:
        cmd += ["-c:a","copy"]
    else:
        cmd += ["-c:a","flac","-sample_fmt","s32","-ar",str(max(48000,info["sample_rate"]))]
    if duration is not None:
        cmd += ["-t",f"{duration:.6f}"]
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        partial = Path(tmp) / "mux.mkv"
        subprocess.run([*cmd,"-avoid_negative_ts","disabled",str(partial)],check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        os.replace(partial, output)
    return "FLAC 直通" if use_copy else "无损编码 FLAC"


def cmd_hires(store: JobStore, *, on: str | None = None, offs: list[str] | None = None, video: str | None = None,
              align: bool = True, clip_start: float = 0.0, clip_duration: float | None = None) -> list[Path]:
    from . import render

    kind = "hires_preview" if clip_duration is not None else "hires"
    st = store.load()
    opts = (st.get("options") or {}).get("hires") or {}
    on = on if on is not None else (opts.get("on") or None)
    offs = offs if offs is not None else [p for p in (opts.get("off") or []) if p]
    mp4 = Path(video) if video else master_mp4(store, st)
    if mp4 is None or not mp4.is_file():
        raise SystemExit("请先导出成品 MP4（km.py export <job> --kinds mp4），Hi-Res 混流以它为视频轨")

    def say(msg: str) -> None:
        render._record_export(store, kind, state="running", progress=0.1, label="Hi-Res 混流（MKV）",
                              path=store.rel(mp4), detail=msg)
        store.set_status("Hi-Res：" + msg, "working")

    tracks = resolve_tracks(store, mp4, on=on, offs=offs, align=align,
                            separate_from_on=opts.get("separate_from_on", True), progress=say)
    if tracks.on is None and not tracks.offs:
        raise SystemExit("没有可用的原唱或伴奏音轨")
    delay = cast_delay_ms(st) / 1000
    t0 = time.time()
    from .versions import base_name
    outputs = []
    items = [(tracks.on, "on vocal")] if tracks.on is not None else []
    items.extend((path, "off vocal" if i == 0 else f"off vocal {i+1}") for i,path in enumerate(tracks.offs))
    for track, label in items:
        src, shift = _original(store, st["media"], track, tracks)
        output = mp4.with_name(f"{base_name(mp4)} (Hi-Res {label}).mkv")
        mode = mux_lossless(mp4, src, output, shift+delay, start=clip_start, duration=clip_duration)
        tracks.notes.append(f"{label}：{mode}，{src.name}，音轨偏移 {shift+delay:+.3f} 秒")
        outputs.append(output)
    files = [store.rel(p) for p in outputs]
    render._record_export(store, kind, state="done", progress=1.0, label="Hi-Res 混流（MKV）",
                          path=files[0], files=files, notes=tracks.notes, seconds=round(time.time() - t0))
    for n in tracks.notes:
        store.log(n)
    store.set_status(f"Hi-Res 混流完成：{len(outputs)} 个 MKV", "done")
    return outputs
