"""Bridge to StrangeUtaGame (the Lin-K Lyrics timing submodule).

* build a SUG ``Project`` from lyric lines (+ UtaTen style ruby + singers);
* fill missing readings with SUG's own AutoCheckService;
* run SUG's forced-alignment worker (``NextFire/mms-300m-ForcedAligner-karaoke-ja-Latn``)
  on the separated vocal, optionally per line range / time window;
* export a compact "view" JSON (per character wipe windows) for the web page;
* apply timing edits and save ``.sug`` / LRC exports.

Import this module only from the skill venv (it needs PyQt6.QtCore for the
SUG lyric loader). ``setup()`` must run before any SUG import because SUG
reads its config/cache directories from environment variables at import time.
"""

from __future__ import annotations

import copy
import os
import tempfile
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from .paths import ensure_repo_on_path, km_home, models_dir

ALIGN_MODEL_ID = "NextFire/mms-300m-ForcedAligner-karaoke-ja-Latn"
ALIGN_MODEL_LICENSE = "CC-BY-NC-SA-4.0"

_READY = False
_PLAN_LOCK = __import__("threading").Lock()  # analyzers / resolver are not thread safe


def setup() -> None:
    global _READY
    if _READY:
        return
    home = km_home()
    for key, sub in (("SUG_CONFIG_DIR", "sug_config"), ("SUG_CACHE_DIR", "sug_cache"), ("SUG_LOGS_DIR", "sug_logs")):
        path = home / sub
        path.mkdir(parents=True, exist_ok=True)
        os.environ.setdefault(key, str(path))
    ensure_repo_on_path()
    try:  # same kana-preservation patches the workbench applies to embedded SUG
        from krok_helper.sug_compat import apply_sug_compat_patches

        apply_sug_compat_patches()
    except Exception:
        pass
    _READY = True


# --------------------------------------------------------------------------- build
def _escape_block_text(text: str) -> str:
    return text.replace("{", "｛").replace("}", "｝")


def line_to_utaten(text: str, ruby: Iterable[Iterable[Any]] | None) -> str:
    """``text`` + ``[[start, end, reading], ...]`` (inclusive char ranges) →
    UtaTen ruby markup ``{漢字||かんじ}``."""
    spans = []
    for item in ruby or []:
        parts = list(item)
        if len(parts) < 3:
            continue
        a, b, reading = parts[0], parts[1], parts[2]
        if not str(reading).strip():
            continue
        spans.append((int(a), int(b), str(reading)))
    spans.sort(key=lambda x: x[0])
    out: list[str] = []
    pos = 0
    for start, end, reading in spans:
        if start < pos or end >= len(text) or start > end:
            continue
        out.append(_escape_block_text(text[pos:start]))
        out.append("{" + _escape_block_text(text[start:end + 1]) + "||" + _escape_block_text(reading) + "}")
        pos = end + 1
    out.append(_escape_block_text(text[pos:]))
    return "".join(out)


def auto_check_flags() -> dict:
    setup()
    from strange_uta_game.frontend.settings.app_settings import AppSettings

    return dict(AppSettings.DEFAULT_SETTINGS["auto_check"])


def _auto_check_service(all_text: str):
    from strange_uta_game.backend.application.auto_check_service import (
        AutoCheckService,
        is_chinese_lyrics,
    )

    flags = auto_check_flags()
    if is_chinese_lyrics(all_text):
        from strange_uta_game.backend.infrastructure.parsers.ruby_analyzer import create_pinyin_analyzer

        return AutoCheckService(auto_check_flags=flags, chinese_mode=True, pinyin_analyzer=create_pinyin_analyzer())
    return AutoCheckService(auto_check_flags=flags)


def build_project(lines: list[dict], *, singers: list[dict] | None = None, meta: dict | None = None):
    """Build a SUG Project.

    ``lines``: ``[{"text", "ruby": [[s, e, reading]], "singer": id}]`` (only the
    lines that should be sung, in order). ``singers``: ``[{"id", "name", "color"}]``.
    """
    setup()
    from strange_uta_game.backend.domain import Project
    from strange_uta_game.backend.domain.entities import Singer
    from strange_uta_game.backend.domain.project import ProjectMetadata
    from strange_uta_game.frontend.editor.timing.lyric_loader import parse_lyric_content

    meta = meta or {}
    project = Project(metadata=ProjectMetadata(
        title=meta.get("title") or "", artist=meta.get("artist") or "", album=meta.get("work") or "",
        language=meta.get("language") or "ja"))
    default = project.get_default_singer()
    singer_ids: dict[str, str] = {}
    for idx, sg in enumerate(singers or []):
        if idx == 0:
            default.name = sg.get("name") or default.name
            default.color = sg.get("color") or default.color
            default.is_placeholder = False
            singer_ids[sg["id"]] = default.id
            continue
        s = Singer(name=sg.get("name") or f"歌手{idx + 1}", color=sg.get("color") or "#FF6B6B", is_default=False)
        project.add_singer(s)
        singer_ids[sg["id"]] = s.id

    content = "[tool:utaten-ruby]\n" + "\n".join(line_to_utaten(l["text"], l.get("ruby")) for l in lines)
    sentences, _nico, _new, _meta = parse_lyric_content(
        content, default.id, list(project.singers),
        auto_check_flags=auto_check_flags(), user_dict=[], skip_settings_sync=True,
    )
    sentences = [s for s in sentences if s.characters]
    if len(sentences) != len(lines):
        raise RuntimeError(f"歌词解析行数不一致：输入 {len(lines)} 行，解析得到 {len(sentences)} 行")
    for line, sentence in zip(lines, sentences):
        sid = singer_ids.get(str(line.get("singer") or ""), default.id)
        sentence.singer_id = sid
        for ch in sentence.characters:
            ch.singer_id = sid
        project.add_sentence(sentence)
    # karaoke convention: no furigana on kana (checkpoints are kept)
    all_text = "\n".join(l["text"] for l in lines)
    svc = _auto_check_service(all_text)
    # 输入自带注音的词（任何语言）一律保留：只补未注音的字符。
    # - 纯汉字文本 + 假名注音（方言歌词按假名注音的惯例）：中文模式会整篇重注拼音、
    #   丢掉用户读音 —— 改用日文路径，其 only_noruby 原生保留已注音字符、缺失的按假名补全。
    # - 其余（中文+拼音注音 / 韩文+注音等）：_apply_*_to_sentence 会整句重建字符、无视
    #   only_noruby —— 先快照已注音的词，管线跑完后再逐词还原。
    provided: dict[tuple[int, int], tuple] = {}
    for si, s in enumerate(project.sentences):
        for ci, ch in enumerate(s.characters):
            if ch.ruby and ch.ruby.parts:
                provided[(si, ci)] = (ch.char, copy.deepcopy(ch.ruby), ch.check_count, ch.linked_to_next)
    kana_rubies = sum(
        1 for text, _ruby, _cc, _lk in provided.values()
        for p in _ruby.parts
        if all(0x3040 <= ord(c) <= 0x30FF or c in "ー" for c in p.text)
    )
    kana_provided = bool(provided) and kana_rubies * 2 >= sum(len(r.parts) for _t, r, _c, _l in provided.values())
    if kana_provided and svc._chinese_mode:
        from strange_uta_game.backend.application.auto_check_service import AutoCheckService

        svc = AutoCheckService(auto_check_flags=auto_check_flags())
    snapshot = provided if (svc._chinese_mode or svc._korean_mode) else {}
    svc.analyze_and_apply_pipeline(
        project, only_noruby=True, delete_types=["hiragana", "katakana_hiragana_ruby"])
    for (si, ci), (text, ruby, check_count, linked) in snapshot.items():
        ch = project.sentences[si].characters[ci]
        if ch.char == text:  # 字符序变化（拆行/合并）时放弃还原，保底不误伤
            ch.ruby = ruby
            ch.check_count = check_count
            ch.linked_to_next = linked
    return project


