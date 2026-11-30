"""Pilot-only estimators and common Phase 1A scoring."""

import cmath
import hashlib
import struct
from dataclasses import dataclass
from math import isfinite, pi, sqrt

from waveform import ACTIVE, N, NumericalFailure, finite, pool_pilots

ACTIVE_INDEX = {k: i for i, k in enumerate(ACTIVE)}
METHODS = ("perfect-csi", "ls-linear", "dft-ls", "lmmse")


def interpolate(pilot, targets=ACTIVE):
    positions, values = pilot.positions, pilot.values
    if (len(positions) < 2 or len(positions) != len(values)
            or tuple(sorted(set(positions))) != positions
            or not targets or tuple(sorted(set(targets))) != targets
            or targets[0] < positions[0] or targets[-1] > positions[-1]
            or not all(map(finite, values))):
        raise ValueError("invalid-interpolation-input")
    interval = 0
    result = []
    for k in targets:
        while k > positions[interval + 1]:
            interval += 1
        fraction = (k - positions[interval]) / (positions[interval + 1] - positions[interval])
        result.append(values[interval] * (1 - fraction) + values[interval + 1] * fraction)
    return tuple(result)


def inner(left, right):
    return sum(a.conjugate() * b for a, b in zip(left, right))


def solve_upper(matrix, right):
    result = [0j] * len(right)
    for i in reversed(range(len(right))):
        residual = right[i] - sum(matrix[i][j] * result[j]
                                  for j in range(i + 1, len(right)))
        result[i] = residual / matrix[i][i]
    return tuple(result)


def frobenius(vectors):
    return sqrt(sum(abs(value) ** 2 for vector in vectors for value in vector))


@dataclass(frozen=True)
class QR:
    columns: tuple
    upper: tuple
    condition_upper_bound: float

    def solve(self, observations):
        if len(observations) != len(self.columns[0]) or not all(map(finite, observations)):
            raise ValueError("invalid-qr-observations")
        return solve_upper(self.upper, tuple(inner(q, observations) for q in self.columns))


def factor_qr(columns):
    width = len(columns)
    if (not width or len(columns[0]) < width
            or any(len(col) != len(columns[0]) or not all(map(finite, col)) for col in columns)):
        raise ValueError("invalid-qr-columns")
    scale = frobenius(columns)
    q = []
    upper = [[0j] * width for _ in columns]
    for j, column in enumerate(columns):
        residual = tuple(column)
        # A second modified Gram-Schmidt pass limits loss of orthogonality.
        for _ in range(2):
            for i, previous in enumerate(q):
                coeff = inner(previous, residual)
                upper[i][j] += coeff
                residual = tuple(v - coeff * u for v, u in zip(residual, previous))
        norm = sqrt(inner(residual, residual).real)
        if norm <= 1e-14 * scale:
            raise NumericalFailure("dft-rank-deficient")
        upper[j][j] = norm
        q.append(tuple(value / norm for value in residual))
    inverse_columns = [solve_upper(upper, tuple(i == j for i in range(width)))
                       for j in range(width)]
    bound = frobenius(upper) * frobenius(inverse_columns)
    if not isfinite(bound) or bound > 1e4:
        raise NumericalFailure("dft-condition-bound-exceeds-limit")
    return QR(tuple(q), tuple(map(tuple, upper)), bound)


def basis(k, delay):
    return cmath.exp(-2j * pi * k * delay / N)


def dft_factor(positions):
    return factor_qr(tuple(tuple(basis(k, delay) for k in positions) for delay in range(8)))


def dft_ls(pilot):
    taps = dft_factor(pilot.positions).solve(pilot.values)
    return tuple(sum(gain * basis(k, delay) for delay, gain in enumerate(taps)) for k in ACTIVE)


def csi_digest(csi):
    return hashlib.sha256(b"".join(struct.pack(">dd", h.real or 0.0, h.imag or 0.0) for h in csi)).hexdigest()


@dataclass(frozen=True)
class TrainingSample:
    split: str
    parent: str
    csi: tuple


@dataclass(frozen=True)
class Prior:
    mean: tuple
    covariance: tuple


def fit_lmmse(training_samples, training_manifest, evaluation_manifest):
    """Accept only complete, disjoint fixture manifests supplied by the caller."""
    allowed = dict(training_manifest)
    held_out = dict(evaluation_manifest)
    if (not held_out or len(allowed) != len(training_manifest) or len(held_out) != len(evaluation_manifest)
            or set(allowed) & set(held_out)
            or len(set(allowed.values())) != len(allowed)
            or set(allowed.values()) & set(held_out.values())):
        raise ValueError("overlapping-fixture-manifests")
    seen = set()
    columns = []
    for sample in training_samples:
        if (sample.split != "train" or sample.parent in seen
                or len(sample.csi) != len(ACTIVE) or not all(map(finite, sample.csi))
                or allowed.get(sample.parent) != csi_digest(sample.csi)):
            raise ValueError("unauthorized-training-fixture")
        seen.add(sample.parent)
        columns.append(sample.csi)
    if len(columns) < 2 or seen != set(allowed):
        raise ValueError("incomplete-training-manifest")
    mean = tuple(sum(samples) / len(columns) for samples in zip(*columns))
    centered = [tuple(h - mu for h, mu in zip(row, mean)) for row in columns]
    by_bin = tuple(zip(*centered))
    covariance = tuple(tuple(inner(other, values) / (len(columns) - 1)
                             for other in by_bin) for values in by_bin)
    ridge = 0.05 * sum(row[i].real for i, row in enumerate(covariance)) / len(ACTIVE)
    covariance = tuple(tuple(0.95 * value + (ridge if i == j else 0)
                             for j, value in enumerate(row))
                       for i, row in enumerate(covariance))
    return Prior(mean, covariance)


