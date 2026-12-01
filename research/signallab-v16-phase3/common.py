"""Load the accepted Phase 2 inference and scoring functions without fitting."""
import hashlib
import itertools
import json
import math
import statistics
import sys
from pathlib import Path

import torch

HERE = Path(__file__).resolve().parent
PHASE2 = HERE.parent / "signallab-v16-phase2"
ARCHIVE = PHASE2 / "run-01"
CHECKPOINT = "fa60d0ea5531deee4c9d0e6994f968a8a8772c863e5ec5a73633e99203400f65"
PRIOR = "7f5ccb5f823d511f20ecda7732ffabc144d5b94c69a64556c20c46d122681bb3"
sys.path.insert(0, str(PHASE2))

from experiment import ALL_METHODS, configure, file_sha, load, model_from_plan, read_plan
from experiment import csi_digest, dft_ls, estimate_csi, interpolate, lmmse, Prior


def frozen():
    plan, plan_hash = read_plan()
    configure(plan)
    selected = load(ARCHIVE / "selected.json")
    if (selected["epoch"], selected["plan_sha256"], selected["sha256"], selected["prior_sha256"]) != (
        11, plan_hash, CHECKPOINT, PRIOR
    ):
        raise ValueError("phase2-selection-drift")
    state, trained_prior = (
        ARCHIVE / "epoch-11.pt", ARCHIVE / "lmmse-training-only.pt"
    )
    if file_sha(state) != CHECKPOINT or file_sha(trained_prior) != PRIOR:
        raise ValueError("phase2-artifact-drift")
    with torch.inference_mode():
        model = model_from_plan(plan)
        model.load_state_dict(torch.load(state, map_location="cpu", weights_only=True)["model"])
        model.eval()
    saved = torch.load(trained_prior, map_location="cpu", weights_only=True)
    if saved["groups"] != 2048 or saved["shrinkage"] != 0.05:
        raise ValueError("phase2-prior-drift")
    prior = Prior(tuple(saved["mean"].tolist()), tuple(map(tuple, saved["covariance"].tolist())))
    return plan, model, prior


def estimators(truth, pilot, cnn, prior):
    return dict(zip(ALL_METHODS, (lambda: truth.csi, lambda: interpolate(pilot),
                                  lambda: dft_ls(pilot), lambda: lmmse(pilot, prior),
                                  lambda: estimate_csi(cnn, pilot))))


def observation_sha(observation):
    return csi_digest(tuple(itertools.chain.from_iterable(observation.grids)))


def rows(path):
    with path.open(encoding="utf8") as stream:
        return [json.loads(line) for line in stream]


def file_identity(data):
    return hashlib.sha256(data).hexdigest()


def evm_distribution(methods):
    per_frame = [math.sqrt(m["evm_sse"] / m["evm_energy"])
                 for m in methods if m["evm_energy"] > 0]
    ordered = sorted(per_frame)
    den = sum(m["evm_energy"] for m in methods)
    q = lambda p: ordered[math.ceil(p * len(ordered)) - 1] if ordered else None
    return dict(frames=len(methods), finite_frames=len(ordered),
                median=statistics.median(ordered) if ordered else None,
                p90=q(.90), p95=q(.95), p99=q(.99), maximum=q(1),
                aggregate=math.sqrt(sum(m["evm_sse"] for m in methods) / den) if den else None)