def load_project(path: str | Path):
    setup()
    from strange_uta_game.backend.infrastructure.persistence.sug_io import SugProjectParser

    return SugProjectParser.load(str(path))


def drop_stale_pauses(project) -> int:
    """Clear mid-line pause releases that fall after the next character's start (left behind when
    words move, e.g. English lines): the previous word's wipe would run into the next one."""
    n = 0
    for s in project.sentences:
        chs = s.characters
        for ci, ch in enumerate(chs):
            if ch.is_sentence_end and ch.sentence_end_ts is not None:
                nxt = next((t for c in chs[ci + 1:] for t in c.timestamps), None)
                if nxt is not None and ch.sentence_end_ts > nxt:
                    ch.is_sentence_end = False
                    ch.sentence_end_ts = None
                    n += 1
    return n


def save_project(project, path: str | Path, *, media_path: str | None = None) -> Path:
    setup()
    from strange_uta_game.backend.infrastructure.persistence.sug_io import SugProjectParser

    drop_stale_pauses(project)

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = {"title": project.metadata.title, "artist": project.metadata.artist}
    SugProjectParser.save(project, str(path), nicokara_tags=tags, media_path=media_path)
    return path


# --------------------------------------------------------------------------- view
_RUBY_PAUSE = str.maketrans("", "", "^＾")  # 停顿占位符（含全角变体），显示/导出前一律剥离


def _strip_pause(text: str) -> str:
    return text.replace("^pause^", "").translate(_RUBY_PAUSE)


def _ruby_parts(ch) -> list[str]:
    if ch.ruby is None:
        return []
    return [_strip_pause(p.text) for p in ch.ruby.parts]


def char_windows(sentence) -> list[tuple[float | None, float | None, list[float]]]:
    """Per character (start, end, checkpoint times) in seconds, following the
    SUG preview rules: a timed char wipes until the next timed char starts, or
    until its own sentence-end checkpoint; untimed chars collapse onto the
    surrounding boundary."""
    chars = sentence.characters
    starts = [(ch.timestamps[0] if ch.timestamps else None) for ch in chars]
    line_end = None
    for ch in chars:
        if ch.is_sentence_end and ch.sentence_end_ts is not None:
            line_end = max(line_end or 0, ch.sentence_end_ts)
        if ch.timestamps:
            line_end = max(line_end or 0, ch.timestamps[-1])
    out = []
    for i, ch in enumerate(chars):
        if not ch.timestamps:
            out.append((None, None, []))
            continue
        start = ch.timestamps[0]
        if ch.is_sentence_end and ch.sentence_end_ts is not None:
            end = ch.sentence_end_ts
        else:
            nxt = next((s for s in starts[i + 1:] if s is not None), None)
            end = nxt if nxt is not None else (line_end if line_end and line_end > start else start + 400)
        end = max(end, ch.timestamps[-1])
        out.append((start / 1000.0, end / 1000.0, [t / 1000.0 for t in ch.timestamps]))
    # untimed chars: snap to previous end (or next start)
    for i, (s, e, cps) in enumerate(out):
        if s is None:
            prev = next((out[j][1] for j in range(i - 1, -1, -1) if out[j][1] is not None), None)
            nxt = next((out[j][0] for j in range(i + 1, len(out)) if out[j][0] is not None), None)
            t = prev if prev is not None else nxt
            out[i] = (t, t, [])
    return out


def project_view(project, *, qa: dict | None = None) -> dict:
    singers = [{"id": s.id, "name": s.name, "color": s.color} for s in project.singers]
    lines = []
    for li, sentence in enumerate(project.sentences):
        wins = char_windows(sentence)
        chars = []
        for ch, (s, e, cps) in zip(sentence.characters, wins):
            chars.append({
                "c": ch.char,
                "r": _ruby_parts(ch),
                "s": None if s is None else round(s, 3),
                "e": None if e is None else round(e, 3),
                "cp": [round(t, 3) for t in cps],
                "link": bool(ch.linked_to_next),
                "sg": ch.singer_id or sentence.singer_id,
                "se": bool(ch.is_sentence_end and ch.sentence_end_ts is not None),  # 换气点（e 即其时间）
            })
        timed = [c for c in chars if c["s"] is not None]
        lines.append({
            "i": li,
            "singer": sentence.singer_id,
            "text": sentence.text if hasattr(sentence, "text") else "".join(c["c"] for c in chars),
            "start": timed[0]["s"] if timed else None,
            "end": max((c["e"] for c in timed), default=None),
            "chars": chars,
            "qa": (qa or {}).get(li),
        })
    return {"version": 1, "title": project.metadata.title, "artist": project.metadata.artist,
            "singers": singers, "lines": lines}


def line_readings(project) -> list[dict]:
    """Ruby segments per line (word grouped) for the stage-1 lyric list."""
    out = []
    for sentence in project.sentences:
        segs: list[dict] = []
        group_text, group_ruby = "", ""
        for ch in sentence.characters:
            r = "".join(_ruby_parts(ch)).replace("^pause^", "").replace("^", "")
            group_text += ch.char
            group_ruby += r
            if not ch.linked_to_next:
                segs.append({"t": group_text, "r": group_ruby if group_ruby and group_ruby != group_text else ""})
                group_text, group_ruby = "", ""
        if group_text:
            segs.append({"t": group_text, "r": group_ruby})
        out.append({"text": sentence.text, "segs": segs})
    return out


def _is_kana(text: str) -> bool:
    return bool(text) and all(0x3040 <= ord(c) <= 0x30FF or c in "ー・" for c in text)


def ruby_spans_from_project(project) -> list[list[list]]:
    """Inverse of :func:`line_to_utaten`: per line ``[[s, e, reading]]``.

    A span starts at a non-kana character with a reading and extends over the
    following *linked* non-kana characters (e.g. 記憶 → きおく, Fly → フライ).
    Kana never carries furigana.
    """
    result = []
    for sentence in project.sentences:
        chars = sentence.characters
        spans = []
        i = 0
        while i < len(chars):
            ch = chars[i]
            reading = "".join(_ruby_parts(ch)).replace("^pause^", "").replace("^", "")
            if not reading or reading == ch.char or _is_kana(ch.char):
                i += 1
                continue
            end = i
            while chars[end].linked_to_next and end + 1 < len(chars):
                nxt = chars[end + 1]
                if _is_kana(nxt.char) or nxt.char.isspace():
                    break
                reading += "".join(_ruby_parts(nxt)).replace("^pause^", "").replace("^", "")
                end += 1
            spans.append([i, end, reading])
            i = end + 1
        result.append(spans)
    return result


# --------------------------------------------------------------------------- align
def ensure_align_model(progress: Optional[Callable[[int, str], None]] = None, *, model_id: str = ALIGN_MODEL_ID) -> Path:
    setup()
    from strange_uta_game.backend.application.ai_timing import HfHubTransport, ModelDownloadService, ModelRegistry

    from strange_uta_game.backend.application.ai_timing.local_models import (
        has_local_model_intent, resolve_local_model_path, validate_local_model_dir,
    )
    root = models_dir() / "align"
    local = resolve_local_model_path(model_id, root)
    if local is not None:
        status = validate_local_model_dir(local)
        if not status.is_ready:
            raise ValueError(status.message)
        return local
    if has_local_model_intent(model_id, root):
        raise ValueError(f"找不到本地对齐模型：{model_id}")
    registry = ModelRegistry(root)
    existing = registry.resolve_model_path(model_id)
    if existing is not None:
        return Path(existing)
    service = ModelDownloadService(registry, HfHubTransport(endpoint=os.environ.get("HF_ENDPOINT", "")))
    return Path(service.download(model_id, "wav2vec2", license_text=ALIGN_MODEL_LICENSE if model_id == ALIGN_MODEL_ID else "",
                                 progress=progress))


