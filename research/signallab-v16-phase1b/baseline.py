"""Bounded, CPU-only Phase 1B development runner."""

import argparse
import hashlib
import itertools
import json
import math
import sys
import time
from collections import Counter
from pathlib import Path
from random import Random

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "signallab-v16-phase1a"))

from receiver import (ACTIVE_INDEX, METHODS, TrainingSample, csi_digest, detect,
                      dft_factor, dft_ls, fit_lmmse, interpolate, lmmse, solve_hpd)
from waveform import (ACTIVE, N, S, Layout, NumericalFailure, Observation,
                      Truth, add_noise, channel_response, expected_energy, fir, finite, pool_pilots,
                      rayleigh_taps, total_eb_noise, transform, transmit, unit_noise)

PLAN_SHA = "656ccac56fdb54d6eb06fda208a13cb6f40c0e46318763af2b056ac80427dc80"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_plan():
    raw = (HERE / "plan.json").read_bytes().replace(b"\r\n", b"\n")
    if digest(raw) != PLAN_SHA:
        raise ValueError("preregistered-plan-digest-mismatch")
    return json.loads(raw)


def seed(plan, split, channel, index, role):
    key = f"{plan['schema']}|{split}|{plan[split]['root']}|{channel}|{index}|{role}"
    return int.from_bytes(hashlib.sha256(key.encode("ascii")).digest()[:16], "big")


def taps_for(plan, split, channel, index):
    if channel == "awgn":
        return ((0, 1 + 0j),)
    return rayleigh_taps(seed(plan, split, channel, index, "taps"))


def parent_id(split, channel, index):
    return f"{split}/{channel}/{index:03}"


def payload_for(layout, virtual):
    return tuple(bit for symbol in range(S) for k in layout.data
                 for bit in virtual[2 * (N * symbol + k % N):2 * (N * symbol + k % N) + 2])


def parents(plan):
    groups = {}
    for channel, index in itertools.product(plan["channels"],
                                             range(plan["evaluation"]["frames_per_cell"])):
        group = parent_id("evaluation", channel, index)
        taps = taps_for(plan, "evaluation", channel, index)
        bits_rng = Random(seed(plan, "evaluation", channel, index, "payload"))
        virtual = tuple(bits_rng.getrandbits(1) for _ in range(2 * S * N))
        noise = unit_noise(S * (N + plan["cp"]), seed(plan, "evaluation", channel, index, "noise"))
        groups[group] = (taps, virtual, noise)
    return groups


def train_inputs(plan):
    return tuple(TrainingSample("train", parent_id("train", "rayleigh", i),
                                channel_response(taps_for(plan, "training", "rayleigh", i)))
                 for i in range(plan["training"]["groups"]))


def manifests(samples, groups):
    training = tuple((sample.parent, csi_digest(sample.csi)) for sample in samples)
    evaluation = tuple((group, csi_digest(channel_response(value[0])))
                       for group, value in groups.items())
    identities = [digest(bytes(virtual)) for _, virtual, _ in groups.values()]
    noise_ids = [csi_digest(noise) for _, _, noise in groups.values()]
    rayleigh_ids = [checksum for group, checksum in evaluation if "/rayleigh/" in group]
    if any(len(set(values)) != len(values) for values in (identities, noise_ids, rayleigh_ids)):
        raise ValueError("duplicate-development-parent-source")
    if len({checksum for name, checksum in evaluation if name.startswith("evaluation/awgn/")}) != 1:
        raise ValueError("invalid-unit-channel-groups")
    return training, evaluation


def squared_error(a, b):
    return (a.real - b.real) ** 2 + (a.imag - b.imag) ** 2


