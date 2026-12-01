"""Registered CPU training and one-time frozen development holdout scoring."""
import argparse
import ctypes
import hashlib
import itertools
import json
import math
import sys
import time
from pathlib import Path
from random import Random

import torch

from model import HERE, ResidualCNN, active_indices, estimate_csi, features

sys.path.insert(0, str(HERE.parent / "signallab-v16-phase1b"))
from baseline import payload_for, score
from receiver import METHODS, Prior, csi_digest, dft_ls, interpolate, lmmse
from waveform import ACTIVE, N, S, Layout, NumericalFailure, pool_pilots, rayleigh_taps
from waveform import Truth, channel_response, expected_energy, simulate, total_eb_noise, transmit, unit_noise

ALL_METHODS = (*METHODS, "residual-cnn")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def file_sha(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def write(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, allow_nan=False, indent=2)
        handle.write("\n")


def record(handle, value):
    handle.write(json.dumps(value, allow_nan=False, separators=(",", ":")) + "\n")
    handle.flush()


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_plan():
    raw = (HERE / "plan.json").read_bytes().replace(b"\r\n", b"\n")
    plan = json.loads(raw)
    for split, limit in (("train", 4096), ("validation", 1024), ("holdout", 1024)):
        spec = plan[split]
        assert spec["frames"] == spec["per_cell"] * len(spec["channels"]) * len(plan["spacings"]) * len(plan["ebn0_db"])
        assert 0 < spec["frames"] <= limit
    assert len({plan[s]["root"] for s in ("train", "validation", "holdout")}) == 3
    assert 0 < plan["optimizer"]["epochs"] <= 20
    assert plan["model"]["parameters"] <= plan["model"]["maximum_parameters"] <= 30000
    assert (plan["fft"], plan["cp"], plan["symbols"], plan["energy"]) == (N, 16, S, "total-eb")
    assert plan["python"] == ".".join(map(str, sys.version_info[:3]))
    assert plan["torch"] == torch.__version__ and torch.version.cuda is None
    return plan, sha(raw)


class ProcessMemory(ctypes.Structure):
    _fields_ = [("size", ctypes.c_ulong), ("faults", ctypes.c_ulong)] + [
        (name, ctypes.c_size_t) for name in
        ("peak", "working", "peak_paged", "paged", "peak_nonpaged", "nonpaged", "page", "peak_page")
    ]


def peak_bytes():
    metrics = ProcessMemory()
    metrics.size = ctypes.sizeof(metrics)
    if not ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.c_void_p(-1), ctypes.byref(metrics), metrics.size):
        raise ctypes.WinError()
    return metrics.peak


def guard(plan, began):
    if time.time() - began >= plan["limits"]["total_wall_seconds"]:
        raise TimeoutError("wall-budget-exceeded")
    if peak_bytes() >= plan["limits"]["process_peak_bytes"]:
        raise MemoryError("peak-working-set-budget-exceeded")


def configure(plan):
    torch.set_num_threads(plan["limits"]["intraop_threads"])
    torch.set_num_interop_threads(plan["limits"]["interop_threads"])
    torch.use_deterministic_algorithms(True)


def frame_keys(plan, split):
    spec = plan[split]
    return itertools.product(spec["channels"], plan["spacings"], plan["ebn0_db"],
                             range(spec["per_cell"]))


def seed(plan, split, key, role):
    encoded = "|".join(map(str, (plan["schema"], split, plan[split]["root"], *key, role))).encode("ascii")
    return int.from_bytes(hashlib.sha256(encoded).digest()[:16], "big")


def parent_id(split, key):
    return "/".join(map(str, (split, *key)))


def inputs(plan, split, key):
    channel, spacing, db, _ = key
    layout = Layout(spacing, plan["cp"])
    taps = ((0, 1 + 0j),) if channel == "awgn" else rayleigh_taps(seed(plan, split, key, "taps"))
    rng = Random(seed(plan, split, key, "payload"))
    virtual = tuple(rng.getrandbits(1) for _ in range(2 * S * N))
    bits = payload_for(layout, virtual)
    noise = unit_noise(S * (N + layout.cp), seed(plan, split, key, "noise"))
    return layout, bits, taps, total_eb_noise(layout, db), noise


