import { expect, test } from "@playwright/test";
import { readFile } from "node:fs/promises";
import type { OfdmCombRecord } from "../src/lib/ofdmCombResearchRecord.js";

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() =>
    localStorage.setItem("signallab-ofdm-mode", "comb"),
  );
  await page.goto("/#/signallab");
});

test("the lesson opens by keyboard and presets leave execution to the learner", async ({
  page,
}) => {
  const panel = page.getByRole("region", {
    name: "OFDM 梳状导频与插值",
    exact: true,
  });
  const lesson = panel.locator("details").filter({
    has: page.locator("summary").getByText("实验引导", { exact: true }),
  });
  const title = lesson.locator("summary").first();
  await expect(lesson).not.toHaveAttribute("open", "");
  await title.focus();
  await title.press("Enter");
  await expect(lesson).toHaveAttribute("open", "");
  await expect(lesson).toContainText("data Eb/N₀");
  await lesson.getByText("参数怎么影响结果", { exact: true }).click();
  await expect(lesson).toContainText("共同数据位置");
  await expect(lesson).toContainText("同 CSI 的增益感知未编码硬判决应一致");
  await panel.getByLabel("OFDM CP 长度").fill("-1");
  await expect(lesson).toContainText("请先修正表单");
  await expect(
    panel.getByRole("button", { name: "冻结 OFDM 协议并运行", exact: true }),
  ).toBeDisabled();
  await lesson.getByRole("button", { name: "填入导频密度对照" }).click();
  await expect(panel.getByLabel("OFDM CP 长度")).toHaveValue("16");
  await expect(panel.getByLabel("导频数量列表")).toHaveValue("4,8");
  await expect(panel.getByText("解读所选结果", { exact: true })).toHaveCount(0);
  await page.setViewportSize({ width: 820, height: 1180 });
  const fits = await lesson.evaluate((e) => e.scrollWidth <= e.clientWidth + 1);
  expect(fits).toBe(true);
});

test("results read the saved cell, retain CP limits, and survive a reload", async ({
  page,
}) => {
  const panel = page.getByRole("region", {
    name: "OFDM 梳状导频与插值",
    exact: true,
  });
  await panel.getByText("实验引导", { exact: true }).click();
  await panel.getByRole("button", { name: "填入 CP0 对照" }).click();
  await expect(panel.getByLabel("OFDM CP 长度")).toHaveValue("0");
  await panel.getByLabel("OFDM 试验帧数").fill("4");
  await panel
    .getByRole("button", { name: "冻结 OFDM 协议并运行", exact: true })
    .click();
  await expect(panel.getByRole("status")).toContainText("已保存本地");
  const downloaded = page.waitForEvent("download");
  await panel
    .getByRole("button", { name: "导出 OFDM JSON", exact: true })
    .click();
  const file = await (await downloaded).path();
  const record = JSON.parse(await readFile(file!, "utf8")) as OfdmCombRecord;

  await panel.getByLabel("查看信道").selectOption("rayleigh");
  await panel.getByLabel("数据统计范围").selectOption("common");
  await panel.getByLabel("首帧频响 Eb/N0").selectOption("8");
  await panel.getByText("解读所选结果", { exact: true }).click();
  const interpretation = panel.locator("details").filter({
    has: page.locator("summary").getByText("解读所选结果", { exact: true }),
  });
  const row = record.summary.find(
    (entry) =>
      entry.layout === 0 &&
      entry.scope === "common" &&
      entry.channel === "rayleigh" &&
      entry.ebN0Db === 8 &&
      entry.method === "comb-zf",
  );
  expect(row).toBeDefined();
  await expect(interpretation).toContainText(
    "rayleigh / 8 dB / 共同数据位置 / 4",
  );
  await expect(interpretation).toContainText(
    `梳状 BER 为 ${row!.ber!.toExponential(3)}`,
  );
  await expect(interpretation).toContainText("CP 不足，标量 BER 理论");
  await expect(interpretation).toContainText("逐格 95% 区间");
  await expect(interpretation).toContainText("区间包含零");
  await panel.getByLabel("查看信道").selectOption("awgn");
  await expect(interpretation).toContainText("理想 CSI 的实测 ZF BER");
  await page.reload();
  await expect(panel.getByRole("status")).toContainText("已恢复本地完整");
  await panel.getByText("解读所选结果", { exact: true }).click();
  await expect(panel.getByText("统计单位为帧", { exact: false })).toBeVisible();
});

