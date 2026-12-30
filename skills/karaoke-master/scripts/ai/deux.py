"""Mel-Band RoFormer Deux inference for the pinned two-stem checkpoint.

The compute interpreter needs PyTorch and NumPy. FFT and complex mask
reconstruction stay on CPU so accelerators only need real-valued operators.
"""
from __future__ import annotations

import math
from pathlib import Path

import torch
import torch.nn.functional as F

RATE = 44100
WINDOW = 573300
HOP = WINDOW // 2


def mel_bands():
    """Positive support of 60 triangular Slaney filters, including DC and Nyquist."""
    log_step = math.log(6.4) / 27
    last = 15 + math.log((RATE / 2) / 1000) / log_step
    edges = []
    for i in range(62):
        mel = last * i / 61
        hz = mel * 200 / 3 if mel < 15 else 1000 * math.exp(log_step * (mel - 15))
        edges.append(math.ceil(hz * 2048 / RATE))
    edges[-1] = 1025
    return list(zip(edges, edges[2:]))


class Deux:
    def __init__(self, path: Path, device: str):
        self.device = torch.device(device)
        self.bands = mel_bands()
        self.weights = torch.load(path, weights_only=True, map_location="cpu")
        for key, value in self.weights.items():
            self.weights[key] = value.to(device=self.device, dtype=torch.float32)
        self.window = torch.hann_window(2048)
        self.divisor = torch.zeros(1025, 1, 1, 1)
        for lo, hi in self.bands:
            self.divisor[lo:hi] += 1
        if not self.divisor.min() or len(self.weights) != 1188:
            raise ValueError("Deux 模型结构与预期不符")

    def _linear(self, x, key):
        return F.linear(x, self.weights[key + ".weight"], self.weights.get(key + ".bias"))

    def _norm(self, x, key):
        return F.normalize(x, dim=-1) * math.sqrt(x.shape[-1]) * self.weights[key + ".gamma"]

    def _block(self, x, key):
        """One factorized attention block. Never split a sequence across batches."""
        att = key + ".layers.0.0"
        ff = key + ".layers.0.1.net"
        length = x.shape[1]
        positions = torch.arange(length, dtype=torch.float32, device=self.device)
        angles = torch.outer(positions, self.weights[att + ".rotary_embed.freqs"]).repeat_interleave(2, dim=-1)
        cos, sin = angles.cos(), angles.sin()

        def rotate(v):
            other = torch.stack((-v[..., 1::2], v[..., ::2]), -1).flatten(-2)
            return v * cos + other * sin

        # Limit temporary attention matrices on backends without fused SDPA.
        batch = min(192, max(1, 12_000_000 // (8 * length * length)))
        pieces = []
        for part in x.split(batch):
            z = self._norm(part, att + ".norm")
            qkv = self._linear(z, att + ".to_qkv").view(len(z), length, 3, 8, 64)
            q, k, v = qkv.permute(2, 0, 3, 1, 4).unbind(0)
            h = F.scaled_dot_product_attention(rotate(q), rotate(k), v)
            gates = self._linear(z, att + ".to_gates").sigmoid().transpose(1, 2).unsqueeze(-1)
            h = (h * gates).transpose(1, 2).reshape(len(z), length, -1)
            y = part + self._linear(h, att + ".to_out.0")
            z = self._linear(self._norm(y, ff + ".0"), ff + ".1")
            pieces.append(self._norm(y + self._linear(F.gelu(z), ff + ".4"), key + ".norm"))
        return torch.cat(pieces, dim=0)

    @torch.inference_mode()
    def __call__(self, audio, stems=(0, 1)):
        """Input [2, samples] at 44.1 kHz. Outputs vocals (0) and/or instrumental (1)."""
        spec = torch.stft(audio, 2048, 441, window=self.window, return_complex=True)
        features = torch.view_as_real(spec).permute(2, 1, 0, 3).contiguous().to(self.device)
        bands = []
        for i, (lo, hi) in enumerate(self.bands):
            key = f"band_split.to_features.{i}"
            z = self._norm(features[:, lo:hi].flatten(1), key + ".0")
            bands.append(self._linear(z, key + ".1"))
        x = torch.stack(bands, dim=0)
        for layer in range(12):
            x = self._block(x, f"layers.{layer}.0")
            x = self._block(x.transpose(0, 1), f"layers.{layer}.1").transpose(0, 1)
        result = []
        for stem in stems:
            masks = []
            for i, band in enumerate(x):
                key = f"mask_estimators.{stem}.to_freqs.{i}.0"
                z = self._linear(band, key + ".0").tanh()
                z = self._linear(z, key + ".2").tanh()
                masks.append(F.glu(self._linear(z, key + ".4"), dim=-1))
            frames = spec.shape[-1]
            values = torch.cat(masks, dim=1).cpu().reshape(frames, -1, 2, 2)
            combined = torch.zeros(1025, frames, 2, 2)
            at = 0
            for lo, hi in self.bands:
                combined[lo:hi] += values[:, at:at + hi - lo].transpose(0, 1)
                at += hi - lo
            mask = torch.view_as_complex(combined / self.divisor).permute(2, 0, 1)
            result.append(torch.istft(spec * mask, 2048, 441, window=self.window, length=audio.shape[-1]))
        return torch.stack(result)


def separate(audio, output_dir, weights, device, ffmpeg):
    """Write bounded-memory, 50%-overlap stereo tracks, preserving the last sample."""
    import subprocess
    import tempfile
    import wave

    import numpy as np

    torch.set_num_threads(6 if device == "cpu" else 2)
    torch.set_num_interop_threads(1)
    model = Deux(weights, device)
    print(f"provider:{device}", flush=True)
    with tempfile.TemporaryDirectory(dir=output_dir) as work:
        raw = Path(work) / "mix.f32"
        subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-i", audio, "-map", "0:a:0",
                        "-ac", "2", "-ar", str(RATE), "-f", "f32le", str(raw)], check=True)
        n = raw.stat().st_size // 8
        if n == 0:
            raise ValueError("输入没有可用音频")
        total = math.ceil(n / HOP)
        fade = WINDOW // 10
        edge = np.linspace(0, 1, fade, dtype="float32")
        window = np.ones(WINDOW, dtype="float32")
        window[:fade], window[-fade:] = edge, edge[::-1]
        denom = window[:HOP] + window[HOP:]
        dest = [str(Path(output_dir) / f"{kind}.wav") for kind in ("vocals", "instrumental")]
        with raw.open("rb") as source, wave.open(dest[0], "wb") as voc, wave.open(dest[1], "wb") as inst:
            for stream in (voc, inst):
                stream.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
            prev = None
            for k in range(-1, total):
                start = k * HOP
                source.seek(max(0, start) * 8)
                block = np.fromfile(source, dtype="<f4", count=2 * min(WINDOW, n - max(0, start))).reshape(-1, 2)
                left = max(0, -start)
                block = block[:WINDOW - left]
                block = np.pad(block, ((left, WINDOW - len(block) - left), (0, 0)), mode="reflect")
                y = model(torch.from_numpy(block.T.copy())).numpy()
                if not np.isfinite(y).all():
                    raise RuntimeError("分离模型输出包含无效采样")
                if prev is not None:
                    mix = (prev * window[HOP:] + y[:, :, :HOP] * window[:HOP]) / denom
                    for track, stream in zip(mix, (voc, inst)):
                        samples = track[:, :min(HOP, n - start)].T
                        stream.writeframesraw(np.clip(np.rint(samples * 32768), -32768, 32767).astype("<i2").tobytes())
                prev = y[:, :, HOP:].copy()
                print(f"progress:{8 + int(90 * (k + 2) / (total + 1))}:质量档 {k+2}/{total+1} · {device}", flush=True)
    print(f"done:{dest[0]}|{dest[1]}", flush=True)


if __name__ == "__main__":
    import sys
    separate(*sys.argv[1:])
