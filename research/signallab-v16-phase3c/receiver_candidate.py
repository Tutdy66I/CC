"""Frozen-estimate fusion and bounded, label-blind scalar equalization."""
import math

from waveform import NumericalFailure, finite

DFT_TAPS = 8


def dft_weight(pilot, dft_at_pilots, tau, sigma0_squared, zero_tolerance):
    """Residual degrees of freedom are M−8 for the inherited rank-8 pilot fit."""
    m = len(pilot.values)
    v = pilot.noise_variance
    if (m <= DFT_TAPS or len(dft_at_pilots) != m or not math.isfinite(v) or v < 0
            or not math.isfinite(tau) or tau <= 0
            or not math.isfinite(sigma0_squared) or sigma0_squared <= 0
            or not math.isfinite(zero_tolerance) or zero_tolerance < 0
            or not all(map(finite, (*pilot.values, *dft_at_pilots)))):
        raise ValueError("invalid-hybrid-observation")
    try:
        residual = math.fsum(abs(z - h) ** 2 for z, h in zip(pilot.values, dft_at_pilots))
        energy = math.fsum(abs(z) ** 2 for z in pilot.values)
    except OverflowError as failure:
        raise NumericalFailure("hybrid-pilot-energy-overflow") from failure
    if not math.isfinite(residual) or not math.isfinite(energy):
        raise NumericalFailure("hybrid-pilot-energy-overflow")
    if v == 0:
        return float(residual <= zero_tolerance * max(1, energy)), None
    ratio = residual / v / (m - DFT_TAPS)
    if not math.isfinite(ratio):
        return 0.0, None
    return (1 / (1 + v / sigma0_squared)) / (1 + max(0, ratio - tau)), ratio


def blend(dft, cnn, weight):
    if len(dft) != len(cnn) or not 0 <= weight <= 1:
        raise ValueError("invalid-blend")
    if weight == 0:
        return cnn
    if weight == 1:
        return dft
    result = tuple(weight * d + (1 - weight) * c for d, c in zip(dft, cnn))
    if not all(map(finite, result)):
        raise NumericalFailure("nonfinite-hybrid-estimate")
    return result


def regular_coefficient(h, n0, cap):
    if not math.isfinite(n0) or n0 < 0 or cap not in (8, 16):
        raise ValueError("invalid-public-n0-or-cap")
    if not finite(h) or h == 0:
        return None
    scale = max(abs(h.real), abs(h.imag))
    direction = complex(h.real / scale, h.imag / scale)
    magnitude2 = direction.real**2 + direction.imag**2
    root = max(math.sqrt(n0), 0.5 / cap)
    if scale >= root:
        ratio = root / scale
        return direction.conjugate() / (magnitude2 + ratio**2) / scale
    ratio = scale / root
    return direction.conjugate() * (ratio / (1 + magnitude2 * ratio**2)) / root


def regular_equalize(y, h, n0, cap):
    coefficient = regular_coefficient(h, n0, cap)
    if coefficient is None:
        return None, None, "zero-csi" if h == 0 else "nonfinite-csi"
    gain = abs(coefficient)
    if not finite(y):
        return None, gain, "nonfinite-observation"
    value = y * coefficient
    if not finite(value):
        return None, gain, "nonfinite-equalization"
    return value, gain, None