def solve_hpd(matrix, rhs):
    size = len(rhs)
    lower = [[0j] * size for _ in rhs]
    scale = max((abs(matrix[i][i]) for i in range(size)), default=0)
    for i in range(size):
        for j in range(i + 1):
            residual = matrix[i][j] - inner(lower[j][:j], lower[i][:j])
            if not finite(residual):
                raise NumericalFailure("lmmse-nonfinite-pivot")
            if i == j:
                if residual.real <= 1e-14 * scale or abs(residual.imag) > 1e-14 * scale:
                    raise NumericalFailure("lmmse-degenerate-covariance")
                lower[i][i] = sqrt(residual.real)
            else:
                lower[i][j] = residual / lower[j][j]
    interim = []
    for i, value in enumerate(rhs):
        interim.append((value - sum(lower[i][j] * interim[j] for j in range(i)))
                       / lower[i][i])
    upper = tuple(tuple(value.conjugate() for value in row) for row in zip(*lower))
    return solve_upper(upper, interim)


def lmmse(pilot, prior):
    indices = tuple(ACTIVE_INDEX[k] for k in pilot.positions)
    matrix = tuple(tuple(prior.covariance[i][j] + (pilot.noise_variance if i == j else 0)
                         for j in indices) for i in indices)
    rhs = tuple(z - prior.mean[i] for z, i in zip(pilot.values, indices))
    weights = solve_hpd(matrix, rhs)
    estimate = tuple(mu + sum(row[j] * value for j, value in zip(indices, weights))
                     for mu, row in zip(prior.mean, prior.covariance))
    if not all(map(finite, estimate)):
        raise NumericalFailure("lmmse-nonfinite-estimate")
    return estimate


def detect(observation, csi):
    if len(csi) != len(ACTIVE):
        raise ValueError("invalid-csi-shape")
    bits = []
    causes = []
    data = observation.layout.data
    for grid in observation.grids:
        for k in data:
            h = csi[ACTIVE_INDEX[k]]
            reason = None
            if not finite(h):
                reason = "nonfinite-csi"
            elif h == 0:
                reason = "zero-csi"
            else:
                scale = max(abs(h.real), abs(h.imag))
                equalized = (grid[k % N] / scale) / (h / scale)
                if not finite(equalized):
                    reason = "nonfinite-equalization"
            if reason:
                bits.extend((None, None))
                causes.append(reason)
            else:
                bits.extend((int(equalized.real < 0), int(equalized.imag < 0)))
    return tuple(bits), tuple(causes)


@dataclass(frozen=True)
class Result:
    estimate: tuple
    decisions: tuple
    reasons: tuple
    errors: int
    unknown: int
    denominator: int

    @property
    def ber_bounds(self):
        return (self.errors / self.denominator,
                (self.errors + self.unknown) / self.denominator)


def assess(layout, observation, truth, prior, observation_failure=None):
    """One observation and one post-estimation detector for every branch."""
    if (len(truth.bits) != layout.bits
            or any(type(bit) is not int or bit not in (0, 1) for bit in truth.bits)
            or (observation is not None and (observation.layout != layout or observation_failure))):
        raise ValueError("invalid-scoring-input")
    if observation is None and not observation_failure:
        raise ValueError("missing-observation-failure-reason")
    if observation is not None:
        try:
            pilot = pool_pilots(observation)
        except NumericalFailure as failure:
            observation_failure = str(failure)
            observation = None
    if observation is not None:
        estimators = {
            "perfect-csi": lambda: truth.csi,
            "ls-linear": lambda: interpolate(pilot),
            "dft-ls": lambda: dft_ls(pilot),
            "lmmse": lambda: lmmse(pilot, prior),
        }
    results = {}
    for method in METHODS:
        estimate = ()
        if observation is None:
            decisions = (None,) * layout.bits
            reasons = (observation_failure,)
        else:
            try:
                estimate = estimators[method]()
                decisions, reasons = detect(observation, estimate)
            except NumericalFailure as failure:
                decisions = (None,) * layout.bits
                reasons = (str(failure),)
        errors = sum(a is not None and a != b for a, b in zip(decisions, truth.bits))
        results[method] = Result(estimate, decisions, reasons, errors,
                                 decisions.count(None), layout.bits)
    return results
