import {
  interpolateComplex,
  interpolationWeights,
} from "../lib/ofdmCombPilots.js";
import { countPilots } from "../lib/ofdmCombProtocol.js";
import { equalizeOfdm } from "../lib/ofdmEqualizer.js";

type Complex = readonly [number, number];

export const teachingBins = Array.from({ length: 17 }, (_, i) => i - 8).filter(
  (bin) => bin !== 0,
);

function teachingResponse(k: number): Complex {
  const phase = (-2 * Math.PI * 3 * k) / 32;
  return [1 + 0.66 * Math.cos(phase), 0.66 * Math.sin(phase)];
}

export function teachingPilots(count: number, k: number) {
  const positions = countPilots(teachingBins, count);
  const observations = positions.flatMap(teachingResponse);
  const [weight] = interpolationWeights(positions, [k]);
  const estimate = interpolateComplex(positions, observations, [k]);
  const truth = teachingResponse(k);
  return {
    positions,
    left: positions[weight.left],
    right: positions[weight.right],
    a: weight.a,
    b: weight.b,
    truth,
    estimate,
    error: Math.hypot(estimate[0] - truth[0], estimate[1] - truth[1]),
    reference: teachingBins.map((bin) => ({
      bin,
      value: teachingResponse(bin),
    })),
    pilots: positions.map((bin) => ({ bin, value: teachingResponse(bin) })),
  };
}

export function teachingPrefix(
  cp: number,
  lateDelay: number,
  lateActive: boolean,
) {
  const taps = [
    { delay: 0, amplitude: 1 },
    { delay: 2, amplitude: 0.4 },
    { delay: lateDelay, amplitude: lateActive ? 0.65 : 0 },
  ];
  const maxDelay = Math.max(
    ...taps.filter((tap) => tap.amplitude !== 0).map((tap) => tap.delay),
  );
  return { taps, maxDelay, sufficient: cp >= maxDelay };
}

export function teachingEqualizers(h: number, n0: number) {
  const symbol: Complex = [1, 1];
  const es = 2;
  const noise = Math.sqrt(n0 / 2);
  const observed: Complex = [h - 1.25 * noise, h + 0.6 * noise];
  const branches = (["zf", "mmse"] as const).map((method) => {
    const result = equalizeOfdm(observed, [h, 0], n0, es, method);
    const coefficient = result.failure
      ? null
      : method === "zf" || n0 === 0
        ? 1 / h
        : h / (h * h + n0 / es);
    const distance = (value: Complex) =>
      Math.hypot(value[0] - symbol[0], value[1] - symbol[1]);
    return {
      method,
      raw: result.raw,
      decision: result.decision,
      coefficient,
      gain: result.failure ? null : result.gain,
      outputNoise: coefficient === null ? null : coefficient ** 2 * n0,
      rawErrorSquared: result.raw === null ? null : distance(result.raw) ** 2,
      decisionEvm:
        result.decision === null
          ? null
          : distance(result.decision) / Math.sqrt(es),
    };
  });
  return { symbol, observed, branches };
}
