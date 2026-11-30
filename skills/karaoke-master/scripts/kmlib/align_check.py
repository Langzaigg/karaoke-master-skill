"""Compare an Echora Kara excerpt against the project's existing timing, without editing it."""

import os
import re
import statistics
import subprocess
import tempfile
from pathlib import Path

from .jobstore import read_json, write_json
from .paths import ffmpeg_exe, km_home

MODEL = "hcxlabs/echora-kara-300m"
REVISION = "cc20890f098cb4f289eabf4c9124635828dfd421"
LARGE_MODEL = "hcxlabs/echora-kara-700m-muq"
LARGE_REVISION = "7c0cda150c8be886ed5ff2f903460f112cf4c7a2"
MUQ_MODEL = "OpenMuQ/MuQ-large-msd-iter"
MUQ_REVISION = "0562a57814f6f8bbd9fdea0a25921a2fce1a841a"
WORD = re.compile(r"[A-Za-z0-9]+(?:['’‘][A-Za-z0-9]+)*")


def _key(text):
    return "".join(c for c in text.casefold() if c.isalnum())


def _reference(line, lang):
    chars = line["chars"]
    if lang == "en":
        spans = [(m.start(), m.group()) for m in WORD.finditer(line["text"])]
    else:
        spans = []
        pos = 0
        for char in chars:
            if _key(char["c"]):
                spans.append((pos, char["c"]))
            pos += len(char["c"])
    starts = {}
    pos = 0
    for char in chars:
        starts[pos] = char.get("s")
        pos += len(char["c"])
    return [(pos, text, starts[pos]) for pos, text in spans if starts.get(pos) is not None]


def _ruby_text(line, spans):
    text = line["text"]
    for a, b, reading, *_ in reversed(spans):
        if reading:
            text = text[:a] + "{" + text[a : b + 1] + "|" + reading + "}" + text[b + 1 :]
    return text


def english_ops(report, view):
    """Propose ordinary, undoable km edit operations for a fully matched English excerpt."""
    if report["language"] != "en":
        raise ValueError("逐词编辑只适用于英文；日文请按读音和节奏点复核")
    edits = []
    for row in report["lines"]:
        idx = row["line"] - 1
        current = view["lines"][idx]
        groups = list(WORD.finditer(current["text"]))
        tokens = []
        acoustic = iter(row["tokens"])
        for group in groups:
            joined = ""
            target = _key(group.group())
            word = None
            while joined != target:
                part = next(acoustic, None)
                if part is None:
                    raise ValueError(f"第 {idx+1} 行模型输出缺词")
                joined += _key(part["text"])
                if not target.startswith(joined):
                    raise ValueError(f"第 {idx+1} 行词序不一致，无法生成整词编辑")
                if word is None:
                    word = dict(part)
                word["end_ms"] = part["end_ms"]
            tokens.append(word)
        if current["text"] != row["text"] or not groups or next(acoustic, None) is not None:
            raise ValueError(f"第 {idx+1} 行歌词已变化或模型输出多词")
        positions = {}
        offset = 0
        for ci, char in enumerate(current["chars"]):
            positions[offset] = ci
            offset += len(char["c"])
        start = report["window"][0]
        heads = [round(start + t["start_ms"] / 1000, 3) for t in tokens]
        end = round(start + tokens[-1]["end_ms"] / 1000, 3)
        if any(b <= a for a, b in zip(heads, heads[1:] + [end])):
            raise ValueError(f"第 {idx+1} 行预测时间重叠，需要手工审阅")
        edits.append({"op": "set_line_span", "line": idx, "start": heads[0], "end": end})
        edits.extend(
            {"op": "set_char", "line": idx, "char": positions[word.start()], "t": t}
            for word, t in zip(groups, heads)
        )
        edits.append({"op": "set_line_end", "line": idx, "t": end})
        edits.append({"op": "word_level", "line": idx})
    return edits


