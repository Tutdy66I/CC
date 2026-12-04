import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { copyFileSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { gunzipSync } from "node:zlib";
import { app, budget, sha, toolFiles } from "../scripts/ofdm-study-common.mjs";

const fixtureUrl = new URL(
  "./fixtures/ofdm-historical-source/v13-kernel.json.gz",
  import.meta.url,
);
const fixtureDigest =
  "ea3eab2b85793e0e2f2c3038205d804610c8fdfc5f9d42bc588e773e48cf7e3e";
const manifestDigest =
  "c103f9ec646460c0101dc29aca1e0b4a41f5966a2eed0bafca9df0bba8dc64fc";
const sourcePath =
  /^src\/(?:lib\/[A-Za-z0-9_-]+\.ts|workers\/ofdm(?:Comb)?Research\.worker\.ts)$/;

export function readHistoricalFixture(bytes = readFileSync(fixtureUrl)) {
  assert.equal(sha(bytes), fixtureDigest, "Historical fixture archive digest");
  return JSON.parse(gunzipSync(bytes, { maxOutputLength: 2 * 1024 * 1024 }));
}

export function verifyHistoricalSources(fixture) {
  assert.equal(
    fixture.manifestSha256,
    manifestDigest,
    "Historical manifest anchor",
  );
  assert.equal(fixture.files.length, 61, "Historical source count");
  const combined = createHash("sha256");
  let previous = "";
  const sources = [];
  for (const entry of fixture.files) {
    assert.match(entry.path, sourcePath, "Historical source path");
    assert.ok(entry.path > previous, "Historical source order or duplicate");
    previous = entry.path;
    const bytes = Buffer.from(entry.data, "base64");
    assert.equal(
      bytes.toString("base64"),
      entry.data,
      "Historical source encoding",
    );
    assert.equal(sha(bytes), entry.sha256, "Historical source digest");
    combined
      .update(entry.path + "\0")
      .update(bytes)
      .update("\0");
    sources.push({ path: entry.path, bytes });
  }
  assert.equal(
    combined.digest("hex"),
    budget.sourceFingerprint,
    "Historical kernel anchor",
  );
  return sources;
}

export function stageHistoricalApp(root) {
  const sources = verifyHistoricalSources(readHistoricalFixture());
  const historicalApp = join(root, "react-app");
  for (const { path, bytes } of sources) {
    const dest = join(historicalApp, path);
    mkdirSync(dirname(dest), { recursive: true });
    writeFileSync(dest, bytes, { flag: "wx" });
  }
  const docs = join(root, "docs");
  const scripts = join(historicalApp, "scripts");
  mkdirSync(docs);
  mkdirSync(scripts);
  copyFileSync(
    resolve(app, "../docs/signallab-v13-study-budget.json"),
    join(docs, "signallab-v13-study-budget.json"),
  );
  // Test the current host and runner with the historical numerical input.
  for (const name of toolFiles) {
    copyFileSync(join(app, "scripts", name), join(scripts, name));
  }
  writeFileSync(join(historicalApp, "package.json"), '{"type":"module"}\n', {
    flag: "wx",
  });
  return join(scripts, "ofdm-study-host.ps1");
}
