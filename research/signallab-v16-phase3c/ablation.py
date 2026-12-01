"""Isolated Phase 3C calibration and frozen single-pass ablation."""
import argparse
import collections
import hashlib
import itertools
import json
import math
import sys
import time
from pathlib import Path
from random import Random

HERE = Path(__file__).resolve().parent
PHASE3 = HERE.parent / "signallab-v16-phase3"
sys.path.insert(0, str(PHASE3))

from common import CHECKPOINT, PRIOR, estimators, evm_distribution, file_sha, frozen, load, observation_sha, rows
from experiment import ALL_METHODS, record, score, write
from baseline import payload_for, squared_error
from receiver import ACTIVE_INDEX, csi_digest
from validate import source_fingerprints
from waveform import N, S, Layout, NumericalFailure, Truth, channel_response, expected_energy
from waveform import finite, pool_pilots, rayleigh_taps, simulate, total_eb_noise, transmit, unit_noise
from experiment import peak_bytes

from receiver_candidate import blend, dft_weight, regular_coefficient

METHODS = (*ALL_METHODS, "hybrid")
CHOICES = ("calibration", "evaluation")


def plan_and_hash():
    path = HERE / "plan.json"
    return load(path), hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def keys(plan, stage):
    return itertools.product(plan["profiles"], plan["spacings"], plan["ebn0_db"],
                             range(plan[stage]["frames_per_cell"]))


def seed(plan, stage, key, role):
    payload = "|".join(map(str, (plan["schema"], stage, plan[stage]["root"], *key, role)))
    return int.from_bytes(hashlib.sha256(payload.encode("ascii")).digest()[:16], "big")


def parent(stage, key):
    return "/".join(map(str, ("phase3c", stage, *key)))


def history():
    past = source_fingerprints()
    for row in rows(PHASE3 / "run-01/frames.jsonl"):
        for k, value in past.items():
            value.add(row["source"][k])
    return past


def add_source(seen, marker):
    for key, values in seen.items():
        if marker[key] in values:
            raise ValueError(f"historical-or-cross-stage-overlap:{key}")
        values.add(marker[key])


def generate(plan, stage, key, seen):
    profile, spacing, db, _ = key
    layout = Layout(spacing)
    taps = tuple((d, x) for d, (_, x) in zip(plan["profiles"][profile],
                                          rayleigh_taps(seed(plan, stage, key, "taps"))))
    rng = Random(seed(plan, stage, key, "payload"))
    virtual = tuple(rng.getrandbits(1) for _ in range(2 * S * N))
    bits = payload_for(layout, virtual)
    noise = unit_noise(S * (N + layout.cp), seed(plan, stage, key, "noise"))
    n0 = total_eb_noise(layout, db)
    h = channel_response(taps)
    source = dict(parent=parent(stage, key), csi=csi_digest(h),
                  payload=hashlib.sha256(bytes(bits)).hexdigest(),
                  virtual=hashlib.sha256(bytes(virtual)).hexdigest(), noise=csi_digest(noise))
    add_source(seen, source)
    wave, data, energy = transmit(layout, bits)
    ob = None
    try:
        ob, truth, _ = simulate(layout, bits, taps, n0, noise)
        pilot = pool_pilots(ob)
    except NumericalFailure as failure:
        truth = Truth(bits, h)
        pilot = None
        reason = str(failure)
    else:
        reason = None
    metadata = dict(profile=profile, spacing=spacing, ebn0_db=db, frame=key[-1],
                    source=source, n0=n0, waveform_sha256=csi_digest(wave),
                    observation_sha256=observation_sha(ob) if ob is not None else None,
                    energy_expected=expected_energy(layout).__dict__,
                    energy_actual=energy.__dict__, noise_samples=len(noise),
                    noise_re_sse=n0 * sum(v.real ** 2 for v in noise),
                    noise_im_sse=n0 * sum(v.imag ** 2 for v in noise))
    return layout, ob, pilot, truth, data, metadata, reason


def estimate_all(pilot, truth, model, prior, common_failure):
    if common_failure:
        return {method: ((), 0, (common_failure,)) for method in ALL_METHODS}
    outputs = {}
    for method, run in estimators(truth, pilot, model, prior).items():
        start = time.perf_counter_ns()
        try:
            estimate, reason = run(), ()
        except NumericalFailure as failure:
            estimate, reason = (), (str(failure),)
        outputs[method] = estimate, time.perf_counter_ns() - start, reason
    return outputs