def compare(
    store, first, last, out, window=None, engine="echora", ops_out=None, *, context_lines=0, sug_ruby=False
):
    job = store.load()
    from . import sugbridge
    import hashlib

    sug = store.abs("timing/project.sug")
    project = None
    if sug.is_file():
        project = sugbridge.load_project(sug)
        lines = sugbridge.project_view(project)["lines"]
        reference_hash = hashlib.sha256(sug.read_bytes()).hexdigest()
    else:
        lines = read_json(store.abs("timing/timed.json"))["lines"]
        reference_hash = None
    if not 1 <= first <= last <= len(lines):
        raise ValueError("行号超出工程范围")
    if context_lines < 0:
        raise ValueError("上下文行数须大于等于零")
    lo, hi = max(0, first - 1 - context_lines), min(len(lines), last + context_lines)
    selected = lines[lo:hi]
    lang = (job["song"].get("language") or "ja").split("-")[0]
    if lang not in ("en", "ja"):
        raise ValueError("目前抽查支持日文和英文")
    start, end = (
        window
        if window
        else (
            max(0, selected[0]["start"] - 1.25),
            min(job["media"]["source"]["duration"], selected[-1]["end"] + 1.25),
        )
    )
    if not 0 <= start < end <= job["media"]["source"]["duration"]:
        raise ValueError("音频窗口超出素材范围")
    if window and context_lines and (start > selected[0]["start"] or end < selected[-1]["end"]):
        raise ValueError("指定的音频窗口未覆盖所选上下文行")
    home = km_home()
    envdir = home / "echora_venv"
    python = Path(
        os.getenv("KM_ECHORA_PYTHON", envdir / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
    )
    model = Path(os.getenv("KM_ECHORA_MODEL", home / "models/echora/echora-kara-300m"))
    model_id = MODEL
    revision = REVISION
    if engine == "echora-700m":
        model = Path(os.getenv("KM_ECHORA_700M_MODEL", home / "models/echora/echora-kara-700m-muq"))
        muq = Path(os.getenv("KM_MUQ_MODEL", home / "models/echora/muq-large-msd-iter"))
        model_id, revision = LARGE_MODEL, LARGE_REVISION
        if not (muq / "model.safetensors").is_file():
            raise ValueError(f"缺少 700M 的 MuQ 音乐编码器：{muq}")
    if engine == "qwen":
        from .analysis import ai_python

        python = ai_python()
        model = Path(os.getenv("KM_QWEN_MODEL", home / "models/qwen3-forced-aligner-0.6b"))
        model_id, revision = "Qwen/Qwen3-ForcedAligner-0.6B-hf", "c07281df297b9905d24a508279258cccf987a064"
    if not python.is_file() or not (model / "model.safetensors").is_file():
        raise ValueError(f"请先安装 {engine} 的模型与运行环境：{model}")
    wav = store.abs(job["media"]["vocals"])
    if sug_ruby:
        if project is None or lang != "ja" or engine == "qwen":
            raise ValueError("--sug-ruby 需要日文 SUG 工程和 Echora 引擎")
        readings = sugbridge.ruby_spans_from_project(project)[lo:hi]
    else:
        by_text = {item["text"]: item.get("ruby") or [] for item in job["lyrics"]["lines"]}
        readings = [by_text.get(line["text"], []) for line in selected]
    dest = Path(out or store.path("analysis", "align_checks", f"{engine}-{first}-{last}.json")).resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        work = Path(tmp)
        subprocess.run(
            [
                ffmpeg_exe(),
                "-loglevel",
                "error",
                "-ss",
                str(start),
                "-i",
                str(wav),
                "-t",
                str(end - start),
                "-ac",
                "1",
                "-ar",
                "16000",
                str(work / "i.wav"),
            ],
            check=True,
        )
        (work / "i.txt").write_text(
            "\n".join(
                _ruby_text(line, spans) if lang == "ja" else line["text"]
                for line, spans in zip(selected, readings)
            ),
            encoding="utf-8",
        )
        env = dict(
            os.environ,
            PYTHONUTF8="1",
            NLTK_DATA=str(envdir / "nltk_data"),
            OMP_NUM_THREADS="2",
            MKL_NUM_THREADS="2",
        )
        if os.name == "nt":
            dll = envdir / "Lib/site-packages/espeakng_loader/espeak-ng.dll"
            if dll.is_file():
                env.setdefault("PHONEMIZER_ESPEAK_LIBRARY", str(dll))
                env.setdefault("ESPEAK_DATA_PATH", str(dll.parent / "espeak-ng-data"))
        cmd = [
            str(python),
            "-m",
            "echora_kara.inference.cli",
            "--path_io",
            str(work),
            "--input_audio",
            "i.wav",
            "--input_text",
            "i.txt",
            "--model",
            "yohane",
            "--hf_model_path",
            str(model),
            "--label_rules",
            "v3-sung",
            "--lang",
            lang,
            "--no-gpu",
            "--head_correct",
            "0",
            "--tail_correct",
            "0",
            "--timing_offset_ms",
            "0",
            "--min_token_ms",
            "100",
            "--min_letter_ms",
            "40",
            "--duration_pace_ratio",
            "0.9",
            "--vocal_activity_weight",
            "2.0",
            "--exact_frame_clock",
            "--blank_free_tokens",
            "--background_decoding",
        ]
        if engine == "echora-700m":
            cmd.extend(["--fusion", "on", "--fusion_model", str(muq), "--inline_backing"])
        if engine == "qwen":
            from .paths import SCRIPTS_DIR

            units = [
                [m.group() for m in WORD.finditer(line["text"])]
                if lang == "en"
                else [c["c"] for c in line["chars"] if _key(c["c"])]
                for line in selected
            ]
            write_json(work / "units.json", units)
            cmd = [str(python), str(SCRIPTS_DIR / "ai/qwen_align.py"), str(work), str(model)]
        run = subprocess.run(
            cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace"
        )
        if run.returncode:
            raise RuntimeError(run.stdout[-3800:])
        document = read_json(work / "o.alignment.json")
        result = document["alignment"]
    rows, matches, eligible = [], [], 0
    if len(result["lines"]) != len(selected):
        raise ValueError("模型输出行数与所选歌词不同")
    for idx, (line, pred) in enumerate(zip(selected, result["lines"]), lo + 1):
        if not first <= idx <= last:
            continue
        text = line["text"]
        positions = {}
        cursor = 0
        for token in pred["tokens"]:
            surface = token["text"]
            pos = text.casefold().find(surface.casefold(), cursor)
            if pos < 0 or not surface:
                continue
            positions[pos] = start + token["start_ms"] / 1000
            cursor = pos + len(surface)
        refs = _reference(line, lang)
        eligible += len(refs)
        words = []
        for pos, word, t in refs:
            if pos in positions:
                delta = round((positions[pos] - t) * 1000)
                words.append(
                    {"text": word, "reference": t, "candidate": round(positions[pos], 3), "delta_ms": delta}
                )
                matches.append(abs(delta))
        rows.append(
            {
                "line": idx,
                "text": text,
                "reference_start": line["start"],
                "candidate_start": round(start + pred["start_ms"] / 1000, 3)
                if pred["start_ms"] is not None
                else None,
                "units": words,
                "tokens": pred["tokens"],
            }
        )
    summary = {
        "matched": len(matches),
        "reference_units": eligible,
        "median_absolute_delta_ms": statistics.median(matches) if matches else None,
        "within_100ms": sum(v <= 100 for v in matches),
        "over_250ms": sum(v > 250 for v in matches),
    }
    report = {
        "model": model_id,
        "default_model_revision": revision,
        "model_path": str(model),
        "language": lang,
        "window": [start, end],
        "scored_lines": [first, last],
        "inference_lines": [lo + 1, hi],
        "sug_ruby": sug_ruby,
        "audio": str(wav),
        "reference": "已有工程时间轴；差值不是人工真值误差",
        "reference_sug_sha256": reference_hash,
        "token_time_origin": "截取窗口起点",
        "summary": summary,
        "lines": rows,
    }
    if engine == "echora-700m":
        config = document["diagnostics"]["inference_config"]
        if config.get("fusion") != "on" or config.get("fusion_model") != str(muq):
            raise RuntimeError("700M 输出未确认已开启所选 MuQ 编码器")
        report["fusion"] = {"mode": "on", "model": MUQ_MODEL, "revision": MUQ_REVISION, "path": str(muq)}
    write_json(dest, report)
    if ops_out:
        write_json(Path(ops_out), english_ops(report, {"lines": lines}))
    return {"report": str(dest), **summary}
