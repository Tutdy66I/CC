"""Fixed engineering fixtures and independent analytic or direct-sum checks."""

import cmath
import json
import math
import unittest
from pathlib import Path

from receiver import (METHODS, NumericalFailure, Prior, TrainingSample, assess, csi_digest,
                      detect, dft_factor, dft_ls, factor_qr, fit_lmmse, interpolate, lmmse)
from waveform import (ACTIVE, N, S, Layout, Observation, PilotObservation, Truth, add_noise,
                      channel_response, energy, expected_energy, fir, pilot_grid, pool_pilots,
                      rayleigh_taps, simulate,
                      tail, total_eb_noise, transform, transmit, unit_noise)

TRAIN = (
    ("train-positive", "3a6f36c839439b6d122dbd9346dc9d026e8328e97b5022bd139f7183e3dba3b2"),
    ("train-negative", "189a75033aa74e77b693a3330959fed65dd1bc6b531ae7fe66056c98928ea704"),
)
MODE = tuple(1j if i % 2 else 1 for i in range(len(ACTIVE)))
SAMPLES = tuple(TrainingSample("train", parent, tuple(1 + sign * value for value in MODE))
                for (parent, _), sign in zip(TRAIN, (1, -1)))
FIXED_TAPS = ((0, 0.8 + 0.1j), (1, 0.1 - 0.12j), (3, 0.15j), (7, -0.04 + 0.03j))
HOLDOUT = (("unit-evaluation", csi_digest((1 + 0j,) * len(ACTIVE))),
           ("multipath-evaluation", csi_digest(channel_response(FIXED_TAPS))))
LEGACY = Path(__file__).resolve().parents[2] / "react-app" / "tests" / "fixtures"


def direct_ft(values, inverse=False):
    sign = 1 if inverse else -1
    count = len(values)
    return tuple(sum(value * cmath.rect(1, sign * math.tau * (k * j % count) / count)
                     for j, value in enumerate(values)) / math.sqrt(count)
                 for k in range(count))


def payload(layout):
    return tuple(((i * 13 + 7) ^ (i >> 2)) & 1 for i in range(layout.bits))


def emit(name, **fields):
    print(json.dumps(dict(fixture=name, **fields), sort_keys=True, allow_nan=False), flush=True)