def _shift_sentence(sentence, delta_ms: int) -> None:
    for ch in sentence.characters:
        _shift_char(ch, delta_ms)


def _shift_char(ch, delta_ms: int) -> None:
    """Rigid move of one character: checkpoints + release. Relative offsets stay valid."""
    if ch.timestamps:
        ch.timestamps = [max(0, int(t + delta_ms)) for t in ch.timestamps]
    if ch.sentence_end_ts is not None:
        ch.sentence_end_ts = max(0, int(ch.sentence_end_ts + delta_ms))
    ch._update_offset_timestamps()


def align(project, vocal_wav: str | Path, *, ai_python: str, model_dir: str | Path, device: str = "cpu",
          window: tuple[float, float] | None = None, line_indices: list[int] | None = None,
          on_progress: Optional[Callable[[str, int, str], None]] = None, ffmpeg: str = "ffmpeg") -> dict:
    """Forced-align ``project`` (or a subset of its lines) against ``vocal_wav``.

    ``window`` (seconds) crops the audio first; resulting timestamps are written
    back in absolute media time. Returns a small stats dict.
    """
    setup()
    import subprocess

    from strange_uta_game.backend.application.ai_timing import (
        ApplyAiTimingCommand,
        PronunciationResolver,
        build_alignment_request,
        validate_result,
    )
    from strange_uta_game.backend.application.ai_timing.worker.client import AlignmentWorkerClient
    from strange_uta_game.backend.domain import Project

    progress = on_progress or (lambda *_: None)
    if line_indices is not None:
        sub = Project(metadata=copy.deepcopy(project.metadata))
        sub.singers = copy.deepcopy(project.singers)
        for idx in line_indices:
            sub.sentences.append(copy.deepcopy(project.sentences[idx]))
    else:
        sub = project

    offset_ms = 0
    audio = Path(vocal_wav)
    tmpdir = Path(tempfile.mkdtemp(prefix="km_align_"))
    if window is not None:
        start, end = window
        offset_ms = int(round(start * 1000))
        audio = tmpdir / "window.wav"
        cmd = [ffmpeg, "-y", "-v", "error", "-ss", f"{start:.3f}", "-i", str(vocal_wav), "-t", f"{max(0.1, end - start):.3f}",
               "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(audio)]
        subprocess.run(cmd, check=True, capture_output=True)

    progress("pronounce", 0, "解析注音")
    with _PLAN_LOCK:
        plan = PronunciationResolver().resolve_project(sub, fill_missing=True)
        if plan.generation_errors:
            raise RuntimeError("；".join(plan.generation_errors))
        if plan.pending_units:
            u = plan.pending_units[0]
            raise RuntimeError(f"第 {u.line_idx + 1} 行「{u.char_text}」缺少读音，无法对齐")
        options = {"tail_snap": False, "tail_correct": 0, "tail_silence": 5, "latin_word_split": 1}
        request = build_alignment_request(plan, options=options)
    progress("pronounce", 100, f"{len(request.tokens)} 个对齐单元")

    client = AlignmentWorkerClient(python_exe=ai_python)
    model_spec = {"provider": "wav2vec2", "model_id": str(model_dir), "device": device}
    try:
        result = client.run(request, audio_path=str(audio), model_spec=model_spec,
                            on_progress=lambda st, pct, msg: progress("align", int(pct), msg))
    finally:
        try:
            client.close()
        except Exception:
            pass
    validate_result(result, request)
    with _PLAN_LOCK:
        ApplyAiTimingCommand(sub, plan, request, result).execute()
    if offset_ms:
        for sentence in sub.sentences:
            _shift_sentence(sentence, offset_ms)
    if line_indices is not None:
        for sub_sentence, idx in zip(sub.sentences, line_indices):
            target = project.sentences[idx]
            for dst, src in zip(target.characters, sub_sentence.characters):
                dst.timestamps = list(src.timestamps)
                dst.sentence_end_ts = src.sentence_end_ts
    scores = [s.score for s in result.spans if getattr(s, "score", None) is not None]
    return {"tokens": len(request.tokens), "mean_score": (sum(scores) / len(scores)) if scores else None,
            "token_scores": _line_scores(plan, result, line_indices)}


def _line_scores(plan, result, line_indices) -> dict[int, float]:
    by_token = {s.token_index: s.score for s in result.spans}
    per_line: dict[int, list[float]] = {}
    try:
        units = [u for u in plan.units if getattr(u, "reading", None)]
    except Exception:
        return {}
    for idx, unit in enumerate(units):
        score = by_token.get(idx)
        if score is None:
            continue
        line = unit.line_idx if line_indices is None else line_indices[unit.line_idx]
        per_line.setdefault(line, []).append(float(score))
    return {k: sum(v) / len(v) for k, v in per_line.items()}


# --------------------------------------------------------------------------- refine
def refine_with_energy(project, rms_hop, *, line_indices: Iterable[int] | None = None) -> dict:
    """Line-head / tail correction from the separated vocal's energy.

    * head: if the first checkpoint of a line sits in a quiet stretch, move it
      to the vocal onset inside the first character's span;
    * tail: if a sentence-end checkpoint lingers in silence, pull it back to
      just after the last voiced frame.
    """
    import numpy as np

    rms, hop = rms_hop
    if rms is None or len(rms) == 0:
        return {"heads": 0, "tails": 0, "pauses": 0}
    db = 20 * np.log10(rms + 1e-9)
    floor, peak = np.percentile(db, 20), np.percentile(db, 98)
    thr = floor + (peak - floor) * 0.32
    voiced = db > thr
    n = len(voiced)

    def idx(ms: int) -> int:
        return max(0, min(n - 1, int(ms / 1000.0 / hop)))

    qa_voiced = db > (np.percentile(db, 25) + (np.percentile(db, 97) - np.percentile(db, 25)) * 0.3)  # == QA
    heads = tails = pauses = 0
    targets = set(line_indices) if line_indices is not None else None
    for li, s in enumerate(project.sentences):
        if targets is not None and li not in targets:
            continue
        timed = [c for c in s.characters if c.timestamps]
        if not timed:
            continue
        first = timed[0]
        s0 = first.timestamps[0]
        nxt = first.timestamps[1] if len(first.timestamps) > 1 else (
            timed[1].timestamps[0] if len(timed) > 1 else (first.sentence_end_ts or s0 + 600))
        limit = min(nxt - 60, s0 + 1500)
        a, b = idx(s0), idx(limit)
        if b > a + 3 and not voiced[a:a + 3].all():
            run = 0
            for k in range(a, b):
                run = run + 1 if voiced[k] else 0
                if run >= 3:
                    onset = int((k - 2) * hop * 1000) - 30
                    if onset - s0 >= 80:
                        first.timestamps[0] = onset
                        heads += 1
                    break
        # mid-line breath: a syllable that trails into >= 0.7 s of silence
        # before the next one gets a release checkpoint (SUG "sentence end")
        for ci, ch in enumerate(s.characters):
            if not ch.timestamps or ch.is_sentence_end:
                continue
            nxt = next((c for c in s.characters[ci + 1:] if c.timestamps), None)
            if nxt is None:
                continue
            start_ms, end_ms = ch.timestamps[-1], nxt.timestamps[0]
            if end_ms - start_ms < 1200:
                continue
            a, b = idx(start_ms), idx(end_ms)
            gap = _longest_gap(qa_voiced[a:b + 1])
            if gap is None or (gap[1] - gap[0]) * hop < 0.9:
                continue
            release = int((a + gap[0]) * hop * 1000) + 120
            if release > start_ms + 150:
                ch.is_sentence_end = True
                ch.sentence_end_ts = release
                pauses += 1
        for ch in s.characters:
            if not (ch.is_sentence_end and ch.sentence_end_ts is not None and ch.timestamps):
                continue
            last_cp = ch.timestamps[-1]
            end = ch.sentence_end_ts
            a, b = idx(last_cp + 120), idx(end)
            if b <= a:
                continue
            seg = voiced[a:b + 1]
            if seg.any():
                last_voiced = a + int(np.nonzero(seg)[0][-1])
            else:
                last_voiced = a
            new_end = int(last_voiced * hop * 1000) + 120
            if end - new_end >= 300 and new_end > last_cp + 100:
                ch.sentence_end_ts = new_end
                tails += 1
    return {"heads": heads, "tails": tails, "pauses": pauses}


def apply_word_anchors(project, lines: list[dict], *, line_indices: Iterable[int] | None = None,
                       tol_ms: int = 200) -> dict:
    """Correct the forced alignment with human word-level times (逐字歌词:
    NetEase YRC / Kugou KRC, stage-1 ``line["words"]`` = ``[[first, last, start_s]]``
    character ranges of ``line["text"]``; ``lines[i]`` belongs to sentence ``i``).

    The source's constant offset against this audio is the median difference
    between its word starts and the aligned ones. Words whose aligned start is
    off by more than ``tol_ms`` after removing that offset are moved to the
    source time; every checkpoint of the line is then re-mapped piecewise-linearly
    through the word starts, so syllables inside a moved word keep their shape.
    Nothing is changed when too few words agree (another version of the song).
    """
    import difflib
    import statistics

    targets = set(line_indices) if line_indices is not None else None
    per_line = []
    for li, (sentence, line) in enumerate(zip(project.sentences, lines)):
        words = line.get("words") or []
        if not words or (targets is not None and li not in targets):
            continue
        chars = sentence.characters
        sm = difflib.SequenceMatcher(a=line["text"], b="".join(ch.char for ch in chars), autojunk=False)
        pos = {}
        for a, b, n in sm.get_matching_blocks():
            for k in range(n):
                pos[a + k] = b + k
        knots = []
        for first, last, t, *_dur in words:
            idx = [pos[c] for c in range(int(first), int(last) + 1) if c in pos]
            timed = [k for k in idx if chars[k].timestamps]
            if timed:
                knots.append([chars[timed[0]].timestamps[0], int(round(float(t) * 1000))])
        if knots:
            per_line.append((li, knots))
    deltas = [v - a for _li, knots in per_line for a, v in knots]
    if len(deltas) < 8:
        return {"words": len(deltas), "moved": 0, "lines": [], "skipped": "逐字时间太少"}
    offset = int(statistics.median(deltas))
    agree = sum(1 for d in deltas if abs(d - offset) <= tol_ms) / len(deltas)
    stats = {"words": len(deltas), "offset_ms": offset, "agree": round(agree, 2), "moved": 0, "lines": []}
    if agree < 0.4:
        stats["skipped"] = "逐字歌词与音频大多对不上（可能是另一个版本），未使用"
        return stats
    for li, knots in per_line:
        src, dst = [], []
        moved = 0
        for a, v in knots:
            s = v - offset if abs(v - offset - a) > tol_ms else a
            moved += s != a
            if src and (a <= src[-1] or s <= dst[-1] + 30):
                continue  # keep the map strictly increasing
            src.append(a)
            dst.append(s)
        if not moved or not src:
            continue

        def f(t: int, src=src, dst=dst) -> int:
            if t <= src[0]:
                return t + dst[0] - src[0]
            for k in range(len(src) - 1):
                if src[k] <= t < src[k + 1]:
                    return int(dst[k] + (t - src[k]) * (dst[k + 1] - dst[k]) / (src[k + 1] - src[k]))
            return t + dst[-1] - src[-1]

        for ch in project.sentences[li].characters:
            if ch.timestamps:
                ch.timestamps = [max(0, f(t)) for t in ch.timestamps]
            if ch.sentence_end_ts is not None:
                ch.sentence_end_ts = max(0, f(ch.sentence_end_ts))
        stats["moved"] += moved
        stats["lines"].append(li)
    _enforce_monotonic(project)
    return stats


def _longest_gap(voiced) -> tuple[int, int] | None:
    """(start, end) frame indices of the longest unvoiced run."""
    best = None
    run_start = None
    for k, v in enumerate(list(voiced) + [True]):
        if not v and run_start is None:
            run_start = k
        elif v and run_start is not None:
            if best is None or k - run_start > best[1] - best[0]:
                best = (run_start, k)
            run_start = None
    return best


def auto_release_ms(project, line: int, char: int, rms_hop) -> int | None:
    """Release time for a syllable that trails into silence: last voiced frame
    (QA threshold) between its last checkpoint and the next syllable, + 120 ms."""
    import numpy as np

    rms, hop = rms_hop
    db = 20 * np.log10(rms + 1e-9)
    thr = np.percentile(db, 25) + (np.percentile(db, 97) - np.percentile(db, 25)) * 0.3
    chars = project.sentences[line].characters
    ch = chars[char]
    if not ch.timestamps:
        return None
    start = ch.timestamps[-1]
    nxt = next((c.timestamps[0] for c in chars[char + 1:] if c.timestamps), None)
    end = nxt if nxt is not None else (ch.sentence_end_ts or start + 1000)
    a, b = int(start / 1000 / hop), int(end / 1000 / hop)
    gap = _longest_gap(db[a:b + 1] > thr)
    if gap is None:
        return None
    return max(start + 150, int((a + gap[0]) * hop * 1000) + 120)


# --------------------------------------------------------------------------- edits
def _copy_char_timing(dst, src) -> None:
    """Timing of one character onto its rebuilt counterpart (same text position)."""
    ts = list(src.timestamps or [])
    if len(ts) > dst.check_count:
        dst.set_check_count(len(ts))  # keep every checkpoint of the old timing
    while 0 < len(ts) < dst.check_count:
        ts.append(ts[-1])
    dst.timestamps = ts
    dst.is_sentence_end = src.is_sentence_end
    dst.sentence_end_ts = src.sentence_end_ts
    dst.linked_to_next = src.linked_to_next
    if dst.has_ruby and dst.ruby is not None:
        dst.ruby.timestamps = list(ts)


def _port_line_timing(old, new, prefix: int = 0) -> None:
    """Port a rebuilt line's timing from the old one: characters before the edit
    point keep their times; the rest are spread linearly (by check count, in
    order) over the old tail's [first timestamp, line end]."""
    oc, nc = old.characters, new.characters
    if len(oc) == len(nc):  # equal length: every character keeps its time
        for d, s in zip(nc, oc):
            _copy_char_timing(d, s)
        return
    for k in range(min(prefix, len(oc), len(nc))):
        _copy_char_timing(nc[k], oc[k])
    tail_old = oc[prefix:]
    starts = [t for ch in tail_old for t in (ch.timestamps or [])]
    ends = [ch.sentence_end_ts for ch in oc if ch.is_sentence_end and ch.sentence_end_ts is not None]
    if not starts and not ends:  # untimed line: nothing to port
        return
    if starts:
        t0 = min(starts)
    else:  # pure append at the line end: spread the added characters after the old end
        t0 = max([t for ch in oc for t in (ch.timestamps or [])] + ends)
    t1 = max(starts + ends)
    if t1 <= t0:
        t1 = t0 + 500
    slots = [ch for ch in nc[prefix:] if ch.char.strip()]
    total_w = sum(max(1, ch.check_count) for ch in slots)
    acc = 0
    for ch in slots:
        w = max(1, ch.check_count)
        a = t0 + (t1 - t0) * acc / total_w
        acc += w
        b = t0 + (t1 - t0) * acc / total_w
        n = max(1, ch.check_count)
        ch.timestamps = [int(a + (b - a) * (j + 1) / n) for j in range(n)]
        ch.is_sentence_end = False
        ch.sentence_end_ts = None
    for ch in reversed(nc):
        if ch.char.strip():
            ch.is_sentence_end = True
            ch.sentence_end_ts = t1
            break


def _rebuild_line(project, li: int, text: str, ruby: list) -> None:
    """Replace sentence ``li`` with a fresh build of ``text`` + ``ruby`` spans,
    keeping its id and singer."""
    old = project.sentences[li]
    rebuilt = build_project([{"text": text, "ruby": ruby}]).sentences[0]
    rebuilt.singer_id = old.singer_id
    for ch in rebuilt.characters:
        ch.singer_id = old.singer_id
    rebuilt.id = old.id
    project.sentences[li] = rebuilt
    return old, rebuilt


def _split_reading_over_word(word: str, reading: str, n_chars: int) -> list[str]:
    """Split a word reading into per-character segments (same policy as the
    UtaTen importer: kanji-dictionary split first, even distribution fallback)."""
    if not reading:
        return [""] * n_chars
    parts: list[str] = []
    try:
        from strange_uta_game.backend.infrastructure.parsers.kanji_reading_split import (
            compute_per_kanji_readings,
        )

        parts = [str(p or "") for p in compute_per_kanji_readings(word, reading)[0]]
    except Exception:
        parts = []
    if not parts or "".join(parts) != reading:
        parts = [reading] + [""] * (n_chars - 1)  # 兜底：不丢读音
    parts = parts[:n_chars]
    while len(parts) < n_chars:
        parts.append("")
    return parts


def _apply_word_reading(chars, a: int, b: int, reading: str) -> None:
    """Rewrite the ruby of ``chars[a..b]`` as one word reading (empty = clear).

    Each character keeps its check count / timestamps; only ``ruby.parts`` are
    rebuilt (segment per char, then split over the char's existing checkpoints
    with mora alignment). Kana segments identical to the character itself count
    as "no furigana", same as the UtaTen importer."""
    from strange_uta_game.backend.domain.models import Ruby, RubyPart

    word = "".join(chars[i].char for i in range(a, b + 1))
    segs = _split_reading_over_word(word, reading, b - a + 1)
    for off, ci in enumerate(range(a, b + 1)):
        ch = chars[ci]
        seg = (segs[off] or "").strip()
        if not seg or (seg == ch.char and _is_kana(seg)):
            ch.ruby = None
            continue
        parts = [seg] if ch.check_count <= 0 else _split_ruby_parts(seg, ch.check_count)
        ch.set_ruby(Ruby(parts=[RubyPart(text=p) for p in parts]))


def _split_ruby_parts(text: str, count: int) -> list[str]:
    from strange_uta_game.backend.domain.models import get_ruby_pause_char
    from strange_uta_game.backend.infrastructure.parsers.inline_format import (
        split_ruby_for_checkpoints,
    )

    try:
        parts = [str(p) for p in split_ruby_for_checkpoints(text, count)]
    except Exception:
        parts = []
    if len(parts) != count:
        pause = get_ruby_pause_char()
        parts = ([text] + [pause] * (count - 1))[:count]
    return parts


def apply_edits(project, edits: list[dict]) -> list[str]:
    """Deterministic timing edits used by the review page and by the agent.

    ops: shift_lines {lines, ms} · shift_all {ms} · split_line {line, char} (char = first character of
    the new line; timing kept) · smooth {lines?, strength?=0.5, max_ms?=80}
    (even wipe speed inside phrases) · set_line_span {line, start, end}
    (seconds; rescales the line linearly) · set_char {line, char, cp?, t} ·
    shift_chars {line, chars?: [first, last] 0-based inclusive, ms} (move a few characters of one
    line: their checkpoints + release; e.g. dragged in the review page) ·
    set_check_count {line, char, count} (grow or shrink a character's checkpoints; needed before
    writing several checkpoints into one character, e.g. sweeping a multi-glyph Latin word;
    count 0 = clear, ruby degrades to the Nicokara no-mora form) ·
    set_line_end {line, t} · set_pause {line, char, t|None} ·
    set_singer {lines, singer (id or name), chars?: [first, last]} (chars = 0-based, inclusive:
    only that part of the line, e.g. a trio entering mid-line) · add_singer {name, color} ·
    set_text {line, text} (equal length → same times; length change → chars before the edit keep
    theirs, the rest spread linearly over the line's old span; ruby spans shift / truncate) ·
    set_ruby {line, ruby: [[start, end, reading]] | inline: "漢字(かな)"} (rebuilds the line;
    timing is kept when the text is unchanged, otherwise realign it afterwards) ·
    set_word_links {line, chars: [first, last]} (0-based inclusive: make that run one word /
    ruby group — merge; call per part to split) · set_word_ruby {line, chars: [first, last],
    reading} (rewrite that word's reading, "" clears the furigana; timestamps and check
    counts are left untouched) · word_level {line|lines|from-to?, } (western text: make every
    whitespace-delimited word one group with a single checkpoint on the word's first character —
    the review page then edits whole words instead of single letters)
    """
    log = []
    sentences = project.sentences
    for ed in edits:
        op = ed.get("op")
        if op == "shift_all":
            for s in sentences:
                _shift_sentence(s, int(ed["ms"]))
            log.append(f"整体平移 {ed['ms']} ms")
        elif op == "shift_lines":
            for li in _line_list(ed, len(sentences)):
                _shift_sentence(sentences[li], int(ed["ms"]))
            log.append(f"第 {_fmt_lines(ed)} 行平移 {ed['ms']} ms")
        elif op == "set_line_span":
            s = sentences[int(ed["line"])]
            times = [t for ch in s.characters for t in ch.timestamps]
            ends = [ch.sentence_end_ts for ch in s.characters if ch.sentence_end_ts is not None]
            if not times:
                # untimed line (e.g. an English line the recognizer missed): distribute the
                # characters evenly over the span — an LRC anchor, not a real alignment
                new_a, new_b = int(float(ed["start"]) * 1000), int(float(ed["end"]) * 1000)
                chars = [ch for ch in s.characters if ch.char.strip()]
                if not chars:
                    continue
                step = max(1, (new_b - new_a) / len(chars))
                for k, ch in enumerate(chars):
                    ch.timestamps = [int(new_a + k * step)]
                    ch.is_sentence_end = False
                    ch.sentence_end_ts = None
                chars[-1].is_sentence_end = True
                chars[-1].sentence_end_ts = new_b
                log.append(f"第 {int(ed['line']) + 1} 行无时间戳，在 {ed['start']}–{ed['end']} 秒内均分（参考歌词锚点）")
                continue
            old_a, old_b = min(times), max(times + ends)
            new_a, new_b = int(float(ed["start"]) * 1000), int(float(ed["end"]) * 1000)
            scale = (new_b - new_a) / max(1, old_b - old_a)
            for ch in s.characters:
                ch.timestamps = [int(new_a + (t - old_a) * scale) for t in ch.timestamps]
                if ch.sentence_end_ts is not None:
                    ch.sentence_end_ts = int(new_a + (ch.sentence_end_ts - old_a) * scale)
            log.append(f"第 {int(ed['line']) + 1} 行时间范围设为 {ed['start']}–{ed['end']} 秒")
        elif op == "set_check_count":
            ch = sentences[int(ed["line"])].characters[int(ed["char"])]
            old = ch.check_count
            want = int(ed["count"])
            if want != old:
                # grows (extra checkpoints for a multi-mora char) or shrinks (merge ruby tail;
                # 0 = Nicokara no-mora form, ruby text kept) — the domain setter owns both
                ch.set_check_count(want, force=True, ruby_split_mode="direct")
                log.append(f"第 {int(ed['line']) + 1} 行第 {int(ed['char']) + 1} 字节奏点 {old} → {want}")
        elif op == "add_checkpoint":
            # append one rhythm checkpoint (server-relative: ±1 is resolved here, so a
            # stale client view can never corrupt the count). ``t`` = where it lands.
            ch = sentences[int(ed["line"])].characters[int(ed["char"])]
            old = ch.check_count
            if old < 16:
                ch.set_check_count(old + 1, force=True, ruby_split_mode="direct")
                ms = int(float(ed["t"]) * 1000)
                if old < len(ch.timestamps):
                    ch.timestamps[old] = ms
                else:
                    ch.add_timestamp(ms, old)
                log.append(f"第 {int(ed['line']) + 1} 行第 {int(ed['char']) + 1} 字节奏点 {old} → {old + 1}")
        elif op == "remove_checkpoint":
            ch = sentences[int(ed["line"])].characters[int(ed["char"])]
            old = ch.check_count
            if old > 1:  # 0 is the no-mora form — only clearCPs goes there
                ch.set_check_count(old - 1, force=True, ruby_split_mode="direct")
                log.append(f"第 {int(ed['line']) + 1} 行第 {int(ed['char']) + 1} 字节奏点 {old} → {old - 1}")
        elif op == "word_level":
            # 西洋语按「单词」成组：一个词 = 一段非空白字（连同紧随其后的空白）＝ 一个检查点。
            # 词首字保留自己的点亮时刻，词内其余字不再单独点亮 —— 于是复核页的
            # 词轨 / 字块轨都是「一词一块」，可以整词拖；引擎按组几何连续擦除，
            # 而不是逐字母跳节拍（英文一行十几二十个字母节拍根本没法微调）。
            # lines / line / from 都可指定范围，缺省 = 全片。
            targets = _line_list(ed, len(sentences)) if ("line" in ed or "lines" in ed or "from" in ed) \
                else list(range(len(sentences)))
            n_word = n_char = 0
            for li in targets:
                chars = sentences[li].characters
                groups, i, n = [], 0, len(chars)
                while i < n:
                    if not (chars[i].char or "").strip():
                        i += 1
                        continue
                    j = i
                    while j + 1 < n and (chars[j + 1].char or "").strip():
                        j += 1
                    # 词后的空白并入同一个词，这样空格不会自成一块
                    b = j + 1 if j + 1 < n and not (chars[j + 1].char or "").strip() else j
                    groups.append((i, b))
                    i = b + 1
                for a, b in groups:
                    if not chars[a].timestamps:
                        continue  # 未打轴的行原样保留
                    for k in range(a, b):
                        chars[k].linked_to_next = True
                    chars[b].linked_to_next = False
                    if chars[a].check_count != 1:
                        chars[a].set_check_count(1, force=True, ruby_split_mode="direct")
                    chars[a].timestamps = chars[a].timestamps[:1]
                    for k in range(a + 1, b + 1):
                        if chars[k].check_count:
                            chars[k].set_check_count(0, force=True, ruby_split_mode="direct")
                        chars[k].timestamps = []
                    n_word += 1
                    n_char += b - a
                # 行尾那个字必须留一个检查点（= 行尾释放时刻）：复核页的行尾手柄
                # 靠「字有节拍 → c.e 才读得到 sentence_end_ts」才能拖动拉长 / 缩短。
                # 但**不能**把它设在 sentence_end_ts 上 —— 那样这个字的窗口宽度为 0，
                # 走字擦到它就变成最后一帧瞬间变色。按词内字数分成等宽格子，让它
                # 只吃最后一格，擦除前沿才能一路扫过去。
                tail_i = next((i for i in range(len(chars) - 1, -1, -1) if chars[i].is_sentence_end), None)
                if tail_i is not None and chars[tail_i].sentence_end_ts is not None:
                    tch = chars[tail_i]
                    if tch.check_count != 1:
                        tch.set_check_count(1, force=True, ruby_split_mode="direct")
                    se = int(tch.sentence_end_ts)
                    w0 = tail_i
                    while w0 > 0 and chars[w0 - 1].linked_to_next:
                        w0 -= 1
                    span = (se - int(chars[w0].timestamps[0])) if chars[w0].timestamps else 0
                    cnt = sum(1 for c in chars[w0:tail_i + 1] if (c.char or "").strip())
                    if span > 0 and cnt > 1:
                        tch.timestamps = [max(int(chars[w0].timestamps[0]) + 1,
                                              int(round(se - span / cnt)))]
                    else:
                        tch.timestamps = [se]
                    tch.linked_to_next = False
            log.append(f"{n_word} 个词按单词成组（合并 {n_char} 个字节点拍）")
        elif op == "set_word_links":
            # 注音↔歌词对应关系：把字区间 [a..b] 定义为一个词（连词链）。
            # 只动 linked_to_next —— 读音仍挂在各字自己的 ruby 上（词读音 =
            # 组内读音相接），已有时间戳不受影响；合并 / 拆分都是本 op。
            li = int(ed["line"])
            a, b = int(ed["chars"][0]), int(ed["chars"][1])
            chars = sentences[li].characters
            if not 0 <= a <= b < len(chars):
                raise ValueError(f"第 {li + 1} 行词范围越界：{a}-{b}")
            for i in range(a, b):
                chars[i].linked_to_next = True
            chars[b].linked_to_next = False
            # 拆分时新词首字通常是 word_level 清空过的（无检查点）——不补一个的话
            # 走字会一路扫过词边界，看起来像“没切开”
            added = _word_head_cp(chars, b)
            log.append(f"第 {li + 1} 行第 {a + 1}–{b + 1} 字并为一个词"
                       + (f"（新词首字补检查点 {added / 1000:.3f} 秒）" if added is not None else ""))
        elif op == "set_word_ruby":
            # 词级读音编辑：把 [a..b] 的注音整体改写为 reading（空 = 清除注音）。
            # 读音按字切分（字典 → 均分，与 Utaten 导入同口径、经
            # kanji_reading_split），每字再按自己的节奏点数分段；时间戳 /
            # 节奏点数一律不动 —— 「改注音不破坏已细调的时间轴」。
            li = int(ed["line"])
            a, b = int(ed["chars"][0]), int(ed["chars"][1])
            chars = sentences[li].characters
            if not 0 <= a <= b < len(chars):
                raise ValueError(f"第 {li + 1} 行词范围越界：{a}-{b}")
            reading = str(ed.get("reading") or "").strip()
            _apply_word_reading(chars, a, b, reading)
            log.append(f"第 {li + 1} 行第 {a + 1}–{b + 1} 字读音"
                       + (f"改为「{reading}」" if reading else "已清除"))
        elif op == "shift_chars":
            # move some characters of one line (their checkpoints + release), e.g. dragged in the
            # review page's fine-edit strip. Ranges are 0-based inclusive; omitted = whole line
            s = sentences[int(ed["line"])]
            ms = int(ed["ms"])
            rng = ed.get("chars")
            chars = s.characters
            idxs = range(len(chars)) if not rng else \
                range(max(0, int(rng[0])), min(len(chars) - 1, int(rng[1])) + 1)
            for ci in idxs:
                _shift_char(chars[ci], ms)
            spread = "整行" if not rng else (f"第 {int(rng[0]) + 1} 字" if int(rng[0]) == int(rng[1])
                                             else f"第 {int(rng[0]) + 1}–{int(rng[1]) + 1} 字")
            log.append(f"第 {int(ed['line']) + 1} 行{spread}平移 {ms} ms")
        elif op == "set_char":
            ch = sentences[int(ed["line"])].characters[int(ed["char"])]
            cp = int(ed.get("cp", 0))
            ms = int(float(ed["t"]) * 1000)
            if cp >= ch.check_count:
                # writing past a character's capacity silently fails deep in the
                # domain layer; grow it here so callers can just write checkpoints
                ch.set_check_count(cp + 1, force=True, ruby_split_mode="direct")
            if cp < len(ch.timestamps):
                ch.timestamps[cp] = ms
            else:
                ch.add_timestamp(ms, cp)
            log.append(f"第 {int(ed['line']) + 1} 行第 {int(ed['char']) + 1} 字检查点 {cp} 设为 {ed['t']} 秒")
        elif op == "set_line_end":
            s = sentences[int(ed["line"])]
            ms = int(float(ed["t"]) * 1000)
            for ch in reversed(s.characters):
                if ch.is_sentence_end:
                    ch.sentence_end_ts = ms
                    break
            log.append(f"第 {int(ed['line']) + 1} 行结束时间设为 {ed['t']} 秒")
        elif op == "split_line":
            # a line too wide for the screen → two lines, timing kept (spaces at the cut dropped)
            from strange_uta_game.backend.domain.entities import Sentence

            li, at = int(ed["line"]), int(ed["char"])
            s = sentences[li]
            head, tail = list(s.characters[:at]), list(s.characters[at:])
            while head and not head[-1].char.strip():
                head.pop()
            while tail and not tail[0].char.strip():
                tail.pop(0)
            if not head or not tail:
                raise ValueError(f"第 {li + 1} 行无法在第 {at + 1} 字处拆分")
            first = next((t for c in tail for t in c.timestamps), None)
            last = head[-1]
            last.linked_to_next = False
            if not last.is_sentence_end or last.sentence_end_ts is None or (first and last.sentence_end_ts > first):
                last.is_sentence_end = True
                last.sentence_end_ts = first
            s.characters = head
            project.add_sentence(Sentence(singer_id=s.singer_id, characters=tail), after_sentence_id=s.id)
            log.append(f"第 {li + 1} 行在第 {at + 1} 字处拆成两行（时间不变）")
        elif op == "smooth":
            idx = _line_list(ed, len(sentences)) if ("lines" in ed or "line" in ed or "from" in ed) \
                else list(range(len(sentences)))
            k = smooth_wipe(sentences, idx, float(ed.get("strength", 0.5)), int(ed.get("max_ms", 80)),
                            int(ed.get("passes", 2)))
            log.append(f"平滑走字（强度 {ed.get('strength', 0.5)}，最多 {ed.get('max_ms', 80)} ms，"
                       f"{ed.get('passes', 2)} 遍）：{len(idx)} 行中调整了 {k} 个检查点")
        elif op == "set_pause":
            # sung pause / release after a character (SUG is_sentence_end)
            ch = sentences[int(ed["line"])].characters[int(ed["char"])]
            if ed.get("t") is None:
                ch.is_sentence_end = False
                ch.sentence_end_ts = None
                log.append(f"第 {int(ed['line']) + 1} 行第 {int(ed['char']) + 1} 字取消换气点")
            else:
                ch.is_sentence_end = True
                ch.sentence_end_ts = int(float(ed["t"]) * 1000)
                log.append(f"第 {int(ed['line']) + 1} 行第 {int(ed['char']) + 1} 字在 {ed['t']} 秒收音（换气）")
        elif op == "set_text":
            # replace a line's text (review page ✎). Equal length → same times;
            # otherwise chars before the edit keep theirs, the rest are spread
            # linearly over the old tail; ruby spans shift / truncate with the edit
            li = int(ed["line"])
            old = sentences[li]
            old_text = old.text if hasattr(old, "text") else "".join(c.char for c in old.characters)
            new_text = str(ed["text"])
            if not new_text.strip():
                raise ValueError(f"第 {li + 1} 行文本不能为空")
            if new_text == old_text:
                continue
            spans = ruby_spans_from_project(_OneLine(old))[0]
            p = 0
            while p < min(len(old_text), len(new_text)) and old_text[p] == new_text[p]:
                p += 1
            s = 0
            while s < min(len(old_text) - p, len(new_text) - p) \
                    and old_text[len(old_text) - 1 - s] == new_text[len(new_text) - 1 - s]:
                s += 1
            old_end = len(old_text) - s  # edited region: old [p, old_end) → new [p, len(new_text)-s)
            delta = len(new_text) - len(old_text)
            kept = [[a, b, r] for a, b, r in spans if b < p] + \
                   [[a + delta, b + delta, r] for a, b, r in spans if a >= old_end]
            kept.sort(key=lambda x: x[0])
            dropped = len(spans) - len(kept)
            old_s, rebuilt = _rebuild_line(project, li, new_text, kept)
            _port_line_timing(old_s, rebuilt, prefix=p)
            note = f"第 {li + 1} 行文本已更新（时间轴保留）" if delta == 0 else \
                f"第 {li + 1} 行文本已更新：第 {p + 1} 字起的时间按行内原范围重排（建议复查该行）"
            if dropped:
                note += f"；{dropped} 处注音与改动区域重叠被移除"
            log.append(note)
        elif op == "set_ruby":
            # replace readings of one line; timing is kept when the text is unchanged
            li = int(ed["line"])
            old = sentences[li]
            old_text = old.text if hasattr(old, "text") else "".join(c.char for c in old.characters)
            if "inline" in ed:  # UtaTen-style 漢字(かな) from the review page
                raw = str(ed.get("inline") or "").strip()
                if not raw:
                    new = []
                else:
                    from . import lyrics as _lyrics

                    parsed = _lyrics.parse_user_lyrics(raw)
                    if len(parsed) != 1 or parsed[0]["text"] != old_text:
                        raise ValueError(f"第 {li + 1} 行注音与歌词文本不一致："
                                         f"解析得到「{parsed[0]['text'] if parsed else raw}」")
                    new = [[int(a), int(b), str(r)] for a, b, r in parsed[0]["ruby"]]
            else:
                new = [[int(a), int(b), str(r)] for a, b, r in ed["ruby"]]
            spans = ruby_spans_from_project(_OneLine(old))[0]
            for a, b, _r in new:
                spans = [sp for sp in spans if sp[1] < a or sp[0] > b]
            spans = sorted(spans + [sp for sp in new if sp[2]], key=lambda x: x[0])
            old_s, rebuilt = _rebuild_line(project, li, old_text, spans)
            same_shape = len(rebuilt.characters) == len(old_s.characters) and \
                all(d.char == s.char for d, s in zip(rebuilt.characters, old_s.characters))
            if same_shape:
                for d, s2 in zip(rebuilt.characters, old_s.characters):
                    _copy_char_timing(d, s2)
                log.append(f"第 {li + 1} 行读音已更新（时间轴保留）")
            else:
                log.append(f"第 {li + 1} 行读音已更新（需运行 realign --lines {li + 1}）")
        elif op == "add_singer":
            if not any(sg.name == ed["name"] for sg in project.singers):
                from strange_uta_game.backend.domain.entities import Singer

                project.add_singer(Singer(name=ed["name"], color=ed.get("color") or "#FF6B6B", is_default=False))
                log.append(f"新增演唱者 {ed['name']}")
        elif op == "set_singer":
            target = str(ed["singer"])
            by_name = {sg.name: sg.id for sg in project.singers}
            target = by_name.get(target, target)
            if target not in {sg.id for sg in project.singers}:
                raise ValueError(f"没有这个演唱者：{ed['singer']}（先用 add_singer 添加）")
            rng = ed.get("chars")
            for li in _line_list(ed, len(sentences)):
                chars = sentences[li].characters
                if rng:  # part of the line
                    a, b = int(rng[0]), min(len(chars) - 1, int(rng[1]))
                    for ch in chars[a:b + 1]:
                        ch.singer_id = target
                else:
                    sentences[li].singer_id = target
                    for ch in chars:
                        ch.singer_id = target
            part = f"第 {rng[0] + 1}–{rng[1] + 1} 字" if rng else ""
            log.append(f"第 {_fmt_lines(ed)} 行{part}演唱者改为 {ed['singer']}")
        else:
            raise ValueError(f"未知编辑操作：{op}")
    _enforce_monotonic(project)
    return log


class _OneLine:
    """Minimal project-like wrapper so ruby_spans_from_project works on one sentence."""

    def __init__(self, sentence):
        self.sentences = [sentence]


def smooth_wipe(sentences, indices, strength: float = 0.5, max_ms: int = 80, passes: int = 2) -> int:
    """Even out the wipe speed inside continuous phrases (平滑走字).

    Each inner checkpoint moves toward the time that gives a constant wipe speed between its two
    neighbours (positions in character widths, half width for Latin), ``passes`` times by
    ``strength``. Phrase starts / ends, pauses, gaps over 1 s (rests, held notes) stay where they
    are, and no checkpoint moves more than ``max_ms``. Returns how many checkpoints moved."""
    moved = 0
    for li in indices:
        chars = sentences[li].characters
        pts = []  # [t_ms, x, char index, checkpoint index, phrase]
        x, phrase = 0.0, 0
        for ci, ch in enumerate(chars):
            ts = list(ch.timestamps or [])
            for j, t in enumerate(ts):
                pts.append([float(t), x + j / len(ts), ci, j, phrase])
            x += 0.55 if ord((ch.char or " ")[0]) < 0x2E80 else 1.0
            if ch.is_sentence_end and ch.sentence_end_ts is not None:
                phrase += 1
        groups: list[list[int]] = []
        for k, p in enumerate(pts):
            if not groups or p[4] != pts[k - 1][4] or p[0] - pts[k - 1][0] > 1000:
                groups.append([])
            groups[-1].append(k)
        for g in groups:
            if len(g) < 3:
                continue
            orig = [pts[k][0] for k in g]
            xs = [pts[k][1] for k in g]
            t = list(orig)
            for _ in range(passes):
                new = list(t)
                for i in range(1, len(g) - 1):
                    if xs[i + 1] <= xs[i - 1]:
                        continue
                    target = t[i - 1] + (t[i + 1] - t[i - 1]) * (xs[i] - xs[i - 1]) / (xs[i + 1] - xs[i - 1])
                    new[i] = t[i] + strength * (target - t[i])
                t = new
            for i in range(1, len(g) - 1):
                v = min(max(t[i], orig[i] - max_ms), orig[i] + max_ms)
                v = min(max(v, t[i - 1] + 20), orig[i + 1] - 20)
                t[i] = v
                if abs(v - orig[i]) >= 5:
                    _t, _x, ci, j, _p = pts[g[i]]
                    chars[ci].timestamps[j] = int(round(v))
                    moved += 1
    return moved


def _word_head_cp(chars: list, end_index: int) -> int | None:
    """Give the word that starts right after ``end_index`` its own checkpoint.

    Splitting a word inside an already word-level line (``word_level``) leaves the new
    word's first character with ``check_count == 0`` and no timestamps, so the wipe
    simply runs on through the boundary — the split looks like it never happened.
    Interpolate one checkpoint from the neighbouring timed characters so the new word
    really lights up on its own (and can be dragged afterwards).

    Returns the inserted time in ms, or ``None`` when nothing had to be added.
    """
    n = len(chars)
    s = end_index + 1
    while s < n and not (chars[s].char or "").strip():
        s += 1
    if s >= n:
        return None
    head = chars[s]
    if head.check_count and head.timestamps:
        return None

    prev_i, prev_t = -1, None
    for p in range(s - 1, -1, -1):
        ts = [t for t in chars[p].timestamps if t is not None]
        if ts:
            prev_i, prev_t = p, int(ts[-1])
            break
    next_i, next_t = n, None
    for q in range(s + 1, n):
        ts = [t for t in chars[q].timestamps if t is not None]
        if ts:
            next_i, next_t = q, int(ts[0])
            break
    if prev_t is None and next_t is None:
        return None
    if prev_t is not None and next_t is not None:
        span = max(1, next_i - prev_i)
        t = int(prev_t + (next_t - prev_t) * (s - prev_i) / span)
        t = max(prev_t + 1, min(next_t - 1, t))
    elif prev_t is not None:
        t = prev_t + 120 * (s - prev_i)
    else:
        t = max(0, int(next_t) - 120 * (next_i - s))

    if head.check_count != 1:
        head.set_check_count(1, force=True, ruby_split_mode="direct")
    if head.timestamps:
        head.timestamps[0] = t
    else:
        head.add_timestamp(t, 0)
    return t


def _line_list(ed: dict, n: int) -> list[int]:
    if "lines" in ed:
        return [int(i) for i in ed["lines"] if 0 <= int(i) < n]
    if "from" in ed:
        return list(range(int(ed["from"]), min(n, int(ed.get("to", ed["from"])) + 1)))
    return [int(ed["line"])]


def _fmt_lines(ed: dict) -> str:
    if "lines" in ed:
        return ",".join(str(int(i) + 1) for i in ed["lines"])
    if "from" in ed:
        return f"{int(ed['from']) + 1}-{int(ed.get('to', ed['from'])) + 1}"
    return str(int(ed["line"]) + 1)


def _enforce_monotonic(project) -> None:
    """Keep checkpoints non-decreasing inside every line after edits."""
    for s in project.sentences:
        last = -1
        for ch in s.characters:
            fixed = []
            for t in ch.timestamps:
                t = max(t, last)
                fixed.append(t)
                last = t
            ch.timestamps = fixed
            if ch.sentence_end_ts is not None and ch.sentence_end_ts < last:
                ch.sentence_end_ts = last + 50


# --------------------------------------------------------------------------- export
def export_lyrics(project, path: str | Path, fmt: str = "LRC (逐字)") -> Path:
    setup()
    from strange_uta_game.backend.application.export_service import ExportService

    for s in project.sentences:
        for ch in s.characters:
            ch.set_offset(project.global_offset_ms or 0)
    ExportService().export(project, fmt, str(path))
    return Path(path)
