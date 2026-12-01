"""Deterministic Phase 2A acceptance fixtures."""
import unittest

import torch

from experiment import (SplitAudit, configure, estimate_csi, fit_training_prior, frame_keys,
                        loss_for, model_from_plan, read_plan, score, seed, training_partition)
from model import ResidualCNN, active_indices, features
from receiver import TrainingSample, csi_digest, fit_lmmse, interpolate
from waveform import ACTIVE, N, Layout, NumericalFailure, PilotObservation, Truth, pool_pilots, simulate, transmit


class Acceptance(unittest.TestCase):
    def fixture(self, spacing):
        layout = Layout(spacing)
        bits = tuple(i % 2 for i in range(layout.bits))
        observation, truth, _ = simulate(layout, bits, ((0, 1 + 0j), (3, 0.15j)), 0)
        return layout, observation, truth

    def test_dimensions_parameters_and_registered_limits(self):
        self.assertEqual(sum(p.numel() for p in ResidualCNN().parameters()), 19234)
        model = ResidualCNN()
        out = model(torch.zeros((3, 4, N), dtype=torch.float32))
        self.assertEqual(out.shape, (3, 2, N))
        with self.assertRaisesRegex(ValueError, "shape-dtype-or-device"):
            model(torch.zeros((3, 5, N)))
        plan, _ = read_plan()
        self.assertEqual([len(list(frame_keys(plan, part))) for part in ("train", "validation", "holdout")],
                         [2048, 512, 512])

    def test_zero_residual_bit_exact_ls_and_mask(self):
        for spacing in (4, 8):
            _, obs, _ = self.fixture(spacing)
            pilot = pool_pilots(obs)
            x, ls = features(pilot)
            self.assertEqual(x.shape, (4, 128))
            self.assertEqual(x[2].sum().item(), 96 // spacing)
            self.assertEqual(x[3, active_indices()[0]].item(), -12)
            self.assertTrue(torch.equal(x[:, 64], torch.zeros(4)))
            self.assertEqual(ls, interpolate(pilot))
            self.assertEqual(estimate_csi(ResidualCNN(), pilot), ls)

    def test_gradients_and_nonfinite_rejection(self):
        plan, _ = read_plan()
        model = model_from_plan(plan)
        x = torch.linspace(-1, 1, 2 * 4 * N).reshape(2, 4, N).requires_grad_()
        y = torch.ones((2, 2, len(ACTIVE)))
        active = torch.tensor(active_indices())
        loss_for(model, x, y, active).backward()
        self.assertTrue(all(p.grad is not None and p.grad.isfinite().all() for p in model.parameters()))
        self.assertGreater(model.head.weight.grad.norm().item(), 0)
        self.assertEqual(model.stem.weight.grad.norm().item(), 0)
        model.zero_grad(set_to_none=True)
        with torch.no_grad():
            model.head.weight.fill_(0.005)
        loss_for(model, x, y, active).backward()
        self.assertGreater(model.stem.weight.grad.norm().item(), 0)
        self.assertTrue(all(block.first.weight.grad.norm().item() > 0 for block in model.blocks))
        self.assertTrue(x.grad.isfinite().all())
        with self.assertRaisesRegex(NumericalFailure, "nonfinite-cnn-input"):
            model(torch.full((1, 4, N), torch.inf))
        with self.assertRaisesRegex(ValueError, "invalid-public-noise"):
            features(PilotObservation((-48, 48), (1 + 0j, 1 + 0j), -1))

    def test_labels_only_change_scoring(self):
        layout, obs, truth = self.fixture(8)
        pilot = pool_pilots(obs)
        model = ResidualCNN()
        with torch.no_grad():
            model.head.bias.copy_(torch.tensor([0.02, -0.01]))
        x, _ = features(pilot)
        _, tx, _ = transmit(layout, truth.bits)
        original = estimate_csi(model, pilot)
        mutated = Truth(tuple(1 - i for i in truth.bits), (1j,) * len(ACTIVE))
        self.assertTrue(torch.equal(features(pilot)[0], x))
        self.assertEqual(estimate_csi(model, pilot), original)
        a = score(layout, obs, truth, tx, original, (), 0)
        b = score(layout, obs, mutated, tx, original, (), 0)
        self.assertEqual(a["planned_bits"], b["planned_bits"])
        self.assertEqual(a["errors"] + b["errors"], layout.bits)
        with self.assertRaises(AttributeError):
            estimate_csi(model, truth)

    def test_split_gate_and_training_only_covariance(self):
        plan, _ = read_plan()
        key = next(frame_keys(plan, "train"))
        self.assertEqual(len({seed(plan, split, key, role) for split in ("train", "validation", "holdout")
                              for role in ("taps", "payload", "noise")}), 9)
        with self.assertRaisesRegex(ValueError, "holdout-data-forbidden"):
            training_partition(plan, "holdout", SplitAudit(), 0)
        audit = SplitAudit()
        item = dict(parent="train/1", csi="h", payload="b", noise="n", channel="rayleigh")
        audit.add(item)
        for key, value in (("csi", "h"), ("payload", "b"), ("noise", "n"), ("parent", "train/1")):
            other = dict(parent="holdout/1", csi="x", payload="y", noise="z", channel="rayleigh")
            other[key] = value
            with self.assertRaisesRegex(ValueError, "cross-split"):
                audit.add(other)
        a = tuple(1 + (1j if i % 2 else 0.25) for i in range(len(ACTIVE)))
        b = tuple(1 - (1j if i % 2 else 0.25) for i in range(len(ACTIVE)))
        fixture = (TrainingSample("train", "a", a), TrainingSample("train", "b", b))
        prior = fit_training_prior([a, b], 0.05)
        oracle = fit_lmmse(fixture, (("a", csi_digest(a)), ("b", csi_digest(b))),
                          (("holdout", csi_digest((1j,) * len(ACTIVE))),))
        self.assertTrue(torch.equal(prior["mean"], torch.tensor(oracle.mean, dtype=torch.complex128)))
        self.assertTrue(torch.allclose(prior["covariance"],
                                      torch.tensor(oracle.covariance, dtype=torch.complex128),
                                      atol=1e-14, rtol=0))


if __name__ == "__main__":
    plan, _ = read_plan()
    configure(plan)
    unittest.main(verbosity=2)
