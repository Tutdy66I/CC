import assert from "node:assert/strict";
import test from "node:test";
import {
  teachingBins,
  teachingEqualizers,
  teachingPilots,
  teachingPrefix,
} from "../src/components/ofdmTeachingModels.js";

const close = (value: number, expected: number) =>
  assert.ok(
    Math.abs(value - expected) < 1e-12,
    value + " differs from " + expected,
  );

test("pilot teaching fixture keeps the physical gap across DC and interpolates I and Q", () => {
  const model = teachingPilots(4, -1);
  assert.deepEqual(model.positions, [-8, -3, 3, 8]);
  assert.deepEqual([model.left, model.right], [-3, 3]);
  close(model.a, 2 / 3);
  close(model.b, 1 / 3);
  const theta = (9 * Math.PI) / 16;
  close(model.estimate[0], 1 + 0.66 * Math.cos(theta));
  close(model.estimate[1], (0.66 * Math.sin(theta)) / 3);
  assert.ok(model.error > 0);
  assert.ok(!teachingBins.includes(0));
  const atPilot = teachingPilots(8, 8);
  assert.equal(atPilot.positions.length, 8);
  assert.deepEqual(atPilot.estimate, atPilot.truth);
});

test("CP is sufficient at the effective delay boundary and ignores the zero path", () => {
  assert.equal(teachingPrefix(6, 7, true).sufficient, false);
  assert.equal(teachingPrefix(7, 7, true).sufficient, true);
  const inactive = teachingPrefix(2, 7, false);
  assert.equal(inactive.maxDelay, 2);
  assert.equal(inactive.sufficient, true);
  assert.equal(teachingPrefix(1, 7, false).sufficient, false);
});

test("MMSE shrinks raw output and noise while sharing the decision coordinates", () => {
  const {
    observed,
    branches: [zf, mmse],
  } = teachingEqualizers(0.25, 0.1);
  close(zf.coefficient!, 4);
  close(zf.outputNoise!, 1.6);
  const w = 0.25 / (0.0625 + 0.05);
  close(mmse.gain!, 0.25 * w);
  close(mmse.outputNoise!, w ** 2 * 0.1);
  close(mmse.raw![0], w * observed[0]);
  close(
    mmse.rawErrorSquared!,
    (w * observed[0] - 1) ** 2 + (w * observed[1] - 1) ** 2,
  );
  assert.deepEqual(zf.decision, mmse.decision);
  assert.equal(zf.decisionEvm, mmse.decisionEvm);
});

test("zero noise gives identical outputs and zero CSI is an erasure for both branches", () => {
  const [zf, mmse] = teachingEqualizers(0.1, 0).branches;
  assert.deepEqual(zf.raw, [1, 1]);
  assert.deepEqual(mmse.raw, zf.raw);
  assert.equal(mmse.outputNoise, 0);
  for (const branch of teachingEqualizers(0, 0.1).branches) {
    assert.equal(branch.raw, null);
    assert.equal(branch.decision, null);
    assert.equal(branch.decisionEvm, null);
    assert.equal(branch.outputNoise, null);
  }
});
