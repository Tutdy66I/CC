"""Verify final Phase 2 evidence and generate descriptive five-method curves."""
import argparse
import collections
import itertools
import json
import math
import statistics
from pathlib import Path

from experiment import ALL_METHODS, SplitAudit, file_sha, frame_keys, load, parent_id, read_plan, write


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def method_summary(batch):
    planned = sum(m["planned_bits"] for m in batch)
    e = sum(m["errors"] for m in batch)
    u = sum(m["unknown"] for m in batch)
    evm_energy = sum(m["evm_energy"] for m in batch)
    nmse_energy = sum(m["nmse_energy"] for m in batch)
    reasons = collections.Counter()
    for m in batch:
        reasons.update(m["reasons"])
    times = sorted(m["estimate_detect_ns"] / 1e6 for m in batch)
    return dict(planned_bits=planned, errors=e, unknown=u, failed=sum(m["failed"] for m in batch),
                reasons=dict(reasons), ber=[e / planned, (e + u) / planned],
                nmse=sum(m["nmse_sse"] for m in batch) / nmse_energy if nmse_energy else None,
                evm=math.sqrt(sum(m["evm_sse"] for m in batch) / evm_energy) if evm_energy else None,
                nmse_coverage=sum(m["nmse_valid"] for m in batch) / (planned // 8),
                evm_coverage=sum(m["evm_valid"] for m in batch) / (planned // 2),
                estimate_detect_p50_ms=statistics.median(times),
                estimate_detect_p95_ms=times[math.ceil(len(times) * 0.95) - 1])


def paired(batch, other):
    endpoints = []
    total = 0
    for row in batch:
        cnn = row["methods"]["residual-cnn"]
        base = row["methods"][other]
        difference = cnn["errors"] - base["errors"]
        endpoints.append((difference - base["unknown"], difference + cnn["unknown"]))
        total += cnn["planned_bits"]
    return dict(ber_difference=[sum(p[0] for p in endpoints) / total, sum(p[1] for p in endpoints) / total],
                lower_ber_frames=sum(hi < 0 for _, hi in endpoints),
                higher_ber_frames=sum(lo > 0 for lo, _ in endpoints),
                exact_tie_frames=sum(lo == hi == 0 for lo, hi in endpoints),
                unresolved_frames=sum(lo <= 0 <= hi and lo != hi for lo, hi in endpoints))


def audit_run(dest):
    plan, plan_sha = read_plan()
    train = load(dest / "training-status.json")
    holdout = load(dest / "evaluation-status.json")
    selected = load(dest / "selected.json")
    manifest_path = dest / "train-validation-manifest.json"
    prior_path = dest / "lmmse-training-only.pt"
    assert train["status"] == holdout["status"] == "complete"
    assert train["peak_bytes"] < plan["limits"]["process_peak_bytes"]
    assert holdout["peak_bytes"] < plan["limits"]["process_peak_bytes"]
    assert holdout["frames"] == plan["holdout"]["frames"]
    assert selected["plan_sha256"] == plan_sha
    assert selected["sha256"] == file_sha(dest / selected["path"]) == holdout["selected_checkpoint_sha256"]
    assert selected["manifest_sha256"] == file_sha(manifest_path)
    assert selected["prior_sha256"] == file_sha(prior_path)
    log = rows(dest / "training.jsonl")
    epochs = [r for r in log if r["stage"] == "epoch"]
    updates = [r for r in log if r["stage"] == "update"]
    assert epochs and len(epochs) == selected["last_epoch"] <= plan["optimizer"]["epochs"]
    assert len(updates) == len(epochs) * (plan["train"]["frames"] // plan["optimizer"]["batch"])
    best = min(epochs, key=lambda r: (r["validation_mse"], r["epoch"]))
    assert (best["epoch"], best["validation_mse"]) == (selected["epoch"], selected["validation_mse"])
    assert log[0]["prior_groups"] == plan["train"]["frames"]
    patience_reference, stale = math.inf, 0
    for r in epochs:
        if r["validation_mse"] <= patience_reference - plan["optimizer"]["min_delta"]:
            patience_reference, stale = r["validation_mse"], 0
        else:
            stale += 1
        assert stale == r["stale"]
    assert (stale >= plan["optimizer"]["patience"]) == (selected["stop_reason"] == "validation-patience")
    identities = SplitAudit()
    manifest = load(manifest_path)
    for split in ("train", "validation"):
        expected = [parent_id(split, key) for key in frame_keys(plan, split)]
        assert [m["parent"] for m in manifest[split]] == expected
        for marker in manifest[split]:
            identities.add(marker)
    all_records = rows(dest / "holdout.jsonl")
    expected = list(frame_keys(plan, "holdout"))
    assert len(all_records) == len(expected)
    assert len({r["observation_sha256"] for r in all_records if r["observation_sha256"]}) == sum(
        r["observation_sha256"] is not None for r in all_records)
    cells = collections.defaultdict(list)
    for r, key in zip(all_records, expected):
        assert (r["channel"], r["spacing"], r["ebn0_db"], r["frame"]) == key
        assert r["source"]["parent"] == parent_id("holdout", key)
        identities.add(r["source"])
        count = {4: 576, 8: 672}[r["spacing"]]
        assert math.isclose(r["n0"], sum(r["energy_expected"].values()) / count * 10 ** (-key[2] / 10))
        assert math.isclose(r["energy_actual"]["useful"], 384)
        assert tuple(r["methods"]) == ALL_METHODS
        for m in r["methods"].values():
            assert m["planned_bits"] == count
            assert 0 <= m["errors"] <= count - m["unknown"]
            assert m["unknown"] == count - 2 * m["evm_valid"]
            assert bool(m["unknown"]) == m["failed"]
            assert 0 <= m["nmse_valid"] <= count // 8
        cells[key[:3]].append(r)
    results = []
    for (channel, spacing, db), batch in cells.items():
        denominator = sum(r["n0"] * r["noise_samples"] for r in batch) / 2
        ratios = [sum(r[key] for r in batch) / denominator for key in ("noise_re_sse", "noise_im_sse")]
        assert len(batch) == 32
        results.append(dict(channel=channel, spacing=spacing, ebn0_db=db, frames=len(batch),
                            noise_axis_ratios=ratios,
                            methods={method: method_summary([r["methods"][method] for r in batch])
                                     for method in ALL_METHODS},
                            pairs={method: paired(batch, method) for method in plan["evaluation"]["cnn_pairs"]}))
    return dict(plan_sha256=plan_sha, checkpoint_sha256=selected["sha256"], selected_epoch=selected["epoch"],
                validation_mse=selected["validation_mse"], epochs=len(epochs), updates=len(updates),
                training_frames=len(manifest["train"]), validation_frames=len(manifest["validation"]),
                holdout_frames=len(all_records), parameters=plan["model"]["parameters"],
                dataset_hashes=dict(holdout=file_sha(dest / "holdout.jsonl"),
                                    manifest=selected["manifest_sha256"]),
                training_seconds=train["wall_seconds"], evaluation_seconds=holdout["wall_seconds"],
                training_peak_bytes=train["peak_bytes"], evaluation_peak_bytes=holdout["peak_bytes"],
                cells=results)


def curves(summary):
    colors = ("#222b32", "#b84424", "#296899", "#28754d", "#7942a7")
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="1240" height="790" '
             'viewBox="0 0 1240 790" role="img" aria-labelledby="title desc">',
             '<title id="title">SignalLab Residual CNN and conventional estimators</title>',
             '<desc id="desc">Five algorithms over two pilot layouts and two channels. '
             'Development holdout only, 32 frames per point.</desc>',
             '<rect width="100%" height="100%" fill="#fff"/>',
             '<g fill="#192530" font-family="Arial,sans-serif">',
             '<text x="38" y="37" font-size="24" font-weight="bold">SignalLab v1.6 · Phase 2 CPU development holdout</text>',
             '<text x="38" y="61" font-size="14">32 frames per condition · Total Eb/N0 · Descriptive results</text>']
    for i, (method, color) in enumerate(zip(ALL_METHODS, colors)):
        x = 38 + i * 180
        parts.append(f'<path d="M{x},83 h22" stroke="{color}" stroke-width="3"/>'
                     f'<text x="{x+28}" y="88" font-size="13">{method}</text>')
    for col, (channel, spacing) in enumerate(itertools.product(("awgn", "rayleigh"), (4, 8))):
        selected = [r for r in summary["cells"] if (r["channel"], r["spacing"]) == (channel, spacing)]
        x = 34 + col * 306
        parts.append(f'<text x="{x}" y="122" font-size="16" font-weight="bold">{channel.upper()} · Δ{spacing}</text>')
        for row, (key, label) in enumerate((("ber", "Penalized BER (log)"), ("evm", "RMS EVM (dB)"),
                                            ("nmse", "NMSE (dB)"))):
            samples = {m: [] for m in ALL_METHODS}
            for r in selected:
                for method, p in r["methods"].items():
                    v = p[key][1] if key == "ber" else p[key]
                    if v is None:
                        continue
                    floor = 1 / p["planned_bits"] if key == "ber" else 1e-8
                    scale = (1, 20, 10)[row]
                    samples[method].append((r["ebn0_db"], scale * math.log10(v or floor), v == 0))
            flat = [y for points in samples.values() for _, y, _ in points]
            lo, hi = math.floor(min(flat)), math.ceil(max(flat))
            hi = max(hi, lo + 1)
            y = 141 + 202 * row
            left, top, width, height = x + 40, y + 25, 235, 123
            parts.append(f'<text x="{x}" y="{y+13}" font-size="13">{label}</text>')
            for mark in range(4):
                py = top + mark * height / 3
                tick = hi - mark * (hi - lo) / 3
                displayed = f"1e{tick:.1f}" if row == 0 else f"{tick:.0f}"
                parts.append(f'<path d="M{left},{py} h{width}" stroke="#d3dde5"/>'
                             f'<text x="{left-4}" y="{py+4}" text-anchor="end" font-size="10">{displayed}</text>')
            for db in (0, 10, 20, 30):
                px = left + width * db / 30
                parts.append(f'<text x="{px}" y="{top+height+17}" text-anchor="middle" font-size="11">{db}</text>')
            parts.append(f'<text x="{left+width/2}" y="{top+height+32}" text-anchor="middle" '
                         'font-size="11">Total Eb/N0 (dB)</text>')
            for method, color in zip(ALL_METHODS, colors):
                points = [(left + width * db / 30, top + height * (hi - value) / (hi - lo), zero)
                          for db, value, zero in samples[method]]
                coords = " ".join(f"{px:.2f},{py:.2f}" for px, py, _ in points)
                parts.append(f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="2"/>')
                for px, py, zero in points:
                    fill = "#fff" if zero else color
                    parts.append(f'<circle cx="{px:.2f}" cy="{py:.2f}" r="3.5" fill="{fill}" stroke="{color}" '
                                 'stroke-width="1.5"/>')
    parts.append('<text x="38" y="768" font-size="12">Hollow markers show observed zero BER at 1/B and '
                 'zero NMSE at −80 dB. Each panel uses its own y-scale.</text></g></svg>')
    return "\n".join(parts) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    out = parser.parse_args().directory
    result = audit_run(out)
    write(out / "summary.json", result)
    with (out / "curves.svg").open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(curves(result))
