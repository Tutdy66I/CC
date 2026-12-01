"""Fixed unit tests for Phase 1B routing, metrics and split definitions."""

import unittest

from baseline import (METHODS, Layout, S, evaluate_cell, estimates, payload_for,
                      read_plan, seed)
from receiver import Prior, assess
from waveform import ACTIVE, N, simulate, transmit


class DevelopmentTests(unittest.TestCase):
    def test_budget_and_rng_domains(self):
        plan = read_plan()
        self.assertEqual(plan["training"]["groups"], 96)
        self.assertEqual(plan["evaluation"]["frames_per_cell"], 64)
        self.assertEqual(plan["limits"]["max_eval_total"], 1024)
        streams = {seed(plan, split, channel, index, role)
                   for split in ("training", "evaluation")
                   for channel in plan["channels"]
                   for index in range(2)
                   for role in plan["rng"]["roles"]}
        self.assertEqual(len(streams), 24)
        self.assertEqual(seed(plan, "training", "rayleigh", 0, "taps"),
                         seed(plan, "training", "rayleigh", 0, "taps"))

    def test_common_virtual_payload(self):
        dense, sparse = Layout(4), Layout(8)
        virtual = tuple((j ^ (j >> 3)) & 1 for j in range(2 * N * S))
        lookup = []
        for layout in (dense, sparse):
            bits = payload_for(layout, virtual)
            lookup.append({(s, k): bits[2 * i:2 * i + 2]
                           for i, (s, k) in enumerate((s, k) for s in range(S)
                                                        for k in layout.data)})
        common = lookup[0].keys() & lookup[1].keys()
        self.assertEqual(len(common) * 2, 576)
        self.assertTrue(all(lookup[0][key] == lookup[1][key] for key in common))

    def test_branch_counts_and_metrics_match_reference(self):
        layout = Layout(8)
        shape = len(ACTIVE)
        prior = Prior((1 + 0j,) * shape,
                      tuple(tuple(complex(i == j) for j in range(shape)) for i in range(shape)))
        virtual = tuple(j % 2 for j in range(2 * N * S))
        bits = payload_for(layout, virtual)
        waveform, data, _ = transmit(layout, bits)
        obs, truth, _ = simulate(layout, bits, ((0, 1 + 0j),), 0)
        expected = assess(layout, obs, truth, prior)
        methods = estimates(layout, obs, truth, data, prior)
        self.assertEqual(tuple(methods), METHODS)
        for method, row in methods.items():
            ref = expected[method]
            self.assertEqual((row["errors"], row["unknown"], row["planned_bits"]),
                             (ref.errors, ref.unknown, ref.denominator))
            self.assertEqual(row["evm_valid"], layout.bits // 2)
            self.assertLess(row["evm_sse"], 1e-20)
            self.assertLess(row["nmse_sse"], 1e-20)
        failure = estimates(layout, None, truth, data, prior, "fixture-erasure")
        for row in failure.values():
            self.assertEqual((row["errors"], row["unknown"], row["planned_bits"], row["evm_valid"]),
                             (0, layout.bits, layout.bits, 0))
            self.assertEqual(row["reasons"], {"fixture-erasure": 1})
        cell = evaluate_cell(read_plan(), layout, 10, "awgn", 0,
                             (((0, 1 + 0j),), virtual, (0j,) * len(waveform)), prior)
        self.assertEqual(cell["methods"]["perfect-csi"]["errors"], 0)
        self.assertEqual(cell["common_layout_bits"], 576)
        self.assertEqual(cell["observation_sha256"], cell["observation_sha256"].lower())


if __name__ == "__main__":
    unittest.main(verbosity=2)