def prior_diagnostics(plan, samples, training, evaluation, prior):
    mid = len(samples) // 2
    a = fit_lmmse(samples[:mid], training[:mid], evaluation)
    b = fit_lmmse(samples[mid:], training[mid:], evaluation)
    cov = prior.covariance
    size = len(ACTIVE)
    rel = math.sqrt(sum(squared_error(x, y) for ar, br in zip(a.covariance, b.covariance)
                        for x, y in zip(ar, br))
                    / sum(abs(x) ** 2 for row in cov for x in row))
    hermitian = max(abs(cov[i][j] - cov[j][i].conjugate()) for i in range(size) for j in range(size))
    diagnostics = []
    for spacing, db in itertools.product(plan["pilot_spacings"], plan["ebn0_db"]):
        layout = Layout(spacing, plan["cp"])
        n0 = total_eb_noise(layout, db)
        loc = tuple(ACTIVE_INDEX[k] for k in layout.pilots)
        matrix = tuple(tuple(cov[i][j] + (n0 / S if i == j else 0)
                             for j in loc) for i in loc)
        width = len(loc)
        columns = [solve_hpd(matrix, tuple(complex(i == j) for i in range(width)))
                   for j in range(width)]
        bound = (max(sum(map(abs, row)) for row in matrix)
                 * max(sum(map(abs, row)) for row in zip(*columns)))
        rhs = tuple(complex(i % 3 - 1, i % 5 - 2) for i in range(width))
        x = solve_hpd(matrix, rhs)
        residual = max(abs(sum(v * z for v, z in zip(row, x)) - wanted)
                       for row, wanted in zip(matrix, rhs))
        scale = max(sum(map(abs, row)) for row in matrix) * max(map(abs, x)) + max(map(abs, rhs))
        diagnostics.append(dict(spacing=spacing, ebn0_db=db, pooled_variance=n0 / S,
                                condition_upper_bound=bound, scaled_residual=residual / scale))
    rejected = {}
    for name, pivot in (("singular", 0), ("near_singular", 1e-16)):
        try:
            solve_hpd(((1, 0), (0, pivot)), (1, 1))
        except NumericalFailure as problem:
            rejected[name] = str(problem)
    return dict(training_groups=len(samples), trace=sum(cov[i][i].real for i in range(size)),
                minimum_diagonal=min(cov[i][i].real for i in range(size)), hermitian_error=hermitian,
                half_relative_frobenius=rel, matrices=diagnostics, rejected=rejected,
                dft_bounds={str(s): dft_factor(Layout(s).pilots).condition_upper_bound
                            for s in plan["pilot_spacings"]})


def score(layout, observation, truth, data_grids, estimate, reasons, started):
    if estimate:
        decisions, reasons = detect(observation, estimate)
    else:
        decisions = (None,) * layout.bits
    if len(decisions) != layout.bits:
        raise ValueError("inconsistent-decision-denominator")
    e = sum(actual is not None and actual != expected for actual, expected in zip(decisions, truth.bits))
    u = decisions.count(None)
    metric = dict(errors=e, unknown=u, planned_bits=layout.bits, failed=bool(reasons),
                  reasons=dict(Counter(reasons)),
                  estimate_detect_ns=time.perf_counter_ns() - started if started else 0,
                  nmse_sse=0.0, nmse_energy=0.0, nmse_valid=0,
                  evm_sse=0.0, evm_energy=0.0, evm_valid=0)
    if not estimate:
        return metric
    for k in layout.data:
        i = ACTIVE_INDEX[k]
        if finite(estimate[i]):
            metric["nmse_sse"] += squared_error(estimate[i], truth.csi[i])
            metric["nmse_energy"] += abs(truth.csi[i]) ** 2
            metric["nmse_valid"] += 1
    for s, (rx, tx) in enumerate(zip(observation.grids, data_grids)):
        for j, k in enumerate(layout.data):
            decision_index = 2 * (s * len(layout.data) + j)
            if decisions[decision_index] is None:
                continue
            h = estimate[ACTIVE_INDEX[k]]
            scale = max(abs(h.real), abs(h.imag))
            value = (rx[k % N] / scale) / (h / scale)
            # EVM reconstructs ZF coordinates of the inherited detector on covered resources.
            if (int(value.real < 0), int(value.imag < 0)) != decisions[decision_index:decision_index + 2]:
                raise ValueError("evm-detector-decision-mismatch")
            metric["evm_sse"] += squared_error(value, tx[k % N])
            metric["evm_energy"] += abs(tx[k % N]) ** 2
            metric["evm_valid"] += 1
    return metric


