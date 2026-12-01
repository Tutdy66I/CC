"""One bounded Phase 3B development sweep with the frozen Phase 2 receiver."""
import argparse
import hashlib
import itertools
import time
from pathlib import Path
from random import Random

from common import ARCHIVE, CHECKPOINT, HERE, PRIOR, estimators, frozen, observation_sha, rows
from experiment import ALL_METHODS, load, peak_bytes, record, score, write
from baseline import payload_for
from receiver import csi_digest
from waveform import N, S, Layout, NumericalFailure, Truth, channel_response, expected_energy
from waveform import pool_pilots, rayleigh_taps, simulate, total_eb_noise, transmit, unit_noise


def records(plan):
    return itertools.product(plan["profiles"], plan["pilot_spacings"], plan["ebn0_db"],
                             range(plan["frames_per_cell"]))


def seed(plan, key, role):
    source = "|".join(map(str, (plan["schema"], plan["root"], *key, role))).encode("ascii")
    return int.from_bytes(hashlib.sha256(source).digest()[:16], "big")


def identity(profile, spacing, db, frame):
    return f"phase3b/{profile}/{spacing}/{db}/{frame}"


def source_fingerprints():
    phase1b = HERE.parent / "signallab-v16-phase1b" / "run-01"
    past = load(phase1b / "provenance.json")
    sets = dict(csi={h for split in ("training", "development") for _, h in past[split]},
                payload=set(), virtual=set(), noise=set())
    for r in rows(phase1b / "frames.jsonl"):
        sets["virtual"].add(r["payload_sha256"])
        sets["noise"].add(r["noise_sha256"])
    phase2_manifest = load(ARCHIVE / "train-validation-manifest.json")
    sources = itertools.chain(phase2_manifest["train"], phase2_manifest["validation"],
                              (r["source"] for r in rows(ARCHIVE / "holdout.jsonl")))
    for r in sources:
        for k in ("csi", "payload", "noise"):
            sets[k].add(r[k])
    # The deterministic Phase 1A train/score fixture anchors are separate from random domains.
    sets["csi"].update((
        "3a6f36c839439b6d122dbd9346dc9d026e8328e97b5022bd139f7183e3dba3b2",
        "189a75033aa74e77b693a3330959fed65dd1bc6b531ae7fe66056c98928ea704",
    ))
    return sets


def guard(plan, start):
    if time.perf_counter() - start >= plan["wall_seconds"]:
        raise TimeoutError("wall-budget-exceeded")
    if peak_bytes() >= plan["peak_bytes"]:
        raise MemoryError("peak-working-set-budget-exceeded")


def run(destination):
    raw = (HERE / "validation-plan.json").read_bytes().replace(b"\r\n", b"\n")
    plan = load(HERE / "validation-plan.json")
    assert (plan["checkpoint_sha256"], plan["prior_sha256"]) == (CHECKPOINT, PRIOR)
    assert len(list(records(plan))) == plan["frames_total"] <= 1024
    assert plan["schema"] == "signallab-v16-phase3b-development-v1"
    assert plan["profiles"] == {"in-domain": [0, 1, 3, 7], "delay-ood": [0, 2, 6, 13]}
    destination.mkdir(exist_ok=False)
    began, count = time.perf_counter(), 0
    status, failure = "stopped", None
    try:
        _, net, prior = frozen()
        fingerprints = source_fingerprints()
        with (destination / "frames.jsonl").open("x", encoding="utf8", newline="\n") as stream:
            for key in records(plan):
                guard(plan, began)
                profile, spacing, db, frame = key
                layout = Layout(spacing)
                original_taps = rayleigh_taps(seed(plan, key, "taps"))
                taps = tuple((d, gain) for d, (_, gain) in zip(plan["profiles"][profile], original_taps))
                rng = Random(seed(plan, key, "payload"))
                virtual = tuple(rng.getrandbits(1) for _ in range(2 * S * N))
                bits = payload_for(layout, virtual)
                noise = unit_noise(S * (N + layout.cp), seed(plan, key, "noise"))
                n0 = total_eb_noise(layout, db)
                marker = dict(parent=identity(*key),
                              csi=csi_digest(channel_response(taps)),
                              payload=hashlib.sha256(bytes(bits)).hexdigest(),
                              virtual=hashlib.sha256(bytes(virtual)).hexdigest(),
                              noise=csi_digest(noise))
                for kind, retained in fingerprints.items():
                    if marker[kind] in retained:
                        raise ValueError(f"historical-or-internal-sample-overlap:{kind}")
                    retained.add(marker[kind])
                started = time.perf_counter_ns()
                waveform, data, actual = transmit(layout, bits)
                observed = None
                common_failure = None
                try:
                    observed, labels, _ = simulate(layout, bits, taps, n0, noise)
                    pilot = pool_pilots(observed)
                except NumericalFailure as expected:
                    common_failure = str(expected)
                    labels = Truth(bits, channel_response(taps))
                shared_ns = time.perf_counter_ns() - started
                estim = estimators(labels, pilot, net, prior) if not common_failure else {}
                metrics = {}
                for method in ALL_METHODS:
                    if common_failure:
                        metrics[method] = score(layout, None, labels, data, (), (common_failure,), 0)
                        continue
                    stamp = time.perf_counter_ns()
                    try:
                        estimate = estim[method]()
                    except NumericalFailure as expected:
                        metrics[method] = score(layout, observed, labels, data, (), (str(expected),), stamp)
                    else:
                        metrics[method] = score(layout, observed, labels, data, estimate, (), stamp)
                    m = metrics[method]
                    if not 0 <= m["errors"] <= m["planned_bits"] - m["unknown"]:
                        raise ValueError("invalid-planned-denominator")
                record(stream, dict(profile=profile, spacing=spacing, ebn0_db=db, frame=frame, source=marker,
                                    waveform_sha256=csi_digest(waveform), n0=n0, energy_actual=actual.__dict__,
                                    energy_expected=expected_energy(layout).__dict__,
                                    observation_sha256=observation_sha(observed) if observed is not None else None,
                                    timing_shared_ns=shared_ns, noise_samples=len(noise),
                                    noise_re_sse=n0 * sum(v.real ** 2 for v in noise),
                                    noise_im_sse=n0 * sum(v.imag ** 2 for v in noise), methods=metrics))
                count += 1
        guard(plan, began)
        assert count == plan["frames_total"]
        status = "complete"
    except BaseException as exc:
        failure = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        write(destination / "run.json", dict(status=status, error=failure, frames=count,
                 checkpoint_sha256=CHECKPOINT, prior_sha256=PRIOR,
                 plan_sha256=hashlib.sha256(raw).hexdigest(), wall_seconds=time.perf_counter() - began,
                 peak_bytes=peak_bytes()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    run(parser.parse_args().destination)
