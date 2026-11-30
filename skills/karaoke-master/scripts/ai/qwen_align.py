"""CPU excerpt alignment using the Transformers Qwen3 forced-aligner chat template."""

import json
import sys
from pathlib import Path

import soundfile as sf
import torch
from transformers import AutoModelForTokenClassification, AutoProcessor


def main(work, model_path):
    units = json.loads((work / "units.json").read_text(encoding="utf-8"))
    flat = [word for line in units for word in line]
    samples, sr = sf.read(work / "i.wav", dtype="float32")
    if sr != 16000:
        raise ValueError("需要 16 kHz 单声道人声")
    torch.set_num_threads(2)
    processor = AutoProcessor.from_pretrained(model_path, local_files_only=True)
    model = AutoModelForTokenClassification.from_pretrained(
        model_path, dtype=torch.float32, local_files_only=True
    ).eval()
    # Use the project's alignment units directly: one English word or one Japanese
    # base character. No source timestamps are supplied to the model.
    content = [{"type": "audio", "audio": samples}] + [{"type": "text", "text": w} for w in flat]
    inputs = processor.apply_chat_template(
        [[{"role": "user", "content": content}]], tokenize=True, return_dict=True, return_tensors="pt"
    )
    with torch.inference_mode():
        output = model(**inputs)
    words = processor.decode_forced_alignment(
        output.logits, inputs["input_ids"], [flat], model.config.timestamp_token_id
    )[0]
    offset = 0
    lines = []
    for line in units:
        group = words[offset : offset + len(line)]
        tokens = [
            {
                "text": w["text"],
                "start_ms": round(w["start_time"] * 1000),
                "end_ms": round(w["end_time"] * 1000),
            }
            for w in group
        ]
        lines.append({"start_ms": tokens[0]["start_ms"] if tokens else None, "tokens": tokens})
        offset += len(line)
    (work / "o.alignment.json").write_text(
        json.dumps({"alignment": {"lines": lines}}, ensure_ascii=False), encoding="utf-8"
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
