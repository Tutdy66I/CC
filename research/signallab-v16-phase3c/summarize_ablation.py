"""Audit both registered partitions and compute all planned paired ablations."""
import argparse
import collections
import math
import statistics
from pathlib import Path

from ablation import METHODS, add_source, file_sha, history, keys, load, parent, pick, plan_and_hash
from ablation import rows, write, CHECKPOINT, PRIOR
from common import evm_distribution
from analyze import method_summary


def comparison(batch, lhs, rhs):
    lo, hi, wins, losses, ties = 0, 0, 0, 0, 0
    planned = 0
    for pair in batch:
        a, b = pair["arms"][lhs], pair["arms"][rhs]
        diff = a["errors"] - b["errors"]
        lower, upper = diff - b["unknown"], diff + a["unknown"]
        lo += lower
        hi += upper
        planned += a["planned_bits"]
        wins += upper < 0
        losses += lower > 0
        ties += lower == upper == 0
    return dict(ber=[lo / planned, hi / planned], lower_ber_frames=wins,
                higher_ber_frames=losses, ties=ties, unresolved=len(batch) - wins - losses - ties)


def audit_partition(root, stage, plan, digest, seen, lock):
    src = root / stage
    status = load(src / "run.json")
    raw_path = src / "frames.jsonl"
    assert status["status"] == "complete" and status["error"] is None
    assert status["plan_sha256"] == digest
    assert (status["frozen_checkpoint_sha256"], status["frozen_prior_sha256"]) == (CHECKPOINT, PRIOR)
    assert status["selected_sha256"] == file_sha(root / "calibration/selected.json")
    assert status["raw_sha256"] == file_sha(raw_path)
    assert status["wall_seconds"] <= plan["wall_seconds_each"] and status["peak_bytes"] < plan["peak_bytes"]
    raw = rows(raw_path)
    expected = list(keys(plan, stage))
    assert len(raw) == len(expected) == status["frames"]
    if stage == "calibration":
        names = {"residual-cnn/zf"}
        names.update(f"hybrid-{j}/zf" for j in plan["hybrid"]["tau"])
        names.update(f"residual-cnn/reg-{j}" for j in plan["eq"]["gain_caps"])
    else:
        names = {f"{m}/{e}" for m in METHODS for e in ("zf","regularized")}
    actual_observations = set()
    for x, key in zip(raw, expected):
        assert (x["profile"], x["spacing"], x["ebn0_db"], x["frame"]) == key
        assert x["source"]["parent"] == parent(stage, key)
        add_source(seen, x["source"])
        if x["observation_sha256"]:
            assert x["observation_sha256"] not in actual_observations
            actual_observations.add(x["observation_sha256"])
        bits = {4:576,8:672}[x["spacing"]]
        assert math.isclose(x["n0"], sum(x["energy_expected"].values()) / bits * 10**(-x["ebn0_db"]/10))
        assert math.isclose(x["energy_actual"]["useful"],384)
        assert set(x["arms"]) == names
        for name,m in x["arms"].items():
            assert m["planned_bits"] == bits and 0 <= m["errors"] <= bits - m["unknown"]
            assert m["unknown"] == bits - 2 * m["evm_valid"]
            assert bool(m["unknown"]) == m["failed"] and 0 <= m["nmse_valid"] <= bits//8
            if m["maximum_gain"] is not None and not name.endswith("/zf"):
                cap = lock["cap"] if stage == "evaluation" else int(name.rsplit("-",1)[1])
                assert m["maximum_gain"] <= cap*(1+1e-12)
        if stage == "evaluation":
            for method in METHODS:
                a,b = x["arms"][f"{method}/zf"],x["arms"][f"{method}/regularized"]
                assert a["nmse_valid"] == b["nmse_valid"]
                # The inherited scorer accumulates sequentially; Python sum uses compensation.
                assert all(math.isclose(a[k], b[k], rel_tol=1e-14, abs_tol=1e-14)
                           for k in ("nmse_sse", "nmse_energy"))
        for item in x["weights"].values():
            assert item["dft_weight"] is None or 0 <= item["dft_weight"] <= 1
    return raw,status


def aggregate(batch, names):
    arm = {}
    for name in names:
        metrics = [r["arms"][name] for r in batch]
        tails = evm_distribution(metrics)
        peak = max((m["maximum_gain"] for m in metrics if m["maximum_gain"] is not None),default=None)
        max_sse = max(metrics,key=lambda m:m["evm_sse"])
        total_sse = sum(m["evm_sse"] for m in metrics)
        tails["top_sse_share"] = max_sse["evm_sse"]/total_sse if total_sse else None
        tails["top_sse_parent"] = batch[metrics.index(max_sse)]["source"]["parent"]
        arm[name] = dict(**method_summary(metrics), tail=tails, maximum_gain=peak)
    comparisons = {}
    for name in METHODS:
        comparisons[f"equalizer:{name}"] = comparison(batch,f"{name}/regularized",f"{name}/zf")
    for eq in ("zf","regularized"):
        for m in ("residual-cnn","dft-ls","lmmse","ls-linear","perfect-csi"):
            comparisons[f"hybrid-minus-{m}:{eq}"] = comparison(batch,f"hybrid/{eq}",f"{m}/{eq}")
    comparisons["joint-minus-original"] = comparison(batch,"hybrid/regularized","residual-cnn/zf")
    return arm,comparisons


