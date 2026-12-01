"""Audit frozen Phase 3B frame records and produce descriptive paired tables."""
import argparse
import collections
import hashlib
import math
from pathlib import Path

from common import CHECKPOINT, HERE, PRIOR, evm_distribution, load, rows
from experiment import ALL_METHODS, file_sha, write
from analyze import method_summary, paired
from validate import identity, records, source_fingerprints


def summarize(directory):
    plan_path = HERE / "validation-plan.json"
    plan = load(plan_path)
    status = load(directory / "run.json")
    metadata = plan_path.read_bytes().replace(b"\r\n", b"\n")
    expected_hash = hashlib.sha256(metadata).hexdigest()
    assert status["plan_sha256"] == expected_hash and status["status"] == "complete"
    assert (status["checkpoint_sha256"], status["prior_sha256"]) == (CHECKPOINT, PRIOR)
    assert status["frames"] == plan["frames_total"]
    assert status["wall_seconds"] < plan["wall_seconds"] and status["peak_bytes"] < plan["peak_bytes"]
    data = rows(directory / "frames.jsonl")
    expected = list(records(plan))
    assert len(data) == len(expected)
    cells = collections.defaultdict(list)
    past = source_fingerprints()
    observations = set()
    for row, key in zip(data, expected):
        assert (row["profile"], row["spacing"], row["ebn0_db"], row["frame"]) == key
        assert row["source"]["parent"] == identity(*key)
        for name, known in past.items():
            assert row["source"][name] not in known
            known.add(row["source"][name])
        n = {4: 576, 8: 672}[row["spacing"]]
        assert math.isclose(row["n0"], sum(row["energy_expected"].values()) / n * 10 ** (-key[2] / 10))
        assert math.isclose(row["energy_actual"]["useful"], 384)
        if row["observation_sha256"] is not None:
            assert row["observation_sha256"] not in observations
            observations.add(row["observation_sha256"])
        assert tuple(row["methods"]) == ALL_METHODS
        for info in row["methods"].values():
            assert info["planned_bits"] == n and 0 <= info["errors"] <= n - info["unknown"]
            assert info["unknown"] == n - 2 * info["evm_valid"]
            assert bool(info["unknown"]) == info["failed"] and 0 <= info["nmse_valid"] <= n // 8
        cells[key[:3]].append(row)

    summary = []
    for (profile, spacing, db), group in cells.items():
        assert len(group) == plan["frames_per_cell"]
        theoretical = sum(r["n0"] * r["noise_samples"] for r in group) / 2
        noise_ratios = [sum(r[k] for r in group) / theoretical for k in ("noise_re_sse", "noise_im_sse")]
        results = {}
        for m in ALL_METHODS:
            metrics = [r["methods"][m] for r in group]
            tail = evm_distribution(metrics)
            extreme = max(group, key=lambda r: r["methods"][m]["evm_sse"])
            total = sum(r["evm_sse"] for r in metrics)
            tail["top_sse_share"] = extreme["methods"][m]["evm_sse"] / total if total else None
            tail["top_sse_parent"] = extreme["source"]["parent"]
            results[m] = dict(**method_summary(metrics), tail=tail)
        summary.append(dict(profile=profile, spacing=spacing, ebn0_db=db, frames=len(group),
                            noise_axis_ratios=noise_ratios,
                            shared_ms=sum(r["timing_shared_ns"] for r in group)/1e6/len(group),
                            methods=results,
                            cnn_pairs={m: paired(group, m) for m in ALL_METHODS if m != "residual-cnn"}))
    return dict(**status, frames_sha256=file_sha(directory / "frames.jsonl"), cells=summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    dest = parser.parse_args().directory
    write(dest / "summary.json", summarize(dest))
