import { expect, test, type Locator, type Page } from '@playwright/test'
import { readFile } from 'node:fs/promises'

async function openUnit(page: Page, name: string) {
  await page.goto('/#/signallab')
  const learning = page.locator('.signal-learning')
  await learning.getByText('通信工程学习路径', { exact: true }).press('Enter')
  const unit = learning
    .locator('li > details')
    .filter({ has: page.getByText(name, { exact: true }) })
  await unit.locator('summary').press('Enter')
  await expect(unit.getByText('可检验成果', { exact: true })).toBeVisible()
  return unit
}

async function jump(page: Page, unit: Locator, name: string, id: string) {
  await unit.getByRole('button', { name, exact: true }).press('Enter')
  await expect(page.locator(`#${id}`)).toBeFocused()
  await expect(page).toHaveURL(/#\/signallab$/)
}

async function openComb(page: Page, unit: Locator) {
  await jump(page, unit, '前往 OFDM 实验模式', 'ofdm-experiment')
  await page.getByLabel('OFDM 实验模式').selectOption('comb')
  return page.getByRole('region', { name: 'OFDM 梳状导频与插值', exact: true })
}

async function exportComb(page: Page, panel: Locator) {
  const download = page.waitForEvent('download')
  await panel
    .getByRole('button', { name: '导出 OFDM JSON', exact: true })
    .click()
  return readFile(await (await download).path(), 'utf8')
}

test('E3-4 unit 1 follows the three modulation links through noiseless decoding', async ({
  page,
}) => {
  const unit = await openUnit(page, '数字调制与星座图')
  for (const [link, id, field, noise, output, bits] of [
    [
      '前往 BPSK 比特与波形',
      'bpsk-controls',
      '输入比特流',
      /^启用 AWGN 噪声/,
      '恢复比特',
      '01',
    ],
    [
      '前往 QPSK 星座图',
      'qpsk-title',
      'QPSK 输入比特流',
      '启用 QPSK AWGN 噪声',
      'QPSK 恢复比特',
      '00011110',
    ],
    [
      '前往 16QAM 星座图',
      'qam-title',
      '16QAM 输入比特流',
      '启用 16QAM AWGN 噪声',
      '16QAM 恢复比特',
      Array.from({ length: 16 }, (_, value) =>
        value.toString(2).padStart(4, '0'),
      ).join(''),
    ],
  ] as const) {
    await jump(page, unit, link, id)
    await page.getByLabel(field, { exact: true }).fill(bits)
    await page.getByRole('checkbox', { name: noise }).uncheck()
    await expect(page.getByLabel(output, { exact: true })).toHaveText(
      bits.slice(0, 32),
    )
  }
})

test('E3-4 unit 2 checks measured error counts and reaches the fading lab', async ({
  page,
}) => {
  const unit = await openUnit(page, '信道、噪声与误码率')
  await jump(page, unit, '前往 BER 曲线实验', 'signal-sweep-title')
  const panel = page.getByRole('region', { name: 'BER 曲线实验', exact: true })
  await panel
    .getByRole('combobox', { name: '每点比特数', exact: true })
    .selectOption('10000')
  await panel.getByLabel('扫描基础种子').fill('42')
  await panel.getByRole('button', { name: '开始 BER 扫描' }).click()
  await expect(panel.getByRole('status').first()).toHaveText('扫描完成：8/8 点')
  const cells = panel.locator('tbody tr').first().locator('td')
  const bits = Number((await cells.nth(1).innerText()).replace(/\D/g, ''))
  const errors = Number(await cells.nth(2).innerText())
  const measured = Number(await cells.nth(3).innerText())
  expect(bits).toBe(10000)
  expect(errors).toBeGreaterThan(0)
  expect(measured).toBeCloseTo(errors / bits, 3)
  await expect(panel).toContainText('不表示真实 BER')
  await expect(page.locator('#channel-title')).toBeVisible()
  await jump(page, unit, '前往无线衰落实验', 'channel-title')
})

test('E3-4 unit 3 compares phase and frequency controls and runs synchronization explicitly', async ({
  page,
}) => {
  const unit = await openUnit(page, '载波频偏与同步')
  await jump(page, unit, '前往相位与频率偏移实验', 'carrier-title')
  const carrier = page.getByRole('region', {
    name: '相位与频率偏移实验',
    exact: true,
  })
  await expect(
    carrier.getByLabel('偏移实验类型').locator('option'),
  ).toHaveCount(2)
  await carrier.getByLabel('偏移实验类型').selectOption('frequency')
  await carrier.getByLabel('偏移扫描点').fill('0,0.25')
  await carrier.getByLabel('偏移启用 AWGN').uncheck()
  await carrier.getByRole('button', { name: '确认偏移方案并运行' }).click()
  await expect(carrier.getByRole('status')).toContainText('实验完成')
  await expect(carrier.getByRole('img', { name: '偏移相位轨迹' })).toBeVisible()
  await expect(page.locator('#joint-sync-title')).toBeVisible()
  await jump(page, unit, '前往 OFDM 接收同步', 'joint-sync-title')
  const sync = page.getByRole('region', { name: 'OFDM 接收同步', exact: true })
  await sync.getByLabel('同步试验帧数').fill('4')
  await sync.getByLabel('归一化频偏').fill('0.25')
  await sync.getByRole('button', { name: '运行同步对照' }).click()
  await expect(sync.getByRole('status')).toContainText('同步完成，已保存本地')
})

test('E3-4 unit 4 links the full-training frame and shows a saved frequency response', async ({
  page,
}) => {
  const unit = await openUnit(page, 'OFDM 基本原理')
  await jump(page, unit, '前往 OFDM 实验模式', 'ofdm-experiment')
  await expect(page.getByLabel('OFDM 实验模式')).toHaveValue('training')
  const panel = page.getByRole('region', {
    name: 'OFDM 与频率选择性多径',
    exact: true,
  })
  await panel.getByLabel('OFDM FFT 长度').selectOption('64')
  await expect(panel.getByLabel('OFDM 每侧活动载波')).toHaveValue('24')
  await panel.getByLabel('OFDM 试验帧数').fill('4')
  await panel.getByLabel('OFDM Eb/N0 列表').fill('8')
  await panel
    .getByRole('button', { name: '冻结 OFDM 协议并运行', exact: true })
    .click()
  await expect(panel.getByRole('status')).toContainText('已保存本地')
  await expect(
    panel.getByRole('img', { name: 'OFDM 信道频率响应' }),
  ).toBeVisible()
})

test('E3-4 unit 5 compares the isolated CP boundary with the saved CP0 result', async ({
  page,
}) => {
  const unit = await openUnit(page, '多径信道与循环前缀')
  const panel = await openComb(page, unit)
  await panel.getByText('交互可视化', { exact: true }).press('Enter')
  await panel.getByRole('radio', { name: '循环前缀' }).check()
  const model = panel.getByRole('region', { name: 'CP 长度与有效抽头' })
  const slider = model.getByRole('slider', { name: '教学 CP 长度（采样）' })
  await slider.press('Home')
  for (let i = 0; i < 6; i++) await slider.press('ArrowRight')
  await expect(model.getByRole('status')).toContainText('CP 不足')
  await slider.press('ArrowRight')
  await expect(model.getByRole('status')).toContainText('CP 充分')
  await expect(panel.getByLabel('OFDM CP 长度')).toHaveValue('16')
  await panel.getByText('实验引导', { exact: true }).click()
  await panel.getByRole('button', { name: '填入 CP0 对照' }).click()
  await panel.getByLabel('OFDM 试验帧数').fill('4')
  await panel
    .getByRole('button', { name: '冻结 OFDM 协议并运行', exact: true })
    .click()
  await expect(
    panel.getByRole('status').filter({ hasText: '已保存本地' }),
  ).toBeVisible()
  await panel.getByLabel('查看信道').selectOption('rayleigh')
  await panel.getByText('解读所选结果', { exact: true }).click()
  await expect(
    panel.getByText('CP 不足，标量 BER 理论', { exact: false }),
  ).toBeVisible()
  await expect(
    panel.getByText('所选记录能量口径：data Eb/N₀', { exact: true }),
  ).toBeVisible()
})

test('E3-4 unit 6 verifies interpolation and equalization before inspecting actual error metrics', async ({
  page,
}) => {
  const unit = await openUnit(page, '信道估计、导频插值及均衡')
  const panel = await openComb(page, unit)
  await panel.getByText('交互可视化', { exact: true }).press('Enter')
  const pilot = panel.getByRole('region', { name: '复数插值与导频密度' })
  await expect(pilot.getByRole('status')).toContainText(
    '左导频 -3，权重 0.667 · 右导频 +3，权重 0.333',
  )
  await panel.getByRole('radio', { name: '均衡增益' }).check()
  const equalizer = panel.getByRole('region', { name: 'ZF 与 MMSE 的原始输出' })
  await expect(equalizer.getByRole('status')).toContainText(
    '同 CSI 下增益感知的未编码硬判决一致',
  )
  await expect(panel.getByText('解读所选结果', { exact: true })).toHaveCount(0)
  await panel.getByText('实验引导', { exact: true }).click()
  await panel.getByRole('button', { name: '填入导频密度对照' }).click()
  await panel.getByLabel('OFDM 试验帧数').fill('4')
  await panel
    .getByRole('button', { name: '冻结 OFDM 协议并运行', exact: true })
    .click()
  await expect(
    panel.getByRole('status').filter({ hasText: '已保存本地' }),
  ).toBeVisible()
  const errors = panel.getByRole('table', {
    name: '梳状导频 EVM 与信道估计误差',
  })
  for (const column of [
    '原始输出 MSE / EVM',
    '判决坐标 EVM',
    '信道估计 MSE / NMSE',
  ]) {
    await expect(
      errors.getByRole('columnheader', { name: column, exact: true }),
    ).toBeVisible()
  }
})

test('E3-4 unit 7 binds the interpretation to saved energy basis and preserves the export', async ({
  page,
}) => {
  const unit = await openUnit(page, '高级 OFDM 实验与研究边界')
  const panel = await openComb(page, unit)
  await panel.getByText('实验引导', { exact: true }).click()
  await panel.getByRole('button', { name: '填入导频密度对照' }).click()
  await panel.getByLabel('OFDM 试验帧数').fill('4')
  await panel.getByLabel('OFDM 能量口径').selectOption('total-eb')
  await panel
    .getByRole('button', { name: '冻结 OFDM 协议并运行', exact: true })
    .click()
  await expect(panel.getByRole('status')).toContainText('已保存本地')
  const original = await exportComb(page, panel)
  expect(JSON.parse(original).plan.energyBasis).toBe('total-eb')
  await panel.getByLabel('OFDM 能量口径').selectOption('data-eb')
  const workers: string[] = []
  page.on('worker', (worker) => workers.push(worker.url()))
  await jump(page, unit, '前往 OFDM 实验模式', 'ofdm-experiment')
  await expect(panel.getByLabel('OFDM 能量口径')).toHaveValue('data-eb')
  await panel.getByLabel('数据统计范围').selectOption('common')
  await panel.getByText('解读所选结果', { exact: true }).press('Enter')
  const lesson = panel
    .locator('details[open]')
    .filter({ has: page.getByText('解读所选结果', { exact: true }) })
  await expect(lesson).toContainText('共同数据位置')
  await expect(lesson).toContainText('逐格 95% 区间')
  await expect(lesson).toContainText(
    '所选记录能量口径：total Eb/N₀（计入训练、导频和 CP）',
  )
  expect(await exportComb(page, panel)).toBe(original)
  expect(workers).toEqual([])
})