def identity(split, key, bits, noise, truth):
    return dict(parent=parent_id(split, key), csi=csi_digest(truth.csi),
                payload=sha(bytes(bits)), noise=csi_digest(noise), channel=key[0])


class SplitAudit:
    def __init__(self):
        self.parents, self.csi, self.payload, self.noise = set(), set(), set(), set()

    def add(self, marker):
        if (marker["parent"] in self.parents or marker["payload"] in self.payload
                or marker["noise"] in self.noise or
                (marker["channel"] != "awgn" and marker["csi"] in self.csi)):
            raise ValueError("duplicate-or-cross-split-sample")
        self.parents.add(marker["parent"])
        self.csi.add(marker["csi"])
        self.payload.add(marker["payload"])
        self.noise.add(marker["noise"])


def training_partition(plan, split, audit, began):
    if split not in ("train", "validation"):
        raise ValueError("holdout-data-forbidden-in-training")
    x, y, labels, manifest = [], [], [], []
    for key in frame_keys(plan, split):
        guard(plan, began)
        layout, bits, taps, n0, noise = inputs(plan, split, key)
        observation, truth, _ = simulate(layout, bits, taps, n0, noise)
        marker = identity(split, key, bits, noise, truth)
        audit.add(marker)
        tensor, _ = features(pool_pilots(observation))
        target = torch.tensor([[z.real for z in truth.csi], [z.imag for z in truth.csi]], dtype=torch.float32)
        x.append(tensor)
        y.append(target)
        labels.append(truth.csi)
        manifest.append(marker)
    assert len(x) == plan[split]["frames"]
    return torch.stack(x), torch.stack(y), labels, manifest


def fit_training_prior(labels, shrinkage):
    data = torch.tensor(labels, dtype=torch.complex128, device="cpu")
    if data.ndim != 2 or data.shape[1] != len(ACTIVE) or len(data) < 2 or not data.isfinite().all():
        raise ValueError("invalid-training-csi")
    mean = data.mean(dim=0)
    centered = data - mean
    covariance = centered.T @ centered.conj() / (len(data) - 1)
    ridge = shrinkage * covariance.diag().real.mean().item()
    cov = (1 - shrinkage) * covariance + ridge * torch.eye(len(ACTIVE), dtype=torch.complex128)
    if not cov.isfinite().all() or not torch.allclose(cov, cov.mH, atol=1e-12, rtol=0):
        raise NumericalFailure("unstable-training-covariance")
    return dict(mean=mean, covariance=cov, groups=len(data), shrinkage=shrinkage)


def loss_for(model, x, y, active):
    values = model(x).index_select(2, active) + x[:, :2].index_select(2, active)
    loss = (values - y).square().sum(dim=1).mean()
    if not loss.isfinite():
        raise NumericalFailure("nonfinite-loss")
    return loss


def model_from_plan(plan):
    torch.manual_seed(plan["model"]["seed"])
    model = ResidualCNN()
    if sum(p.numel() for p in model.parameters()) != plan["model"]["parameters"]:
        raise ValueError("model-parameter-budget-mismatch")
    return model


def validate(model, x, y, step, active, plan, began):
    model.eval()
    total = 0.0
    with torch.inference_mode():
        for start in range(0, len(x), step):
            guard(plan, began)
            xb, yb = x[start:start + step], y[start:start + step]
            total += loss_for(model, xb, yb, active).item() * len(xb)
    return total / len(x)


