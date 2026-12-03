"""Deterministic, standard-library CPU reference for the Phase 1A waveform."""

import cmath
from dataclasses import dataclass
from math import isfinite, pi, sqrt
from random import Random

N, S = 128, 4
ACTIVE = tuple(range(-48, 0)) + tuple(range(1, 49))
QPSK = tuple(complex(1 - 2 * i, 1 - 2 * q) / sqrt(2)
              for i in (0, 1) for q in (0, 1))


class NumericalFailure(ValueError):
    pass


def finite(value):
    return isfinite(value.real) and isfinite(value.imag)


def energy(vector):
    return sum(abs(value) ** 2 for value in vector)


def transform(vector, inverse=False):
    size = len(vector)
    if not size or size & (size - 1) or not all(map(finite, vector)):
        raise ValueError("invalid-transform-input")
    sign = 1 if inverse else -1

    def radix2(values):
        if len(values) == 1:
            return list(values)
        even = radix2(values[::2])
        odd = radix2(values[1::2])
        weighted = [value * cmath.exp(sign * 2j * pi * k / len(values))
                    for k, value in enumerate(odd)]
        return ([a + b for a, b in zip(even, weighted)]
                + [a - b for a, b in zip(even, weighted)])

    result = tuple(value / sqrt(size) for value in radix2(vector))
    if not all(map(finite, result)):
        raise NumericalFailure("nonfinite-transform-output")
    return result


@dataclass(frozen=True)
class Layout:
    spacing: int
    cp: int = 16

    def __post_init__(self):
        if type(self.spacing) is not int or self.spacing not in (4, 8):
            raise ValueError("invalid-pilot-spacing")
        if type(self.cp) is not int or not 0 <= self.cp <= N:
            raise ValueError("invalid-cp-length")

    @property
    def pilots(self):
        return tuple(k for k in ACTIVE if (k + 48) % self.spacing == 0)

    @property
    def data(self):
        pilots = self.pilots
        return tuple(k for k in ACTIVE if k not in pilots)

    @property
    def bits(self):
        return 2 * S * len(self.data)


def tail(vector, length):
    return vector[len(vector) - length:]


def pilot_grid(layout):
    result = [0j] * N
    for k in layout.pilots:
        index = k % N
        result[index] = QPSK[((13 * index + 7) ^ (index >> 2)) & 3]
    return tuple(result)


@dataclass(frozen=True)
class Energy:
    useful: float
    data_cp: float
    pilot_cp: float
    cross_cp: float

    @property
    def total(self):
        return self.useful + self.data_cp + self.pilot_cp + self.cross_cp


def expected_energy(layout):
    pilot_cp = S * energy(tail(transform(pilot_grid(layout), inverse=True), layout.cp))
    return Energy(S * len(ACTIVE), S * layout.cp * len(layout.data) / N, pilot_cp, 0.0)


def total_eb_noise(layout, ebn0_db):
    if not isfinite(ebn0_db):
        raise ValueError("invalid-ebn0")
    try:
        n0 = expected_energy(layout).total / layout.bits * 10 ** (-ebn0_db / 10)
    except OverflowError as error:
        raise ValueError("invalid-noise-variance") from error
    if not isfinite(n0) or n0 <= 0:
        raise ValueError("invalid-noise-variance")
    return n0


def transmit(layout, bits):
    if len(bits) != layout.bits or any(type(bit) is not int or bit not in (0, 1) for bit in bits):
        raise ValueError("invalid-payload")
    pilots = transform(pilot_grid(layout), inverse=True)
    grids, wave = [], []
    useful = data_cp = cross_cp = 0.0
    for symbol in range(S):
        grid = [0j] * N
        for j, k in enumerate(layout.data, start=symbol * len(layout.data)):
            grid[k % N] = QPSK[2 * bits[2 * j] + bits[2 * j + 1]]
        data = transform(grid, inverse=True)
        combined = tuple(a + b for a, b in zip(data, pilots))
        data_tail = tail(data, layout.cp)
        wave.extend(tail(combined, layout.cp) + combined)
        grids.append(tuple(grid))
        useful += energy(combined)
        data_cp += energy(data_tail)
        cross_cp += 2 * sum((a * b.conjugate()).real
                            for a, b in zip(data_tail, tail(pilots, layout.cp)))
    return (tuple(wave), tuple(grids),
            Energy(useful, data_cp, S * energy(tail(pilots, layout.cp)), cross_cp))


