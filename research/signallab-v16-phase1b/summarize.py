"""Audit complete raw records and derive descriptive cell summaries and curves."""

import argparse
import itertools
import json
import math
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from baseline import METHODS, PLAN_SHA, read_plan, write_json

COUNTERS = ("errors", "unknown", "planned_bits", "nmse_sse", "nmse_energy", "nmse_valid",
            "evm_sse", "evm_energy", "evm_valid")


def ratio(a, b):
    return a / b if b else None


def total_energy(terms):
    return sum(terms.values())


def summarize(plan, raw, numeric, provenance):
    cells = defaultdict(list)
    identities = {}
    waveforms = {}
    observations = set()
    training = dict(provenance["training"])
    held_out = dict(provenance["development"])
    if (set(training) & set(held_out) or set(training.values()) & set(held_out.values())
            or len(training) != plan["training"]["groups"] or len(held_out) !=
            len(plan["channels"]) * plan["evaluation"]["frames_per_cell"]):
        raise ValueError("invalid-provenance")
    for row in raw:
        channel, spacing, db = key = (row["channel"], row["spacing"], row["ebn0_db"])
        who = row["parent"]
        signature = tuple(row[k] for k in ("csi_sha256", "payload_sha256", "noise_sha256"))
        if identities.setdefault(who, signature) != signature or held_out.get(who) != signature[0]:
            raise ValueError("changed-parent-source")
        wave = row["waveform_sha256"]
        if waveforms.setdefault((who, spacing), wave) != wave:
            raise ValueError("changed-waveform-across-ebn0")
        obs = row["observation_sha256"]
        if obs is not None:
            if obs in observations:
                raise ValueError("duplicate-observation")
            observations.add(obs)
        bits = {4: 576, 8: 672}[spacing]
        if (row["common_layout_bits"] != 576 or set(row["methods"]) != set(METHODS)
                or not math.isclose(row["n0"], total_energy(row["energy_expected"]) / bits * 10 ** (-db / 10))
                or not math.isclose(row["energy_actual"]["useful"], 384)
                or row["energy_expected"]["cross_cp"] != 0):
            raise ValueError("layout-energy-or-method-invariant")
        for m in row["methods"].values():
            if (m["planned_bits"] != bits or not 0 <= m["errors"] <= bits - m["unknown"]
                    or m["unknown"] != bits - 2 * m["evm_valid"]
                    or not 0 <= m["nmse_valid"] <= bits // 8
                    or bool(m["unknown"]) != m["failed"]):
                raise ValueError("invalid-metric-denominator")
        cells[key].append(row)
    expected = itertools.product(plan["channels"], plan["pilot_spacings"], plan["ebn0_db"])
    if set(cells) != set(expected) or len(raw) != plan["limits"]["max_eval_total"]:
        raise ValueError("incomplete-development-matrix")
    if len(identities) != len(held_out):
        raise ValueError("incomplete-parent-coverage")
    if any(len({source[i] for source in identities.values()}) != len(identities) for i in (1, 2)):
        raise ValueError("duplicate-payload-or-noise-parent")
    groups = []
    issues = []
    limits = plan["metrics"]
    for (channel, spacing, db), selected in sorted(cells.items()):
        count = plan["evaluation"]["frames_per_cell"]
        if len(selected) != count or {row["group"] for row in selected} != set(range(count)):
            raise ValueError("missing-or-repeated-cell-frame")
        if any(row["parent"] != f"evaluation/{channel}/{row['group']:03}" for row in selected):
            raise ValueError("invalid-cell-parent-key")
        n0 = selected[0]["n0"]
        if any(row["n0"] != n0 for row in selected):
            raise ValueError("varying-noise-variance-within-cell")
        samples = sum(row["noise_samples"] for row in selected)
        n_re = sum(row["noise_re_sse"] for row in selected) / (n0 * samples / 2)
        n_im = sum(row["noise_im_sse"] for row in selected) / (n0 * samples / 2)
        low, high = limits["noise_relative_moment_limits"]
        if not all(low <= m <= high for m in (n_re, n_im, (n_re + n_im) / 2)):
            issues.append(f"noise-energy:{channel}/d{spacing}/{db}")
        combined = {}
        paired = {}
        failed = 0
        for method in METHODS:
            by_frame = [row["methods"][method] for row in selected]
            totals = {k: sum(m[k] for m in by_frame) for k in COUNTERS}
            bits = totals["planned_bits"]
            e, u = totals["errors"], totals["unknown"]
            reasons = Counter()
            for m in by_frame:
                reasons.update(m["reasons"])
            failed += sum(m["failed"] for m in by_frame)
            combined[method] = dict(**totals, ber_lower=e / bits, ber_upper=(e + u) / bits,
                                    ber_failure_penalized=(e + u) / bits,
                                    nmse=ratio(totals["nmse_sse"], totals["nmse_energy"]),
                                    evm_rms=(math.sqrt(totals["evm_sse"] / totals["evm_energy"])
                                             if totals["evm_energy"] else None),
                                    nmse_coverage=totals["nmse_valid"] / (bits // 8),
                                    evm_coverage=totals["evm_valid"] / (bits // 2),
                                    failed_frames=sum(m["failed"] for m in by_frame),
                                    reasons=dict(reasons),
                                    estimate_detect_median_ms=statistics.median(
                                        m["estimate_detect_ns"] for m in by_frame) / 1e6)
            if method != "dft-ls":
                reference = [row["methods"]["dft-ls"] for row in selected]
                differences = [(a["errors"] - b["errors"] - b["unknown"],
                                a["errors"] + a["unknown"] - b["errors"])
                               for a, b in zip(by_frame, reference)]
                lower = sum(lo for lo, _ in differences) / bits
                upper = sum(hi for _, hi in differences) / bits
                paired[method] = dict(lower=lower, upper=upper,
                                      better=sum(hi < 0 for _, hi in differences),
                                      worse=sum(lo > 0 for lo, _ in differences),
                                      exact_tie=sum(lo == hi == 0 for lo, hi in differences),
                                      unresolved=sum(lo <= 0 <= hi and lo != hi for lo, hi in differences))
        groups.append(dict(channel=channel, spacing=spacing, ebn0_db=db, frames=count, n0=n0,
                           noise_relative_re=n_re, noise_relative_im=n_im,
                           noise_relative_complex=(n_re + n_im) / 2,
                           expected_energy=total_energy(selected[0]["energy_expected"]),
                           actual_energy_mean=statistics.mean(total_energy(row["energy_actual"])
                                                              for row in selected),
                           shared_wall_seconds=sum(r["shared_ns"] for r in selected) / 1e9,
                           frame_wall_seconds=sum(r["total_ns"] for r in selected) / 1e9,
                           failed_branches=failed, methods=combined, pairs_vs_dft_ls=paired))

    if numeric["half_relative_frobenius"] > limits["covariance_half_relative_frobenius_limit"]:
        issues.append("covariance-half-instability")
    if numeric["hermitian_error"] > 1e-10 or numeric["minimum_diagonal"] <= 0:
        issues.append("invalid-covariance")
    if (len(numeric["matrices"]) != len(plan["ebn0_db"]) * len(plan["pilot_spacings"])
            or any(row["condition_upper_bound"] > limits["condition_upper_limit"]
                   or row["scaled_residual"] > limits["scaled_residual_limit"]
                   for row in numeric["matrices"])
            or any(bound > limits["condition_upper_limit"] for bound in numeric["dft_bounds"].values())):
        issues.append("conditioning-or-residual")
    if numeric["rejected"] != dict(singular="lmmse-degenerate-covariance",
                                   near_singular="lmmse-degenerate-covariance"):
        issues.append("degenerate-matrix-fixtures")
    return dict(frames=len(raw), parent_groups=len(identities), numerical_issues=issues, cells=groups)


def plot_svg(summary):
    colors = ("#16191c", "#b63d22", "#075c96", "#217447")
    width, height = 1200, 795
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
           f'viewBox="0 0 {width} {height}" role="img" aria-labelledby="title desc">',
           '<title id="title">Phase 1B traditional OFDM receiver curves</title>',
           '<desc id="desc">Four channel and pilot-spacing panels by three quality metrics. '
           'Each condition uses 64 development frames. Hollow circles flag zero BER or zero NMSE.</desc>',
           '<rect width="100%" height="100%" fill="#fff"/>',
           '<g font-family="Arial,sans-serif" fill="#1f2933">',
           '<text x="40" y="37" font-size="25" font-weight="bold">SignalLab v1.6 · Phase 1B development curves</text>',
           '<text x="40" y="61" font-size="14">64 frames per condition · Total Eb/N0 · Descriptive only</text>']
    for i, (method, color) in enumerate(zip(METHODS, colors)):
        x = 40 + i * 175
        svg.append(f'<path d="M{x},86 h24" stroke="{color}" stroke-width="3"/>'
                   f'<text x="{x+32}" y="91" font-size="13">{method}</text>')
    for col, (channel, spacing) in enumerate(itertools.product(("awgn", "rayleigh"), (4, 8))):
        cells = [row for row in summary["cells"] if (row["channel"], row["spacing"]) == (channel, spacing)]
        x = 48 + col * 290
        svg.append(f'<text x="{x}" y="123" font-size="16" font-weight="bold">{channel.upper()} · Δ{spacing}</text>')
        for row, (key, label) in enumerate((("ber_failure_penalized", "BER (log)"),
                                          ("evm_rms", "RMS EVM (dB)"), ("nmse", "NMSE (dB)"))):
            y = 140 + 202 * row
            dataset = {}
            for method in METHODS:
                values = []
                for cell in cells:
                    info = cell["methods"][method]
                    value = info[key]
                    if value is not None:
                        zero = value == 0
                        if row == 0:
                            value = math.log10(value or (1 / info["planned_bits"]))
                        elif row == 1:
                            value = 20 * math.log10(value or 1e-8)
                        else:
                            value = 10 * math.log10(value or 1e-8)
                        values.append((cell["ebn0_db"], value, zero))
                dataset[method] = values
            lower = min(p[1] for samples in dataset.values() for p in samples)
            upper = max(p[1] for samples in dataset.values() for p in samples)
            lower = math.floor(lower)
            upper = max(lower + 1, math.ceil(upper))
            svg.append(f'<text x="{x}" y="{y+13}" font-size="13">{label}</text>')
            left, top, chart_w, chart_h = x + 38, y + 24, 225, 124
            for mark in range(4):
                py = top + chart_h * mark / 3
                value = upper - (upper - lower) * mark / 3
                tick = f"1e{value:.1f}" if row == 0 else f"{value:.0f}"
                svg.append(f'<path d="M{left},{py} h{chart_w}" stroke="#d8e0e7"/>'
                           f'<text x="{left-4}" y="{py+4}" text-anchor="end" font-size="10">{tick}</text>')
            for db in (0, 10, 20, 30):
                px = left + chart_w * db / 30
                svg.append(f'<text x="{px}" y="{top+chart_h+17}" text-anchor="middle" '
                           f'font-size="11">{db}</text>')
            svg.append(f'<text x="{left+chart_w/2}" y="{top+chart_h+32}" text-anchor="middle" '
                       f'font-size="11">Total Eb/N0 (dB)</text>')
            for method, color in zip(METHODS, colors):
                points = [(left + chart_w * db / 30, top + chart_h * (upper - v) / (upper - lower), zero)
                          for db, v, zero in dataset[method]]
                coords = " ".join(f"{px:.2f},{py:.2f}" for px, py, _ in points)
                svg.append(f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="2"/>')
                for px, py, zero in points:
                    svg.append(f'<circle cx="{px:.2f}" cy="{py:.2f}" r="3.5" '
                               f'fill="{("#fff" if zero else color)}" stroke="{color}" stroke-width="1.6"/>')
    svg.append('<text x="40" y="777" font-size="12">Hollow markers: zero observed BER shown at 1/B, '
               'zero NMSE shown at −80 dB. Original values remain zero. Panels use separate y-scales.</text>'
               '</g></svg>')
    return "\n".join(svg) + "\n"


def main(destination):
    metadata = json.loads((destination / "run.json").read_text(encoding="utf8"))
    if metadata["status"] != "complete" or metadata["plan_sha256"] != PLAN_SHA:
        raise ValueError("run-did-not-complete-on-registered-plan")
    with (destination / "frames.jsonl").open(encoding="utf8") as stream:
        records = [json.loads(line) for line in stream]
    if metadata["frames"] != len(records):
        raise ValueError("run-frame-count-mismatch")
    result = summarize(read_plan(), records,
                       json.loads((destination / "numeric.json").read_text(encoding="utf8")),
                       json.loads((destination / "provenance.json").read_text(encoding="utf8")))
    write_json(destination / "summary.json", result)
    with (destination / "curves.svg").open("x", encoding="utf8", newline="\n") as handle:
        handle.write(plot_svg(result))
    return 2 if result["numerical_issues"] else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    raise SystemExit(main(parser.parse_args().run_dir))