def gate(plan,cells):
    cfg = plan["criteria"]
    id_high = [c for c in cells if c["profile"]=="in-domain" and c["ebn0_db"]==30]
    ood = [c for c in cells if c["profile"]=="delay-ood"]
    low = [c for c in cells if c["ebn0_db"]==0]
    high = [c for c in cells if c["ebn0_db"]==30]
    def ber(c,name):return c["arms"][name]["ber"][1]
    def improvement(c):return ber(c,"residual-cnn/zf")-ber(c,"hybrid/zf")
    id_ber = statistics.mean(improvement(c) for c in id_high)
    id_nmse = min(c["arms"]["residual-cnn/zf"]["nmse"]-c["arms"]["hybrid/zf"]["nmse"] for c in id_high)
    ood_penalty = max(-improvement(c) for c in ood)
    def tail(c,name):return c["arms"][name]["tail"]["p95"]
    low_ratio = max(tail(c,"hybrid/regularized") for c in low)/max(tail(c,"hybrid/zf") for c in low)
    high_ratio = max(c["arms"]["hybrid/regularized"]["evm"]/c["arms"]["hybrid/zf"]["evm"] for c in high)
    reg_ber = max(ber(c,"hybrid/regularized")-ber(c,"hybrid/zf") for c in cells)
    strong_gap = max(ber(c,"hybrid/regularized")-min(ber(c,m+"/regularized")
                      for m in ("lmmse","dft-ls")) for c in cells)
    values = dict(id_30_mean_ber_improvement=id_ber,id_30_min_nmse_improvement=id_nmse,
                  ood_max_ber_increase=ood_penalty,reg_low_snr_p95_ratio=low_ratio,
                  reg_high_snr_max_evm_ratio=high_ratio,reg_max_ber_increase=reg_ber,
                  max_gap_to_strong_baseline=strong_gap)
    passes = dict(id_30_ber=id_ber>=cfg["id_30_ber_improvement_min"],
                  id_30_nmse=id_nmse>cfg["id_30_nmse_improvement_min"],
                  ood_ber=ood_penalty<=cfg["ood_max_ber_increase"],
                  regularizer_low_snr_tail=low_ratio<=cfg["reg_low_snr_p95_ratio_max"],
                  regularizer_high_snr_evm=high_ratio<=cfg["reg_high_snr_evm_ratio_max"],
                  regularizer_ber=reg_ber<=cfg["reg_ber_increase_max"],
                  strong_baseline_gap=strong_gap<=cfg["strong_baseline_gap_max"])
    return dict(values=values,passes=passes,select_final=all(passes.values()))


def audit(root):
    plan,digest = plan_and_hash()
    lock = load(root/"calibration/selected.json")
    seen = history()
    cal, cs = audit_partition(root,"calibration",plan,digest,seen,lock)
    recomputed = dict(**pick(plan,cal),calibration_sha256=cs["raw_sha256"],plan_sha256=digest)
    # Round trip normalizes JSON dictionary keys and sequence types.
    import json
    assert json.loads(json.dumps(recomputed)) == lock
    ev, es = audit_partition(root,"evaluation",plan,digest,seen,lock)
    conditions = collections.defaultdict(list)
    for row in ev:
        conditions[(row["profile"],row["spacing"],row["ebn0_db"])].append(row)
    cells = []
    for (profile,spacing,db), group in conditions.items():
        assert len(group)==plan["evaluation"]["frames_per_cell"]
        arms,pairs = aggregate(group,group[0]["arms"])
        weights = [r["weights"][str(lock["tau"])]["dft_weight"] for r in group]
        weights = [w for w in weights if w is not None]
        nominal = sum(r["n0"]*r["noise_samples"] for r in group)/2
        cells.append(dict(profile=profile,spacing=spacing,ebn0_db=db,frames=len(group),arms=arms,
                          comparisons=pairs,dft_weight_mean=statistics.mean(weights) if weights else None,
                          noise_axis_ratios=[sum(r[k] for r in group)/nominal for k in ("noise_re_sse","noise_im_sse")]))
    return dict(locked=lock,calibration=cs,evaluation=es,cells=cells,criterion=gate(plan,cells))


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path)
    folder=parser.parse_args().directory
    write(folder/"summary.json",audit(folder))
