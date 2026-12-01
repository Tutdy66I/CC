"""Read-only mechanism diagnosis on already scored Phase 2 groups."""
import argparse
import collections
import math
from pathlib import Path

from common import ARCHIVE, estimators, evm_distribution, frozen, observation_sha, rows
from experiment import ALL_METHODS, identity, inputs, write
from waveform import ACTIVE, N, Observation, pool_pilots, simulate, transmit
from receiver import ACTIVE_INDEX, detect

EDGE = 40
FADE = .2
ANOMALY = "holdout/rayleigh/8/0/14"


def reproduce(phase2, archived):
    key = tuple(archived[k] for k in ("channel", "spacing", "ebn0_db", "frame"))
    layout, bits, taps, n0, noise = inputs(phase2, "holdout", key)
    noisy, truth, _ = simulate(layout, bits, taps, n0, noise)
    assert identity("holdout", key, bits, noise, truth) == archived["source"]
    assert observation_sha(noisy) == archived["observation_sha256"]
    return layout, bits, taps, n0, noisy, truth


def by_band(layout, truth, predicted, noiseless):
    groups = collections.defaultdict(list)
    pilots = set(layout.pilots)
    for k, h, estimate, clean in zip(ACTIVE, truth.csi, predicted, noiseless):
        e = estimate - h
        deterministic = clean - h
        perturbation = estimate - clean
        v = (abs(e) ** 2, abs(h) ** 2, e.real, e.imag,
             abs(deterministic) ** 2, abs(perturbation) ** 2,
             2 * (deterministic * perturbation.conjugate()).real)
        for name in ("all", "pilot" if k in pilots else "nonpilot",
                     "edge" if abs(k) >= EDGE else "interior",
                     "deep_fade" if abs(h) < FADE else "ordinary"):
            groups[name].append(v)
    return {name: [len(v), *map(sum, zip(*v))] for name, v in groups.items()}


def breakdown(layout, noisy, truth, bits, estimate):
    _, tx, _ = transmit(layout, bits)
    out = []
    decisions, _ = detect(noisy, estimate)
    for symbol, (grid, sent) in enumerate(zip(noisy.grids, tx)):
        for j, k in enumerate(layout.data):
            bin_idx = k % N
            active = ACTIVE_INDEX[k]
            h, g = truth.csi[active], estimate[active]
            offset = 2 * (symbol * len(layout.data) + j)
            if decisions[offset] is None:
                out.append(dict(k=k, symbol=symbol, erased=True))
                continue
            scale = max(abs(g.real), abs(g.imag))
            reciprocal = (1 / scale) / (g / scale)
            error_rx = grid[bin_idx] - h * sent[bin_idx]
            noise = error_rx * reciprocal
            estimation = (h - g) * sent[bin_idx] * reciprocal
            actual = (grid[bin_idx] / scale) / (g / scale) - sent[bin_idx]
            balanced = abs(actual - (noise + estimation))
            cross = 2 * (noise * estimation.conjugate()).real
            out.append(dict(k=k, symbol=symbol, abs_true_h=abs(h), abs_estimate=abs(g),
                            zf_gain=abs(reciprocal), rx_noise_sse=abs(error_rx) ** 2,
                            post_zf_noise_sse=abs(noise) ** 2, post_zf_estimation_sse=abs(estimation) ** 2,
                            cross=cross, actual_sse=abs(actual) ** 2, closure_abs=balanced,
                            bit_errors=sum(i != j for i, j in zip(decisions[offset:offset+2], bits[offset:offset+2]))))
    return out


def diagnose():
    phase2, net, prior = frozen()
    records = rows(ARCHIVE / "holdout.jsonl")
    high = [r for r in records if r["channel"] == "rayleigh" and r["spacing"] == 8 and r["ebn0_db"] == 30]
    low = [r for r in records if r["channel"] == "rayleigh" and r["spacing"] == 8 and r["ebn0_db"] == 0]
    anomaly = max(low, key=lambda r: r["methods"]["residual-cnn"]["evm_sse"])
    assert len(high) == len(low) == 32 and anomaly["source"]["parent"] == ANOMALY
    high_frames = []
    for row in high:
        layout, bits, taps, n0, noisy, truth = reproduce(phase2, row)
        clean, _, _ = simulate(layout, bits, taps, 0)
        # Keep the receiver's public SNR prior fixed when removing sample noise.
        clean = Observation(layout, n0, clean.grids)
        observed = estimators(truth, pool_pilots(noisy), net, prior)
        counterfactual = estimators(truth, pool_pilots(clean), net, prior)
        high_frames.append(dict(parent=row["source"]["parent"],
                                bands={name: by_band(layout, truth, observed[name](), counterfactual[name]())
                                       for name in ALL_METHODS}))

    high_summary = {}
    for method in ALL_METHODS:
        bands = sorted({band for item in high_frames for band in item["bands"][method]})
        high_summary[method] = {}
        for group in bands:
            entries = [r["bands"][method][group] for r in high_frames if group in r["bands"][method]]
            n, sse, h_energy, bias_r, bias_i, clean_sse, noise_sse, cross = map(sum, zip(*entries))
            assert math.isclose(sse, clean_sse + noise_sse + cross, abs_tol=1e-11)
            high_summary[method][group] = dict(carriers=n, mse=sse / n, nmse=sse / h_energy,
                                               complex_mean_error=[bias_r / n, bias_i / n],
                                               noiseless_mse=clean_sse / n, noise_response_mse=noise_sse / n,
                                               cross_mse=cross / n)

    layout, bits, _, _, noisy, truth = reproduce(phase2, anomaly)
    focused = {}
    distributions = {}
    for name, estimate in estimators(truth, pool_pilots(noisy), net, prior).items():
        tones = breakdown(layout, noisy, truth, bits, estimate())
        valid = [t for t in tones if not t.get("erased")]
        totals = {key: sum(row[key] for row in valid) for key in (
            "rx_noise_sse", "post_zf_noise_sse", "post_zf_estimation_sse", "cross", "actual_sse", "bit_errors")}
        archived = anomaly["methods"][name]
        assert totals["bit_errors"] == archived["errors"]
        assert math.isclose(totals["actual_sse"], archived["evm_sse"], rel_tol=1e-12, abs_tol=1e-12)
        assert math.isclose(totals["actual_sse"],
                            totals["post_zf_noise_sse"] + totals["post_zf_estimation_sse"] + totals["cross"],
                            rel_tol=1e-12, abs_tol=1e-12)
        assert max(t["closure_abs"] for t in valid) < 1e-10
        group = [r["methods"][name] for r in low]
        without = [r["methods"][name] for r in low if r is not anomaly]
        distributions[name] = dict(original=evm_distribution(group), sensitivity_without_anomaly=evm_distribution(without),
                                  anomaly_fraction=archived["evm_sse"] / sum(r["evm_sse"] for r in group))
        focused[name] = dict(totals=totals, evm=math.sqrt(archived["evm_sse"] / archived["evm_energy"]),
                             ber=archived["errors"]/archived["planned_bits"], archive=archived,
                             worst_tone=max(valid, key=lambda r: r["actual_sse"]), tones=tones)
    return dict(high_groups=len(high_frames), high_ber={m: sum(r["methods"][m]["errors"] for r in high)
                                                         / sum(r["methods"][m]["planned_bits"] for r in high)
                                                         for m in ALL_METHODS},
                edge_threshold_abs_k=EDGE, deep_fade_threshold=FADE,
                high=high_summary, high_frames=high_frames, anomaly_id=ANOMALY,
                anomaly=focused, low_evm_distributions=distributions)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    write(parser.parse_args().output, diagnose())
