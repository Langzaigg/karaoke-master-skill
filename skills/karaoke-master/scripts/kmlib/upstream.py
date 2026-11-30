"""Install the pinned renderer separately from the skill checkout and AI environment."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

TAG = "v4.5.2.1"
REVISION = "d3945c6d5cdf6796e287b62f0c7c0e3a8bb6ed82"
SUG_REVISION = "6b1cc2db7ea455ef683aedf2f083fc3d2c864e60"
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
    if not (target / "krok_helper/lyrics_timing/src/strange_uta_game").is_dir():
        raise RuntimeError(f"引擎安装目录不完整：{target}")
    if sys.platform == "win32":
        install_skia(home)
    return target


def install_skia(home: Path) -> None:
    target = home / "tools" / TAG
    if (target / SKIA_EXE).is_file():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    base = os.environ.get("KM_RELEASE_MIRROR", "https://gh-proxy.com/").rstrip("/")
    url = (base + "/" if base else "") + REPO + f"/releases/download/{TAG}/KaraokeStudio-windows-app.zip"
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        archive = Path(tmp) / "app.zip"
        digest = hashlib.sha256()
        with urllib.request.urlopen(url, timeout=90) as response, archive.open("wb") as out:
            while chunk := response.read(1024 * 1024):
                out.write(chunk)
                digest.update(chunk)
        with urllib.request.urlopen(url + ".sha256", timeout=45) as response:
            expected = response.read(1024).decode().split()[0]
        if digest.hexdigest() != expected:
            raise RuntimeError("Skia 发行包的 SHA-256 校验失败")
        binaries = Path(tmp) / "sidecar"
        with zipfile.ZipFile(archive) as z:
            for name in z.namelist():
                parts = Path(name).parts
                if not parts or ".." in parts or Path(name).is_absolute():
                    continue
                leaf = parts[-1]
                if (
                    leaf in {SKIA_EXE, "icudtl.dat"}
                    or (len(parts) == 1 and leaf.endswith(".dll"))
                    or name.startswith("qml/Krok/SubtitleSkia/")
                ):
                    z.extract(name, binaries)
        if not (binaries / SKIA_EXE).is_file():
            raise RuntimeError("发行包缺少 Skia 渲染器")
        binaries.rename(target)
