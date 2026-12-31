"""Install the pinned renderer separately from the skill checkout and AI environment."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

TAG = "v5.1.1"
REVISION = "6fa14cf516d3935a1c927f94d262b4855491c557"
SUG_REVISION = "830b5837928333b63d85236a4fe9853ba36baa2c"
WINDOWS_ZIP_SHA256 = "bd9efebfb2ed7d52997c6501264973c66ab80c7b0fced181ced0f8eb014b02d6"
REPO = "https://github.com/karaoke-studio/karaoke-studio"
SKIA_EXE = "krok_skia_subtitle_renderer.exe"


def engine_dir(home: Path) -> Path:
    return home / "engine" / TAG


def install(home: Path) -> Path:
    target = engine_dir(home)
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            checkout = Path(tmp) / "repo"
            subprocess.run(
                [
                    "git",
                    "clone",
                    "--depth",
                    "1",
                    "--branch",
                    TAG,
                    "--filter=blob:none",
                    "--sparse",
                    REPO + ".git",
                    str(checkout),
                ],
                check=True,
            )
            subprocess.run(["git", "-C", str(checkout), "sparse-checkout", "set", "krok_helper"], check=True)
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(checkout),
                    "submodule",
                    "update",
                    "--init",
                    "--depth",
                    "1",
                    "krok_helper/lyrics_timing",
                ],
                check=True,
            )
            for path, expected in (
                (checkout, REVISION),
                (checkout / "krok_helper/lyrics_timing", SUG_REVISION),
            ):
                actual = subprocess.check_output(
                    ["git", "-C", str(path), "rev-parse", "HEAD"], text=True
                ).strip()
                if actual != expected:
                    raise RuntimeError(f"引擎版本校验失败：{actual}")
            checkout.rename(target)
    if (not (target / "krok_helper/lyrics_timing/src/strange_uta_game").is_dir()
            or not (target / "krok_helper/subtitle_render/domain/role_effects.py").is_file()):
        raise RuntimeError(f"引擎安装目录不完整：{target}")
    if sys.platform == "win32":
        install_skia(home)
    return target


def extract_skia(archive: Path, target: Path) -> None:
    """Read only the standalone renderer, its runtime and the QML plugin from the x64 release."""
    digest = hashlib.sha256()
    with archive.open("rb") as src:
        while chunk := src.read(1024 * 1024):
            digest.update(chunk)
    if digest.hexdigest() != WINDOWS_ZIP_SHA256:
        raise RuntimeError("Skia 发行包的 SHA-256 校验失败")
    root = "Lin-K Lyrics/"
    qml = "qml/Krok/SubtitleSkia/"
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp, zipfile.ZipFile(archive) as z:
        binaries = Path(tmp) / "sidecar"
        for name in z.namelist():
            if not name.startswith(root) or name.endswith("/"):
                continue
            part = name[len(root):]
            if part.startswith("_internal/krok_helper/" + qml):
                part = part[len("_internal/krok_helper/"):]
            elif "/" in part or not (part in (SKIA_EXE, "icudtl.dat") or part.endswith(".dll")):
                continue
            path = (binaries / part).resolve()
            if binaries.resolve() not in path.parents:
                raise RuntimeError("发行包包含无效路径")
            path.parent.mkdir(exist_ok=True, parents=True)
            with z.open(name) as src, path.open("wb") as out:
                shutil.copyfileobj(src, out)
        if not all((binaries / p).is_file() for p in (SKIA_EXE, "icudtl.dat", qml + "qmldir")):
            raise RuntimeError("发行包缺少 Skia 渲染器或 QML 组件")
        binaries.rename(target)


def install_skia(home: Path) -> None:
    target = home / "tools" / TAG
    if (target / SKIA_EXE).is_file():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    base = os.environ.get("KM_RELEASE_MIRROR", "https://gh-proxy.com/").rstrip("/")
    url = (base + "/" if base else "") + REPO + f"/releases/download/{TAG}/KaraokeStudio-windows.zip"
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        archive = Path(tmp) / "app.zip"
        with urllib.request.urlopen(url, timeout=90) as response, archive.open("wb") as out:
            shutil.copyfileobj(response, out)
        extract_skia(archive, target)
