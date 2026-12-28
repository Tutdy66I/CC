import { expect, test } from "@playwright/test";

test("OFDM teaching visualizations are keyboard operable and independent of the experiment", async ({
  page,
}) => {
  await page.addInitScript(() =>
    localStorage.setItem("signallab-ofdm-mode", "comb"),
  );
  const teachingRequests: string[] = [];
  const experimentWorkers: string[] = [];
  page.on("request", (request) => {
    if (request.url().includes("OfdmConceptExplorer"))
      teachingRequests.push(request.url());
  });
  page.on("worker", (worker) => {
    if (worker.url().includes("ofdmCombResearch.worker"))
      experimentWorkers.push(worker.url());
  });
  await page.goto("/#/signallab");
  const experiment = page.getByRole("region", {
    name: "OFDM 梳状导频与插值",
    exact: true,
  });
  const run = experiment.getByRole("button", {
    name: "冻结 OFDM 协议并运行",
    exact: true,
  });
  await expect(run).toBeEnabled();
  const nativeCp = experiment.getByLabel("OFDM CP 长度");
  const nativeDensity = experiment.getByLabel("导频数量列表");
  const cpBefore = await nativeCp.inputValue();
  const densityBefore = await nativeDensity.inputValue();

  const disclosure = experiment.getByText("交互可视化", { exact: true });
  const pilot = experiment.getByRole("region", { name: "复数插值与导频密度" });
  await expect(pilot).toHaveCount(0);
  expect(teachingRequests).toHaveLength(0);
  await disclosure.focus();
  await disclosure.press("Enter");
  await expect(pilot).toBeVisible();
  await expect(pilot.getByRole("img")).toHaveCount(2);
  await expect(pilot.getByRole("status")).toContainText(
    "左导频 -3，权重 0.667 · 右导频 +3，权重 0.333",
  );
  await pilot.getByLabel("教学导频数量").selectOption("12");
  await pilot.getByLabel("目标子载波").selectOption("8");
  await expect(pilot.getByRole("status")).toContainText("复误差幅度 0.000");
  await expect(pilot.getByRole("status")).toContainText(
    "导频 12 个，数据位置 4 个",
  );

  const topic = experiment.getByRole("radio", { name: "导频插值" });
  await topic.focus();
  await topic.press("ArrowRight");
  const prefix = experiment.getByRole("region", { name: "CP 长度与有效抽头" });
  await expect(prefix.getByRole("status")).toContainText("CP 不足");
  await expect(prefix.getByRole("status")).toContainText("最大有效时延 7");
  await prefix.getByRole("checkbox", { name: "启用最远抽头" }).uncheck();
  await expect(prefix.getByRole("status")).toContainText("最大有效时延 2");
  await expect(prefix.getByRole("status")).toContainText("CP 充分");
  await prefix
    .getByRole("slider", { name: "教学 CP 长度（采样）" })
    .press("Home");
  await expect(prefix.getByRole("status")).toContainText("CP 不足");

  await experiment.getByRole("radio", { name: "均衡增益" }).check();
  const equalizer = experiment.getByRole("region", {
    name: "ZF 与 MMSE 的原始输出",
  });
  const metrics = equalizer.getByRole("table", { name: "确定性均衡指标" });
  const noise = metrics
    .getByRole("row", { name: /原始输出噪声功率/ })
    .getByRole("cell");
  await expect(noise.nth(0)).toHaveText("1.600");
  await expect(noise.nth(1)).toHaveText("0.494");
  const evm = metrics
    .getByRole("row", { name: /判决坐标 EVM/ })
    .getByRole("cell");
  expect(await evm.nth(0).textContent()).toBe(await evm.nth(1).textContent());
  await expect(equalizer.getByRole("status")).toContainText("未编码硬判决一致");
  await equalizer.getByLabel("教学噪声功率 N₀").selectOption("0");
  await expect(noise.nth(0)).toHaveText("0.000");
  await expect(noise.nth(1)).toHaveText("0.000");
  await equalizer.getByLabel("教学信道幅度 |H|").selectOption("0");
  await expect(equalizer.getByRole("status")).toContainText("两法均擦除");
  await expect(evm.nth(0)).toHaveText("不适用");

  for (const viewport of [
    { width: 390, height: 844 },
    { width: 820, height: 1180 },
  ]) {
    await page.setViewportSize(viewport);
    expect(
      await equalizer.evaluate(
        (node) => node.scrollWidth <= node.clientWidth + 1,
      ),
    ).toBe(true);
  }
  await disclosure.press("Enter");
  await expect(equalizer).toHaveCount(0);
  await expect(nativeCp).toHaveValue(cpBefore);
  await expect(nativeDensity).toHaveValue(densityBefore);
  expect(experimentWorkers).toHaveLength(0);
  await expect(
    experiment.getByText("解读所选结果", { exact: true }),
  ).toHaveCount(0);
});
