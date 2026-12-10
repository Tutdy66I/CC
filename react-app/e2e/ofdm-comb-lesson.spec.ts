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
  await panel.getByLabel("查看信道").selectOption("awgn");
  await expect(interpretation).toContainText("理想 CSI 的实测 ZF BER");
  await page.reload();
  await expect(panel.getByRole("status")).toContainText("已恢复本地完整");
  await panel.getByText("解读所选结果", { exact: true }).click();
  await expect(panel.getByText("统计单位为帧", { exact: false })).toBeVisible();
});