class ReferenceFixtures(unittest.TestCase):
    def close(self, actual, expected):
        error = abs(actual - expected)
        self.assertLessEqual(error, 1e-10 + 1e-10 * abs(expected),
                             f"{actual!r} versus {expected!r}")
        return error

    def vector(self, actual, expected):
        self.assertEqual(len(actual), len(expected))
        return max((self.close(a, b) for a, b in zip(actual, expected)), default=0)

    def test_legacy_transforms_and_interpolation(self):
        legacy = json.loads((LEGACY / "ofdm-v13-reference.json").read_text(encoding="utf8"))
        errors = []
        for case in legacy["transforms"]:
            x = tuple(complex(*pair) for pair in case["x"])
            for inverse, key in enumerate(("forward", "inverse")):
                errors.append(self.vector(transform(x, inverse),
                                          tuple(complex(*p) for p in case[key])))
        legacy = json.loads((LEGACY / "ofdm-comb-reference.json").read_text(encoding="utf8"))
        for case in legacy["vectors"]:
            p = PilotObservation(tuple(case["positions"]),
                                 tuple(complex(*pair) for pair in case["values"]), 0)
            errors.append(self.vector(interpolate(p, tuple(case["targets"])),
                                      tuple(complex(*p) for p in case["estimate"])))
        emit("legacy", comparisons=len(errors), max_error=max(errors))

    def test_fft_parseval_fir_and_pilot_coordinates(self):
        x = tuple(complex((j * 5) % 11 - 5, (j * 3) % 7 - 3) / 4 for j in range(N))
        spectrum = transform(x)
        error = self.vector(spectrum, direct_ft(x))
        self.vector(transform(spectrum, inverse=True), x)
        self.close(energy(spectrum), energy(x))
        taps = ((0, 0.75 + 0.2j), (3, -0.21 + 0.11j), (7, 0.3j))
        expected = tuple(sum(gain * x[t - d] for d, gain in taps if 0 <= t - d < len(x))
                         for t in range(len(x) + 7))
        self.vector(fir(x, taps), expected)
        for spacing, count, bits in ((4, 24, 576), (8, 12, 672)):
            layout = Layout(spacing)
            self.assertEqual(layout.pilots,
                             tuple(k for k in range(-48, 49, spacing) if k))
            self.assertEqual((len(layout.pilots), layout.bits), (count, bits))
            probe = PilotObservation(layout.pilots, tuple(complex(k, -2 * k) for k in layout.pilots), 0)
            estimated = interpolate(probe)
            self.vector(estimated, tuple(complex(k, -2 * k) for k in ACTIVE))
            self.assertEqual(estimated[ACTIVE.index(1)], 1 - 2j)
        emit("fft-fir-grid", direct_dft_max_error=error, energy_error=abs(energy(spectrum) - energy(x)))

    def test_expected_and_actual_cp_and_total_eb(self):
        for layout in (Layout(4), Layout(8), Layout(8, 0)):
            bits = payload(layout)
            waveform, data_grids, actual = transmit(layout, bits)
            # Construct and transform a separate signed-frequency grid.
            pilot = [0j] * N
            for k in layout.pilots:
                index = k % N
                signbits = ((13 * index + 7) ^ (index >> 2)) % 4
                pilot[index] = complex(1 - (signbits & 2), 1 - 2 * (signbits & 1)) / math.sqrt(2)
            pilot_time = direct_ft(pilot, True)
            pilot_tail = pilot_time[N - layout.cp:]
            epcp = S * sum(abs(v) ** 2 for v in pilot_tail)
            edcp = S * layout.cp * len(layout.data) / N
            expected = expected_energy(layout)
            errors = [self.close(expected.pilot_cp, epcp), self.close(expected.data_cp, edcp)]
            self.assertEqual(len(waveform), S * (N + layout.cp))
            self.close(expected.useful, 384)
            realized_data = cross = 0.0
            for grid in data_grids:
                data_tail = direct_ft(grid, True)[N - layout.cp:]
                realized_data += sum(abs(v) ** 2 for v in data_tail)
                cross += 2 * sum((d * p.conjugate()).real for d, p in zip(data_tail, pilot_tail))
            errors.extend((self.close(actual.data_cp, realized_data),
                           self.close(actual.cross_cp, cross), self.close(actual.pilot_cp, epcp),
                           self.close(actual.total, sum(abs(v) ** 2 for v in waveform))))
            variance = total_eb_noise(layout, 10)
            self.close(variance, (384 + edcp + epcp) / (10 * layout.bits))
            if not layout.cp:
                self.assertEqual((actual.pilot_cp, actual.data_cp, actual.cross_cp, tail((1j,), 0)),
                                 (0, 0, 0, ()))
            emit("energy", spacing=layout.spacing, cp=layout.cp, bits=layout.bits,
                 expected_total=expected.total, actual_total=actual.total,
                 pilot_cp=epcp, data_cp=realized_data, cross_cp=cross, n0=variance,
                 max_error=max(errors))

    def test_cp_boundary_with_predecessor(self):
        layout = Layout(8)
        bits = payload(layout)
        wave, data, _ = transmit(layout, bits)
        transmitted = tuple(tuple(a + b for a, b in zip(data_grid, pilot_grid(layout)))
                            for data_grid in data)
        preamble_grid = [0j] * N
        preamble_grid[7] = 1j
        preamble = direct_ft(preamble_grid, True)
        prefix = preamble[-16:] + preamble
        gain = -0.5 + 0.25j
        for delay in (16, 17):
            obs, _, _ = simulate(layout, bits, ((delay, gain),), 0, prefix=prefix)
            errors, actual_impulses = [], []
            for i, grid in enumerate(transmitted):
                diagonal = tuple(gain * cmath.rect(1, -math.tau * k * delay / N) * v
                                 for k, v in enumerate(grid))
                predecessor = prefix[-1] if i == 0 else wave[i * (N + 16) - 1]
                circulated = direct_ft(grid, True)[N - delay]
                discrepancy = gain * (predecessor - circulated) if delay == 17 else 0
                actual_impulses.append(abs(discrepancy))
                errors.append(self.vector(obs.grids[i],
                                          tuple(v + discrepancy / math.sqrt(N) for v in diagonal)))
            self.assertEqual(any(value > 1e-3 for value in actual_impulses), delay == 17)
            emit("cp-boundary", delay=delay, time_impulses=actual_impulses, max_error=max(errors))
        with self.assertRaisesRegex(ValueError, "insufficient-prefix"):
            simulate(layout, bits, ((17, gain),), 0)

    def test_noise_moments_and_seed_replay(self):
        length, n0 = 4, 0.4
        ensemble = []
        time = []
        for i in range(length):
            for phase in (1, -1, 1j, -1j):
                standard = tuple(phase * math.sqrt(length) if i == j else 0j for j in range(length))
                samples = add_noise((0j,) * length, n0, standard)
                time.append(samples)
                ensemble.append(transform(samples))
        max_error = 0
        for samples in (time, ensemble):
            for i in range(length):
                self.close(sum(row[i] for row in samples) / len(samples), 0)
                self.close(sum(row[i].real ** 2 for row in samples) / len(samples), n0 / 2)
                self.close(sum(row[i].imag ** 2 for row in samples) / len(samples), n0 / 2)
                for j in range(length):
                    cov = sum(row[i] * row[j].conjugate() for row in samples) / len(samples)
                    max_error = max(max_error, self.close(cov, n0 if i == j else 0))
                    self.close(sum(row[i] * row[j] for row in samples) / len(samples), 0)
        layout = Layout(8)
        index = layout.pilots[0] % N
        expected_pilot = pilot_grid(layout)[index]
        pooled = []
        for sample in time:
            grids = [[0j] * N for _ in range(S)]
            for grid, noise in zip(grids, sample):
                grid[index] = expected_pilot * noise
            observation = Observation(layout, n0, tuple(map(tuple, grids)))
            pooled.append(pool_pilots(observation).values[0])
        pooled_variance = sum(abs(value) ** 2 for value in pooled) / len(pooled)
        self.close(pooled_variance, n0 / S)
        draws = unit_noise(8, 61130)
        self.assertEqual(draws, unit_noise(8, 61130))
        self.assertNotEqual(draws, unit_noise(8, 61131))
        emit("awgn-moments", fixed_vectors=len(ensemble), complex_variance=n0,
             max_covariance_error=max_error, pooled_variance=pooled_variance,
             gaussian_first_sample=[draws[0].real, draws[0].imag])

    def test_dft_ls_rank_condition_and_fixed_channel(self):
        for spacing in (4, 8):
            layout = Layout(spacing)
            bits = payload(layout)
            obs, truth, _ = simulate(layout, bits, FIXED_TAPS, 0)
            self.assertEqual(csi_digest(truth.csi), HOLDOUT[1][1])
            p = pool_pilots(obs)
            fit = dft_factor(p.positions)
            self.assertEqual(len(fit.columns), 8)
            self.assertLessEqual(fit.condition_upper_bound, 1e4)
            orthogonality = max(
                self.close(sum(a.conjugate() * b for a, b in zip(left, right)), int(i == j))
                for i, left in enumerate(fit.columns) for j, right in enumerate(fit.columns)
            )
            reconstruction = max(
                self.close(sum(fit.columns[row][i] * fit.upper[row][j] for row in range(8)),
                           cmath.rect(1, -math.tau * k * j / N))
                for i, k in enumerate(p.positions) for j in range(8)
            )
            error = self.vector(dft_ls(p), truth.csi)
            self.assertEqual(dft_ls(p), dft_ls(PilotObservation(p.positions, p.values, 0.01)))
            prior = fit_lmmse(SAMPLES, TRAIN, HOLDOUT)
            result = assess(layout, obs, truth, prior)
            for method in ("perfect-csi", "dft-ls"):
                self.assertEqual(result[method].decisions, bits)
            emit("fixed-channel", spacing=spacing, rank=len(fit.columns),
                 condition_bound=fit.condition_upper_bound, max_csi_error=error,
                 orthogonality_error=orthogonality, factorization_error=reconstruction,
                 scores={method: [r.errors, r.unknown, r.denominator] for method, r in result.items()})
        with self.assertRaisesRegex(NumericalFailure, "^dft-rank-deficient$"):
            factor_qr(((1 + 1j, 0j), (1 + 1j, 0j)))
        with self.assertRaisesRegex(NumericalFailure, "^dft-condition-bound-exceeds-limit$"):
            factor_qr(((1j, 0j), (0j, 1e-6j)))
        emit("dft-negative", reasons=["dft-rank-deficient", "dft-condition-bound-exceeds-limit"])

    def test_lmmse_closed_form_and_noisy_shared_frame(self):
        layout = Layout(8)
        bits = payload(layout)
        n0 = total_eb_noise(layout, 10)
        prior = fit_lmmse(SAMPLES, TRAIN, HOLDOUT)
        self.assertEqual(prior.mean, (1 + 0j,) * len(ACTIVE))
        flat_cov = max(self.close(value, 1.9 * MODE[i] * MODE[j].conjugate() + (0.1 if i == j else 0))
                       for i, row in enumerate(prior.covariance) for j, value in enumerate(row))
        grid = pilot_grid(layout)
        # Inject independently constructed known perturbations into the time-domain waveform.
        perturbation = tuple(0.04j if k in layout.pilots else 0j for k in ACTIVE)
        noise_bins = [0j] * N
        for k in layout.pilots:
            noise_bins[k % N] = grid[k % N] * 0.04j / math.sqrt(n0)
        noise_bins[layout.data[0] % N] = 0.01 / math.sqrt(n0)
        time_noise = direct_ft(noise_bins, inverse=True)
        noise = (tuple(time_noise[-layout.cp:]) + time_noise) * S
        obs, truth, _ = simulate(layout, bits, ((0, 1 + 0j),), n0, noise)
        self.assertEqual(csi_digest(truth.csi), HOLDOUT[0][1])
        pilot = pool_pilots(obs)
        indices = tuple(ACTIVE.index(k) for k in layout.pilots)
        self.vector(pilot.values, tuple(1 + perturbation[i] for i in indices))
        self.close(pilot.noise_variance, n0 / S)
        # Independent rank-one inverse formula, with isotropic shrinkage and pooled noise.
        q = 0.1 + n0 / S
        projection = sum(MODE[i].conjugate() * perturbation[i] for i in indices)
        denom = q + 1.9 * len(indices)
        weights = {i: (perturbation[i] - 1.9 * MODE[i] * projection / denom) / q for i in indices}
        expected = tuple(1 + 1.9 * value * projection / denom + 0.1 * weights.get(i, 0)
                         for i, value in enumerate(MODE))
        err = self.vector(lmmse(pilot, prior), expected)
        original = assess(layout, obs, truth, prior)
        for method in METHODS:
            self.assertEqual(original[method].decisions, bits)
        mutated = Truth(tuple(1 - bit for bit in bits), (1j,) * len(ACTIVE))
        altered = assess(layout, obs, mutated, prior)
        for method in METHODS[1:]:
            self.assertEqual(original[method].estimate, altered[method].estimate)
            self.assertEqual(original[method].decisions, altered[method].decisions)
            self.assertEqual(altered[method].errors, layout.bits)
        self.assertNotEqual(altered["perfect-csi"].decisions, original["perfect-csi"].decisions)
        emit("noisy-shared-frame", n0=n0, pooled_n0=pilot.noise_variance,
             lmmse_max_error=err, covariance_max_error=flat_cov,
             original={method: [r.errors, r.unknown, r.denominator] for method, r in original.items()},
             mutated={method: [r.errors, r.unknown, r.denominator] for method, r in altered.items()})

    def test_training_provenance_rejects_forbidden_groups(self):
        wrong = (
            ((TrainingSample("test-ID", SAMPLES[0].parent, SAMPLES[0].csi), SAMPLES[1]), TRAIN, HOLDOUT,
             "unauthorized-training-fixture"),
            ((TrainingSample("train", SAMPLES[0].parent, (1 + 0j,) * len(ACTIVE)), SAMPLES[1]),
             TRAIN, HOLDOUT, "unauthorized-training-fixture"),
            ((SAMPLES[0], SAMPLES[0]), TRAIN, HOLDOUT, "unauthorized-training-fixture"),
            ((SAMPLES[0],), TRAIN, HOLDOUT, "incomplete-training-manifest"),
            (SAMPLES, TRAIN, ((SAMPLES[0].parent, HOLDOUT[0][1]),), "overlapping-fixture-manifests"),
            (SAMPLES, TRAIN, (("renamed-evaluation", TRAIN[0][1]),), "overlapping-fixture-manifests"),
            (SAMPLES, TRAIN, (), "overlapping-fixture-manifests"),
        )
        for samples, allowed, held_out, error in wrong:
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, "^" + error + "$"):
                fit_lmmse(samples, allowed, held_out)
        self.assertEqual(csi_digest((complex(-0.0, -0.0),)), csi_digest((0j,)))
        emit("provenance-negative", rejected=len(wrong), reasons=[case[-1] for case in wrong])

    def test_replay_one_static_rayleigh_fixture(self):
        layout = Layout(8)
        taps = rayleigh_taps(61132)
        self.assertEqual(taps, rayleigh_taps(61132))
        self.assertEqual(tuple(delay for delay, _ in taps), (0, 1, 3, 7))
        weights = tuple(10 ** (-j * 0.3) for j in range(4))
        for (_, gain), draw, weight in zip(taps, unit_noise(4, 61132), weights):
            self.close(gain, draw * math.sqrt(weight / sum(weights)))
        obs, truth, _ = simulate(layout, payload(layout), taps, 0)
        _, data, _ = transmit(layout, payload(layout))
        errors = []
        for received, grid in zip(obs.grids, data):
            pilots = pilot_grid(layout)
            errors.append(self.vector(
                tuple(received[k % N] for k in ACTIVE),
                tuple((grid[k % N] + pilots[k % N]) * h for k, h in zip(ACTIVE, truth.csi))))
        emit("static-rayleigh-replay", frame_symbols=len(obs.grids), max_error=max(errors))

    def test_failures_keep_denominator(self):
        layout = Layout(4)
        bits = payload(layout)
        obs, truth, _ = simulate(layout, bits, ((0, 1 + 0j),), 0)
        zero = Prior((1 + 0j,) * len(ACTIVE), ((0j,) * len(ACTIVE),) * len(ACTIVE))
        self.assertEqual(lmmse(PilotObservation(layout.pilots, (2j,) * len(layout.pilots), 0.1), zero),
                         zero.mean)
        csi = list(truth.csi)
        csi[ACTIVE.index(layout.data[0])] = 0j
        csi[ACTIVE.index(layout.data[1])] = complex(math.nan, 0)
        result = assess(layout, obs, Truth(bits, tuple(csi)), zero)
        self.assertEqual(result["lmmse"].reasons, ("lmmse-degenerate-covariance",))
        self.assertEqual(result["lmmse"].ber_bounds, (0, 1))
        self.assertEqual(result["perfect-csi"].reasons.count("zero-csi"), S)
        self.assertEqual(result["perfect-csi"].reasons.count("nonfinite-csi"), S)
        self.assertEqual(result["perfect-csi"].unknown, 4 * S)
        self.assertEqual(result["perfect-csi"].ber_bounds, (0, 4 * S / layout.bits))
        for r in result.values():
            self.assertEqual(r.denominator, layout.bits)
            self.assertLessEqual(r.errors + r.unknown, r.denominator)
        signed_zero_observation = Observation(layout, 0, ((complex(-0.0, 0.0),) * N,) * S)
        self.assertEqual(detect(signed_zero_observation, truth.csi), ((0,) * layout.bits, ()))
        failure = assess(layout, None, truth, zero, "invalid-observation")
        for r in failure.values():
            self.assertEqual((r.errors, r.unknown, r.denominator), (0, layout.bits, layout.bits))
        with self.assertRaisesRegex(ValueError, "invalid-observation"):
            Observation(layout, 0, ((complex(math.inf, 0),) * N,) * S)
        with self.assertRaisesRegex(ValueError, "invalid-noise-input"):
            add_noise((1j,), -1, (0j,))
        with self.assertRaisesRegex(ValueError, "invalid-payload"):
            transmit(layout, bits[:-1])
        large = [0j] * N
        k = layout.pilots[0] % N
        p = pilot_grid(layout)[k]
        large[k] = complex(math.copysign(1.79e308, p.real), math.copysign(1.79e308, p.imag))
        extreme = Observation(layout, 0, (tuple(large),) * S)
        overflow = assess(layout, extreme, truth, zero)
        for r in overflow.values():
            self.assertEqual((r.unknown, r.denominator, r.reasons),
                             (layout.bits, layout.bits, ("nonfinite-pooled-pilots",)))
        with self.assertRaisesRegex(NumericalFailure, "nonfinite-transform-output"):
            transform((1.79e308, 1.79e308))
        emit("scoring-negative", overflow_reason=overflow["dft-ls"].reasons[0], scores={m: [r.errors, r.unknown, r.denominator, r.reasons]
                                        for m, r in result.items()},
             common_failure_unknown=[r.unknown for r in failure.values()])


if __name__ == "__main__":
    unittest.main(verbosity=2)