def validate_taps(taps):
    delays = tuple(tap[0] for tap in taps)
    if (not delays or any(type(delay) is not int or not 0 <= delay < N for delay in delays)
            or tuple(sorted(set(delays))) != delays
            or any(not finite(gain) for _, gain in taps)):
        raise ValueError("invalid-taps")


def fir(vector, taps):
    validate_taps(taps)
    if not vector or not all(map(finite, vector)):
        raise ValueError("invalid-fir-input")
    result = [0j] * (len(vector) + taps[-1][0])
    for delay, gain in taps:
        for n, sample in enumerate(vector):
            result[n + delay] += gain * sample
    if not all(map(finite, result)):
        raise ValueError("nonfinite-fir-output")
    return tuple(result)


def channel_response(taps):
    validate_taps(taps)
    return tuple(sum(gain * cmath.exp(-2j * pi * k * delay / N)
                     for delay, gain in taps) for k in ACTIVE)


def unit_noise(count, seed):
    rng = Random(seed)
    return tuple(complex(rng.gauss(0, 1), rng.gauss(0, 1)) / sqrt(2)
                 for _ in range(count))


def rayleigh_taps(seed):
    """One static Phase 0 PDP realization for a fixed fixture seed."""
    delays = (0, 1, 3, 7)
    power = tuple(10 ** (-3 * j / 10) for j in range(len(delays)))
    total = sum(power)
    return tuple((delay, draw * sqrt(weight / total))
                 for delay, draw, weight in zip(delays, unit_noise(len(delays), seed), power))


def add_noise(vector, n0, standard_noise):
    if (not isfinite(n0) or n0 < 0 or len(vector) != len(standard_noise)
            or not all(map(finite, standard_noise))):
        raise ValueError("invalid-noise-input")
    samples = tuple(a + sqrt(n0) * b for a, b in zip(vector, standard_noise))
    if not all(map(finite, samples)):
        raise ValueError("nonfinite-received-samples")
    return samples


@dataclass(frozen=True)
class Observation:
    layout: Layout
    n0: float
    grids: tuple

    def __post_init__(self):
        if (not isfinite(self.n0) or self.n0 < 0 or type(self.grids) is not tuple
                or len(self.grids) != S
                or any(type(grid) is not tuple or len(grid) != N
                       or not all(map(finite, grid)) for grid in self.grids)):
            raise ValueError("invalid-observation")


@dataclass(frozen=True)
class Truth:
    bits: tuple
    csi: tuple


def simulate(layout, bits, taps, n0, standard_noise=None, prefix=()):
    waveform, _, ledger = transmit(layout, bits)
    if taps and taps[-1][0] > layout.cp and len(prefix) < taps[-1][0]:
        raise ValueError("insufficient-prefix-for-cp-diagnostic")
    propagated = fir(tuple(prefix) + waveform, taps)
    frame = propagated[len(prefix):len(prefix) + len(waveform)]
    if standard_noise is None:
        if n0 != 0:
            raise ValueError("missing-standard-noise")
        standard_noise = (0j,) * len(frame)
    samples = add_noise(frame, n0, standard_noise)
    symbol_length = N + layout.cp
    grids = tuple(transform(samples[i + layout.cp:i + symbol_length])
                  for i in range(0, len(samples), symbol_length))
    return Observation(layout, n0, grids), Truth(tuple(bits), channel_response(taps)), ledger


@dataclass(frozen=True)
class PilotObservation:
    positions: tuple
    values: tuple
    noise_variance: float


def pool_pilots(observation):
    layout = observation.layout
    pilots = pilot_grid(layout)
    values = tuple(sum((grid[k % N] / S) / pilots[k % N] for grid in observation.grids)
                   for k in layout.pilots)
    if not all(map(finite, values)):
        raise NumericalFailure("nonfinite-pooled-pilots")
    return PilotObservation(layout.pilots, values, observation.n0 / S)