def estimates(layout, observation, truth, data, prior, common_failure=None):
    if observation is not None:
        try:
            pilot = pool_pilots(observation)
        except NumericalFailure as failure:
            common_failure = str(failure)
    if common_failure:
        return {method: score(layout, None, truth, data, (), (common_failure,), 0)
                for method in METHODS}
    actions = (lambda: truth.csi, lambda: interpolate(pilot), lambda: dft_ls(pilot),
               lambda: lmmse(pilot, prior))
    result = {}
    for method, evaluate in zip(METHODS, actions):
        start = time.perf_counter_ns()
        estimate = ()
        reasons = ()
        try:
            estimate = evaluate()
        except NumericalFailure as failure:
            reasons = (str(failure),)
        result[method] = score(layout, observation, truth, data, estimate, reasons,
                               start)
    return result


def evaluate_cell(plan, layout, db, channel, index, group, prior):
    start = time.perf_counter_ns()
    taps, virtual, noise = group
    bits = payload_for(layout, virtual)
    waveform, data, actual = transmit(layout, bits)
    n0 = total_eb_noise(layout, db)
    expected = expected_energy(layout)
    truth = Truth(bits, channel_response(taps))
    observation = None
    failure = None
    try:
        received = add_noise(fir(waveform, taps)[:len(waveform)], n0, noise)
        length = N + layout.cp
        grids = tuple(transform(received[i + layout.cp:i + length])
                      for i in range(0, len(received), length))
        observation = Observation(layout, n0, grids)
    except NumericalFailure as problem:
        failure = str(problem)
    shared_ns = time.perf_counter_ns() - start
    scores = estimates(layout, observation, truth, data, prior, failure)
    other = Layout(8 if layout.spacing == 4 else 4, layout.cp)
    common_bins = len(set(layout.data) & set(other.data))
    return dict(channel=channel, spacing=layout.spacing, ebn0_db=db, group=index,
                parent=parent_id("evaluation", channel, index),
                waveform_sha256=csi_digest(waveform),
                observation_sha256=csi_digest(tuple(itertools.chain.from_iterable(observation.grids)))
                if observation else None,
                csi_sha256=csi_digest(truth.csi), payload_sha256=digest(bytes(virtual)),
                noise_sha256=csi_digest(noise), common_layout_bits=2 * S * common_bins,
                energy_expected=expected.__dict__, energy_actual=actual.__dict__, n0=n0,
                noise_re_sse=n0 * sum(v.real ** 2 for v in noise),
                noise_im_sse=n0 * sum(v.imag ** 2 for v in noise), noise_samples=len(noise),
                shared_ns=shared_ns, total_ns=time.perf_counter_ns() - start, methods=scores)


def write_json(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=True, allow_nan=False, indent=2)
        handle.write("\n")


def run(destination):
    plan = read_plan()
    destination.mkdir(exist_ok=False)
    start = time.perf_counter()
    written = 0
    status = "stopped"
    stopped = None
    try:
        groups = parents(plan)
        samples = train_inputs(plan)
        training, evaluation = manifests(samples, groups)
        prior = fit_lmmse(samples, training, evaluation)
        write_json(destination / "provenance.json", dict(training=training, development=evaluation,
                                                         frozen_prior=digest(repr(prior).encode("ascii"))))
        write_json(destination / "numeric.json",
                   prior_diagnostics(plan, samples, training, evaluation, prior))
        with (destination / "frames.jsonl").open("x", encoding="utf-8", newline="\n") as raw:
            for channel, spacing, db, index in itertools.product(
                    plan["channels"], plan["pilot_spacings"], plan["ebn0_db"],
                    range(plan["evaluation"]["frames_per_cell"])):
                if time.perf_counter() - start >= plan["limits"]["max_wall_seconds"]:
                    raise TimeoutError("registered-wall-budget-exceeded")
                parent = parent_id("evaluation", channel, index)
                record = evaluate_cell(plan, Layout(spacing, plan["cp"]), db, channel,
                                       index, groups[parent], prior)
                raw.write(json.dumps(record, allow_nan=False, separators=(",", ":")) + "\n")
                raw.flush()
                written += 1
        status = "complete"
    except BaseException as error:
        stopped = f"{type(error).__name__}: {error}"
        raise
    finally:
        write_json(destination / "run.json", dict(status=status, plan_sha256=PLAN_SHA,
                                                   frames=written, wall_seconds=time.perf_counter() - start,
                                                   stopped=stopped, python=sys.version.split()[0]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="new directory for this attempt")
    run(parser.parse_args().destination)
