"""CPU Residual CNN using only the public pooled-pilot observation."""
import math
import sys
from pathlib import Path

import torch
from torch import nn

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "signallab-v16-phase1a"))

from receiver import interpolate
from waveform import ACTIVE, N, NumericalFailure


def active_indices():
    return tuple(k + N // 2 for k in ACTIVE)


def features(pilot):
    if not math.isfinite(pilot.noise_variance) or pilot.noise_variance < 0:
        raise ValueError("invalid-public-noise-variance")
    estimate = interpolate(pilot)
    inputs = torch.zeros((4, N), dtype=torch.float32, device="cpu")
    indexes = list(active_indices())
    inputs[0, indexes] = torch.tensor([z.real for z in estimate], dtype=torch.float32)
    inputs[1, indexes] = torch.tensor([z.imag for z in estimate], dtype=torch.float32)
    inputs[2, [p + N // 2 for p in pilot.positions]] = 1
    inputs[3, indexes] = math.log10(max(1e-12, pilot.noise_variance))
    if not inputs.isfinite().all():
        raise NumericalFailure("nonfinite-cnn-input")
    return inputs, estimate


class ResidualBlock(nn.Module):
    def __init__(self):
        super().__init__()
        self.first = nn.Conv1d(32, 32, 3, padding=1)
        self.second = nn.Conv1d(32, 32, 3, padding=1)

    def forward(self, x):
        return x + self.second(torch.relu(self.first(x)))


class ResidualCNN(nn.Module):
    def __init__(self):
        super().__init__()
        self.stem = nn.Conv1d(4, 32, 3, padding=1)
        self.blocks = nn.Sequential(*(ResidualBlock() for _ in range(3)))
        self.head = nn.Conv1d(32, 2, 3, padding=1)
        nn.init.zeros_(self.head.weight)
        nn.init.zeros_(self.head.bias)

    def forward(self, x):
        if (x.ndim != 3 or x.shape[1:] != (4, N) or x.dtype != torch.float32
                or x.device.type != "cpu"):
            raise ValueError("invalid-cnn-input-shape-dtype-or-device")
        if not x.isfinite().all():
            raise NumericalFailure("nonfinite-cnn-input")
        return self.head(self.blocks(torch.relu(self.stem(x))))


def estimate_csi(model, pilot):
    with torch.inference_mode():
        x, ls = features(pilot)
        residual = model(x.unsqueeze(0))[0, :, list(active_indices())]
        if not residual.isfinite().all():
            raise NumericalFailure("nonfinite-cnn-residual")
        corrections = (complex(a, b) for a, b in zip(*residual.tolist()))
        estimate = tuple(h if correction == 0j else h + correction for h, correction in zip(ls, corrections))
        if not all(math.isfinite(v.real) and math.isfinite(v.imag) for v in estimate):
            raise NumericalFailure("nonfinite-cnn-estimate")
        return estimate