def train(destination, plan, plan_hash):
    destination.mkdir(exist_ok=False, parents=False)
    began = time.time()
    write(destination / "start.json", dict(started_unix=began, plan_sha256=plan_hash))
    audit = SplitAudit()
    status, problem = "stopped", None
    try:
        with (destination / "training.jsonl").open("x", encoding="utf-8", newline="\n") as log:
            tx, ty, labels, training = training_partition(plan, "train", audit, began)
            vx, vy, _, validation = training_partition(plan, "validation", audit, began)
            write(destination / "train-validation-manifest.json", dict(train=training, validation=validation))
            prior = fit_training_prior(labels, plan["lmmse"]["shrinkage"])
            torch.save(prior, destination / "lmmse-training-only.pt")
            record(log, dict(stage="data", train=len(tx), validation=len(vx), prior_groups=prior["groups"],
                             wall_seconds=time.time() - began, peak_bytes=peak_bytes()))
            model = model_from_plan(plan)
            opt = plan["optimizer"]
            optimizer = torch.optim.AdamW(model.parameters(), lr=opt["lr"], weight_decay=opt["weight_decay"],
                                         betas=tuple(opt["betas"]), eps=opt["epsilon"])
            shuffle = torch.Generator().manual_seed(plan["model"]["shuffle_seed"])
            active = torch.tensor(active_indices(), dtype=torch.long)
            batch = opt["batch"]
            best_loss, patience_reference = math.inf, math.inf
            stale = 0
            selected = None
            stop_reason = "epoch-budget"
            for epoch in range(1, opt["epochs"] + 1):
                model.train()
                total = 0.0
                order = torch.randperm(len(tx), generator=shuffle)
                for update, indexes in enumerate(order.split(batch), 1):
                    guard(plan, began)
                    optimizer.zero_grad(set_to_none=True)
                    loss = loss_for(model, tx[indexes], ty[indexes], active)
                    loss.backward()
                    if any(p.grad is None or not p.grad.isfinite().all() for p in model.parameters()):
                        raise NumericalFailure("missing-or-nonfinite-gradient")
                    optimizer.step()
                    if any(not p.isfinite().all() for p in model.parameters()):
                        raise NumericalFailure("nonfinite-model-parameter")
                    total += loss.item() * len(indexes)
                    record(log, dict(stage="update", epoch=epoch, update=update, loss=loss.item()))
                val_loss = validate(model, vx, vy, batch, active, plan, began)
                if val_loss < best_loss:
                    best_loss = val_loss
                    checkpoint = destination / f"epoch-{epoch:02}.pt"
                    torch.save(dict(model=model.state_dict(), optimizer=optimizer.state_dict(), epoch=epoch),
                               checkpoint)
                    selected = dict(epoch=epoch, validation_mse=val_loss, path=checkpoint.name,
                                    sha256=file_sha(checkpoint))
                if val_loss <= patience_reference - opt["min_delta"]:
                    patience_reference = val_loss
                    stale = 0
                else:
                    stale += 1
                record(log, dict(stage="epoch", epoch=epoch, train_mse=total / len(tx), validation_mse=val_loss,
                                 selected_epoch=selected["epoch"], stale=stale,
                                 wall_seconds=time.time() - began, peak_bytes=peak_bytes()))
                if stale >= opt["patience"]:
                    stop_reason = "validation-patience"
                    break
            guard(plan, began)
            write(destination / "selected.json", dict(**selected, stop_reason=stop_reason, last_epoch=epoch,
                                                       plan_sha256=plan_hash,
                                                       manifest_sha256=file_sha(destination / "train-validation-manifest.json"),
                                                       prior_sha256=file_sha(destination / "lmmse-training-only.pt")))
            status = "complete"
    except BaseException as failure:
        problem = f"{type(failure).__name__}: {failure}"
        raise
    finally:
        write(destination / "training-status.json", dict(status=status, error=problem,
                                                          wall_seconds=time.time() - began, peak_bytes=peak_bytes()))


