"""Install optional song-alignment candidates without changing the existing AI venv."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import urllib.request

from .align_check import LARGE_MODEL, LARGE_REVISION, MODEL, MUQ_MODEL, MUQ_REVISION, REVISION
from .analysis import ai_python
from .paths import km_home

RUNNER = "36924a823eae724acad1e23abf0957f6dc428316"
QWEN_ID = "Qwen/Qwen3-ForcedAligner-0.6B-hf"
QWEN_REV = "c07281df297b9905d24a508279258cccf987a064"


def fetch(url, path, checksum=None):
    if path.is_file() and (not checksum or hashlib.sha256(path.read_bytes()).hexdigest() == checksum):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(path.suffix + ".part")
    if url.startswith("https://github.com/"):
        mirror = os.environ.get("KM_RELEASE_MIRROR", "https://gh-proxy.com/").rstrip("/")
        url = mirror + "/" + url if mirror else url
    with urllib.request.urlopen(url, timeout=90) as response, part.open("wb") as output:
        shutil.copyfileobj(response, output)
    if checksum and hashlib.sha256(part.read_bytes()).hexdigest() != checksum:
        raise ValueError(f"校验和不匹配：{path.name}")
    part.replace(path)


def install(engine):
    home = km_home()
    qwen = engine == "qwen"
    large = engine == "echora-700m"
    model_dir, model_id, revision = {
        "qwen": ("qwen3-forced-aligner-0.6b", QWEN_ID, QWEN_REV),
        "echora": ("echora/echora-kara-300m", MODEL, REVISION),
        "echora-700m": ("echora/echora-kara-700m-muq", LARGE_MODEL, LARGE_REVISION),
    }[engine]
    model = home / "models" / model_dir
    env = dict(os.environ, HF_HUB_DISABLE_XET="1")
    hf = shutil.which("hf")
    if not hf:
        raise ValueError("未找到 Hugging Face 的 hf CLI")
    subprocess.run(
        [
            hf,
            "download",
            model_id,
            "--revision",
            revision,
            "--max-workers",
            "1",
            "--local-dir",
            str(model),
        ],
        env=env,
        check=True,
    )
    if large:
        subprocess.run(
            [
                hf,
                "download",
                MUQ_MODEL,
                "--revision",
                MUQ_REVISION,
                "--include",
                "config.json",
                "--include",
                "model.safetensors",
                "--max-workers",
                "1",
                "--local-dir",
                str(model.parent / "muq-large-msd-iter"),
            ],
            env=env,
            check=True,
        )
    if qwen:
        subprocess.run(
            [
                str(ai_python()),
                "-c",
                "from transformers.models.qwen3_asr.processing_qwen3_asr import Qwen3ASRProcessor",
            ],
            check=True,
        )
        return str(model)
    runner = home / "tools" / ("echora-kara-" + RUNNER[:7])
    if not runner.is_dir():
        runner.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", str(runner)], check=True)
    current = subprocess.run(["git", "-C", str(runner), "rev-parse", "HEAD"], capture_output=True, text=True)
    if current.stdout.strip() != RUNNER:
        subprocess.run(
            [
                "git",
                "-C",
                str(runner),
                "fetch",
                "--depth",
                "1",
                "https://github.com/hcx-labs/echora-kara.git",
                RUNNER,
            ],
            check=True,
        )
        subprocess.run(["git", "-C", str(runner), "checkout", "--detach", RUNNER], check=True)
    venv = home / "echora_venv"
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file():
        subprocess.run([str(ai_python()), "-m", "venv", str(venv)], check=True)

    def site(executable):
        return subprocess.check_output(
            [str(executable), "-c", "import sysconfig;print(sysconfig.get_path('purelib'))"], text=True
        ).strip()

    (Path(site(python)) / "km_runtime.pth").write_text(
        site(ai_python()) + "\n" + str(runner / "src") + "\n", encoding="utf-8"
    )
    # The two supported languages share the existing torch/transformers/audio runtime.
    packages = [
        "nltk==3.9.1",
        "Janome==0.5.0",
        "pykakasi==2.3.0",
        "pyphen==0.17.2",
        "uroman==1.3.1.1",
        "num2words==0.5.14",
        "jaconv==0.4.0",
        "phonemizer==3.4.0",
        "fasttext-wheel==0.9.2",
        "espeakng-loader",
    ]
    uv = shutil.which("uv")
    installer = (
        [uv, "pip", "install", "--python", str(python)] if uv else [str(python), "-m", "pip", "install"]
    )
    subprocess.run([*installer, *packages], check=True, env=dict(env, UV_CONCURRENT_DOWNLOADS="1"))
    if large:
        # Reuse PyTorch and the audio stack from the AI environment.
        subprocess.run(
            [
                *installer,
                "--no-deps",
                "muq==0.1.0",
                "easydict",
                "nnAudio==0.3.4",
                "x-clip==0.15.0",
                "torch-einops-utils",
                "ftfy",
                "wcwidth",
            ],
            env=dict(env, UV_CONCURRENT_DOWNLOADS="1"),
            check=True,
        )
        subprocess.run([str(python), "-c", "from muq import MuQ"], check=True)
    dictionaries = runner / "src/echora_kara/text/dictionaries"
    fetch(
        "https://github.com/nltk/nltk_data/raw/refs/heads/gh-pages/packages/corpora/cmudict.zip",
        venv / "nltk_data/corpora/cmudict.zip",
        "d07cca47fd72ad32ea9d8ad1219f85301eeaf4568f8b6b73747506a71fb5afd6",
    )
    fetch(
        "https://github.com/Doublevil/JmdictFurigana/releases/latest/download/JmdictFurigana.txt",
        dictionaries / "JmdictFurigana.txt",
    )
    fetch("https://www.edrdg.org/kanjidic/kanjidic2.xml.gz", dictionaries / "kanjidic2.xml.gz")
    fetch(
        "https://dl.fbaipublicfiles.com/fasttext/supervised-models/lid.176.ftz",
        runner / "resources/lid.176.ftz",
        "8f3472cfe8738a7b6099e8e999c3cbfae0dcd15696aac7d7738a8039db603e83",
    )
    return str(model)