test("erased comparisons retain their logical bounds and separate denominators", async ({
  page,
}) => {
  const panel = page.getByRole("region", {
    name: "OFDM 梳状导频与插值",
    exact: true,
  });
  const run = panel.getByRole("button", {
    name: "冻结 OFDM 协议并运行",
    exact: true,
  });
  const status = panel.getByRole("status");
  const title = panel.getByText("解读所选结果", { exact: true });
  const interpretation = panel.locator("details").filter({
    has: page.locator("summary").getByText("解读所选结果", { exact: true }),
  });
  const table = panel.getByRole("table", { name: "梳状导频 BER 与完整帧区间" });
  const exportText = async () => {
    const download = page.waitForEvent("download");
    await panel
      .getByRole("button", { name: "导出 OFDM JSON", exact: true })
      .click();
    return readFile(await (await download).path(), "utf8");
  };
  await panel.getByText("实验引导", { exact: true }).click();
  await panel.getByRole("button", { name: "填入 CP0 对照" }).click();
  await panel.getByLabel("OFDM 试验帧数").fill("4");
  await panel.getByLabel("OFDM 种子").fill("20261212");
  await panel.getByLabel("导频数量列表").fill("4");
  await panel.getByLabel("OFDM Eb/N0 列表").fill("13");
  await panel.getByRole("checkbox", { name: "fixed", exact: true }).check();
  await panel.getByRole("checkbox", { name: "awgn", exact: true }).uncheck();
  await panel
    .getByRole("checkbox", { name: "rayleigh", exact: true })
    .uncheck();
  await panel.getByLabel("OFDM 固定抽头 I:Q").fill("0:0,0:0,0:0,0:0");
  await panel.getByLabel("OFDM 启用噪声").uncheck();
  await run.click();
  await expect(status).toContainText("已保存本地");
  const original = await exportText();
  const record = JSON.parse(original) as OfdmCombRecord;
  const erased = record.summary.find(
    (row) => row.method === "comb-zf" && row.scope === "all",
  )!;
  expect(erased).toMatchObject({
    frames: 4,
    bits: 2944,
    erasedBits: 2944,
    failedFrames: 4,
    pairedDifference: { mean: null, interval: [-1, 1] },
  });
  await title.click();
  await expect(interpretation).toContainText("4 个计划帧的汇总");
  await expect(interpretation).toContainText(
    "配对 BER 差不可估计，逻辑界限为 [-1, 1]",
  );
  await expect(interpretation).toContainText(
    "梳状 ZF：计划 2944 位，擦除 2944 位，失败 4 帧",
  );
  await expect(interpretation).toContainText(
    "全训练 ZF：计划 2944 位，擦除 2944 位，失败 4 帧",
  );
  await expect(interpretation).not.toContainText(/95%|差异方向|性能排名/);
  await panel.getByLabel("数据统计范围").selectOption("common");
  const row = table.getByRole("row").filter({ hasText: "13 / comb-zf" });
  for (const index of [5, 6]) {
    await expect(row.getByRole("cell").nth(index)).toContainText(
      "配对 BER 差不可估计，逻辑界限为 [-1, 1]",
    );
  }

  await panel.getByRole("button", { name: "填入导频密度对照" }).click();
  await panel.getByLabel("OFDM 试验帧数").fill("4");
  await panel.getByLabel("OFDM 种子").fill("20261211");
  await run.click();
  await expect(status).toContainText("已保存本地");
  await panel.getByLabel("查看导频布局").selectOption("1");
  await panel.getByLabel("查看信道").selectOption("rayleigh");
  await panel.getByLabel("首帧频响 Eb/N0").selectOption("8");
  const history = panel
    .locator("details")
    .filter({ hasText: "本地完整历史（最多两条）" });
  await history.locator("summary").click();
  await history.getByRole("button", { name: /seed 20261212/ }).click();
  await expect(panel.getByLabel("查看导频布局")).toHaveValue("0");
  await expect(panel.getByLabel("查看信道")).toHaveValue("fixed");
  await expect(panel.getByLabel("首帧频响 Eb/N0")).toHaveValue("13");
  await title.click();
  await expect(interpretation).toContainText("配对 BER 差不可估计");
  expect(await exportText()).toBe(original);
  await page.reload();
  await expect(status).toContainText("已恢复本地完整");
  await history.locator("summary").click();
  await history.getByRole("button", { name: /seed 20261212/ }).click();
  expect(await exportText()).toBe(original);
});