def evaluate(destination, plan, plan_hash):
    if load(destination / "training-status.json")["status"] != "complete":
        raise ValueError("training-incomplete")
    selected = load(destination / "selected.json")
    checkpoint = destination / selected["path"]
    manifest_path = destination / "train-validation-manifest.json"
    prior_path = destination / "lmmse-training-only.pt"
    if (selected["plan_sha256"] != plan_hash or selected["sha256"] != file_sha(checkpoint)
            or selected["manifest_sha256"] != file_sha(manifest_path)
            or selected["prior_sha256"] != file_sha(prior_path)):
        raise ValueError("changed-frozen-evidence")
    prior_tensors = torch.load(prior_path, map_location="cpu", weights_only=True)
    assert prior_tensors["groups"] == plan["train"]["frames"]
    prior = Prior(tuple(prior_tensors["mean"].tolist()), tuple(map(tuple, prior_tensors["covariance"].tolist())))
    model = model_from_plan(plan)
    model.load_state_dict(torch.load(checkpoint, map_location="cpu", weights_only=True)["model"])
    model.eval()
    manifest = load(manifest_path)
    audit = SplitAudit()
    for marker in manifest["train"] + manifest["validation"]:
        audit.add(marker)
    began = load(destination / "start.json")["started_unix"]
    launch = time.time()
    frames = 0
    status, problem = "stopped", None
    with (destination / "holdout.jsonl").open("x", encoding="utf-8", newline="\n") as log:
        try:
            for key in frame_keys(plan, "holdout"):
                guard(plan, began)
                layout, bits, taps, n0, noise = inputs(plan, "holdout", key)
                waveform, data, energy = transmit(layout, bits)
                shared_start = time.perf_counter_ns()
                observation = None
                try:
                    observation, truth, _ = simulate(layout, bits, taps, n0, noise)
                    pilot = pool_pilots(observation)
                except NumericalFailure as failure:
                    truth = Truth(bits, channel_response(taps))
                    common_failure = str(failure)
                else:
                    common_failure = None
                shared_ns = time.perf_counter_ns() - shared_start
                marker = identity("holdout", key, bits, noise, truth)
                audit.add(marker)
                methods = {}
                branches = (lambda: truth.csi, lambda: interpolate(pilot), lambda: dft_ls(pilot),
                            lambda: lmmse(pilot, prior), lambda: estimate_csi(model, pilot))
                for method, estimate in zip(ALL_METHODS, branches):
                    timestamp = time.perf_counter_ns()
                    if common_failure:
                        methods[method] = score(layout, None, truth, data, (), (common_failure,), 0)
                        continue
                    try:
                        methods[method] = score(layout, observation, truth, data, estimate(), (), timestamp)
                    except NumericalFailure as failure:
                        methods[method] = score(layout, observation, truth, data, (), (str(failure),), timestamp)
                record(log, dict(channel=key[0], spacing=key[1], ebn0_db=key[2], frame=key[3],
                                 n0=n0, energy_actual=energy.__dict__,
                                 energy_expected=expected_energy(layout).__dict__, source=marker,
                                 noise_samples=len(noise),
                                 noise_re_sse=n0 * sum(v.real ** 2 for v in noise),
                                 noise_im_sse=n0 * sum(v.imag ** 2 for v in noise),
                                 waveform_sha256=csi_digest(waveform),
                                 observation_sha256=csi_digest(tuple(itertools.chain.from_iterable(observation.grids)))
                                 if observation is not None else None,
                                 shared_ns=shared_ns, methods=methods))
                frames += 1
            guard(plan, began)
            if frames != plan["holdout"]["frames"]:
                raise ValueError("incomplete-holdout")
            status = "complete"
        except BaseException as failure:
            problem = f"{type(failure).__name__}: {failure}"
            raise
        finally:
            write(destination / "evaluation-status.json", dict(status=status, error=problem, frames=frames,
                                                                selected_checkpoint_sha256=selected["sha256"],
                                                                wall_seconds=time.time() - launch,
                                                                peak_bytes=peak_bytes()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("train", "evaluate"))
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    config, config_sha = read_plan()
    configure(config)
    (train if args.action == "train" else evaluate)(args.destination, config, config_sha)