def hybrid_output(plan, pilot, estimates, tau):
    dft, dt, d_fail = estimates["dft-ls"]
    cnn, ct, c_fail = estimates["residual-cnn"]
    if d_fail or c_fail:
        return ((), dt + ct, ("hybrid-input-failed",)), None, None
    start = time.perf_counter_ns()
    spec = plan["hybrid"]
    try:
        w, ratio = dft_weight(pilot, tuple(dft[ACTIVE_INDEX[k]] for k in pilot.positions),
                              tau, spec["sigma0_squared"], spec["zero_tolerance"])
        combined, result = blend(dft, cnn, w), ()
    except NumericalFailure as failure:
        combined, w, ratio, result = (), None, None, (str(failure),)
    return (combined, dt + ct + time.perf_counter_ns() - start, result), w, ratio


def regular_metrics(layout, ob, truth, tx, h, cap):
    start = time.perf_counter_ns()
    carriers = tuple(layout.data)
    channel = tuple(h[ACTIVE_INDEX[k]] for k in carriers)
    gains = tuple(regular_coefficient(z, ob.n0, cap) for z in channel)
    errors = unknown = valid = 0
    reasons = collections.Counter()
    output = []
    for s, grid in enumerate(ob.grids):
        for j, (k, coefficient, z) in enumerate(zip(carriers, gains, channel)):
            if coefficient is None:
                unknown += 2
                reasons["zero-csi" if z == 0 else "nonfinite-csi"] += 1
                continue
            y = grid[k % N] * coefficient
            if not finite(y):
                unknown += 2
                reasons["nonfinite-equalization"] += 1
                continue
            offset = 2 * (s * len(carriers) + j)
            errors += int((y.real < 0) != truth.bits[offset])
            errors += int((y.imag < 0) != truth.bits[offset + 1])
            valid += 1
            output.append((y, tx[s][k % N]))
    time_ns = time.perf_counter_ns() - start
    paired = [(expected, predicted) for expected, predicted in zip(
        (truth.csi[ACTIVE_INDEX[k]] for k in carriers), channel) if finite(predicted)]
    return dict(errors=errors, unknown=unknown, planned_bits=layout.bits, failed=bool(reasons),
                reasons=dict(reasons), estimate_detect_ns=time_ns,
                nmse_sse=sum(squared_error(v, u) for v, u in paired), nmse_energy=sum(abs(v) ** 2 for v, _ in paired),
                nmse_valid=len(paired), evm_sse=sum(abs(y - x) ** 2 for y, x in output),
                evm_energy=sum(abs(x) ** 2 for _, x in output), evm_valid=valid,
                maximum_gain=max((abs(g) for g in gains if g is not None), default=None))


def branch(layout, ob, truth, tx, estimate, cap=None):
    h, est_ns, reasons = estimate
    if cap is None or not h:
        m = score(layout, ob, truth, tx, h, reasons, time.perf_counter_ns())
        gains = [1 / abs(h[ACTIVE_INDEX[k]]) for k in layout.data
                 if h and finite(h[ACTIVE_INDEX[k]]) and h[ACTIVE_INDEX[k]] != 0]
        m["maximum_gain"] = max((x for x in gains if math.isfinite(x)), default=None)
    else:
        m = regular_metrics(layout, ob, truth, tx, h, cap)
    m["estimate_detect_ns"] += est_ns
    assert m["planned_bits"] == layout.bits and 0 <= m["errors"] <= layout.bits - m["unknown"]
    assert m["unknown"] == layout.bits - 2 * m["evm_valid"]
    if cap is not None and m["maximum_gain"] is not None:
        assert m["maximum_gain"] <= cap * (1 + 1e-12)
    return m


def pick(plan, raw):
    cells = collections.defaultdict(list)
    for row in raw:
        cells[(row["profile"], row["spacing"], row["ebn0_db"])].append(row["arms"])
    assert len(cells) == 12
    assert all(len(g) == plan["calibration"]["frames_per_cell"] for g in cells.values())
    tau_stats = {}
    for tau in plan["hybrid"]["tau"]:
        rates = []
        for group in cells.values():
            metrics = [r[f"hybrid-{tau}/zf"] for r in group]
            rates.append(sum(m["errors"] + m["unknown"] for m in metrics) / sum(m["planned_bits"] for m in metrics))
        tau_stats[tau] = sum(rates) / len(rates)
    reg_stats = {}
    for cap in plan["eq"]["gain_caps"]:
        tails = {cell: evm_distribution([r[f"residual-cnn/reg-{cap}"] for r in group])
                 for cell, group in cells.items()}
        if any(t["finite_frames"] != plan["calibration"]["frames_per_cell"] for t in tails.values()):
            raise ValueError("calibration-evm-incomplete")
        reg_stats[cap] = (max(t["p95"] for c, t in tails.items() if c[-1] == 0),
                          sum(t["aggregate"] for t in tails.values()) / len(tails))
    tau = min(tau_stats, key=lambda x: (tau_stats[x], x))
    cap = min(reg_stats, key=lambda x: (*reg_stats[x], x))
    return dict(tau=tau, cap=cap, hybrid_objectives=tau_stats, regularizer_objectives=reg_stats)


def run(stage, root):
    plan, digest = plan_and_hash()
    assert (plan["checkpoint"], plan["prior"]) == (CHECKPOINT, PRIOR)
    assert plan["calibration"]["root"] != plan["evaluation"]["root"]
    assert len(list(keys(plan, "calibration"))) <= 512 and len(list(keys(plan, "evaluation"))) <= 1024
    destination = root / stage
    root.mkdir(exist_ok=True)
    destination.mkdir(exist_ok=False)
    began, count = time.perf_counter(), 0
    issue, status = None, "stopped"
    raw = destination / "frames.jsonl"
    try:
        _, model, prior = frozen()
        seen = history()
        locked = None
        if stage == "evaluation":
            cal = root / "calibration"
            locked = load(cal / "selected.json")
            if (load(cal / "run.json")["status"] != "complete" or locked["plan_sha256"] != digest
                    or locked["calibration_sha256"] != file_sha(cal / "frames.jsonl")):
                raise ValueError("changed-calibration-lock")
            previous = rows(cal / "frames.jsonl")
            assert (locked["tau"], locked["cap"]) == tuple(pick(plan, previous)[k] for k in ("tau", "cap"))
            for r in previous:
                add_source(seen, r["source"])
        with raw.open("x", encoding="utf8", newline="\n") as stream:
            for key in keys(plan, stage):
                if time.perf_counter() - began > plan["wall_seconds_each"] or peak_bytes() >= plan["peak_bytes"]:
                    raise RuntimeError("registered-resource-budget-exceeded")
                a, ob, pilot, truth, data, meta, failure = generate(plan, stage, key, seen)
                estimates = estimate_all(pilot, truth, model, prior, failure)
                arms, weights = {}, {}
                if stage == "calibration":
                    arms["residual-cnn/zf"] = branch(a, ob, truth, data, estimates["residual-cnn"])
                    for tau in plan["hybrid"]["tau"]:
                        h, w, ratio = hybrid_output(plan, pilot, estimates, tau)
                        arms[f"hybrid-{tau}/zf"] = branch(a, ob, truth, data, h)
                        weights[str(tau)] = dict(dft_weight=w, pilot_residual_ratio=ratio)
                    for cap in plan["eq"]["gain_caps"]:
                        arms[f"residual-cnn/reg-{cap}"] = branch(a, ob, truth, data, estimates["residual-cnn"], cap)
                else:
                    h, w, ratio = hybrid_output(plan, pilot, estimates, locked["tau"])
                    estimates["hybrid"] = h
                    weights[str(locked["tau"])] = dict(dft_weight=w, pilot_residual_ratio=ratio)
                    for method, result in estimates.items():
                        arms[f"{method}/zf"] = branch(a, ob, truth, data, result)
                        arms[f"{method}/regularized"] = branch(a, ob, truth, data, result, locked["cap"])
                record(stream, dict(**meta, arms=arms, weights=weights))
                count += 1
        assert count == len(list(keys(plan, stage)))
        if time.perf_counter() - began > plan["wall_seconds_each"] or peak_bytes() >= plan["peak_bytes"]:
            raise RuntimeError("registered-resource-budget-exceeded")
        if stage == "calibration":
            write(destination / "selected.json", dict(**pick(plan, rows(raw)),
                                                      calibration_sha256=file_sha(raw), plan_sha256=digest))
        status = "complete"
    except BaseException as failure:
        issue = f"{type(failure).__name__}: {failure}"
        raise
    finally:
        write(destination / "run.json", dict(status=status, error=issue, frames=count,
              raw_sha256=file_sha(raw) if raw.exists() else None, plan_sha256=digest,
              frozen_checkpoint_sha256=CHECKPOINT, frozen_prior_sha256=PRIOR,
              wall_seconds=time.perf_counter() - began, peak_bytes=peak_bytes(),
              selected_sha256=file_sha(root / "calibration/selected.json")
              if (root / "calibration/selected.json").exists() else None))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=CHOICES)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    run(args.stage, args.destination)
