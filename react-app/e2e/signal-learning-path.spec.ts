import { expect, test, type Page } from '@playwright/test'

const units = [
  '数字调制与星座图',
  '信道、噪声与误码率',
  '载波频偏与同步',
  'OFDM 基本原理',
  '多径信道与循环前缀',
  '信道估计、导频插值及均衡',
  '高级 OFDM 实验与研究边界',
]

async function openLab(page: Page) {
  await page.goto('/#/signallab')
  await expect(
    page.getByRole('heading', { name: 'SignalLab AI' }),
  ).toBeVisible()
}

test('learning path is optional and all seven units have a usable independent entry', async ({
  page,
}) => {
  await openLab(page)
  const path = page.locator('.signal-learning')
  const disclosure = path.locator(':scope > summary')
  const nav = page.getByRole('navigation', { name: '实验章节' })
  await expect(nav.getByRole('button', { name: 'OFDM 研究' })).toBeVisible()
  await expect(nav.getByRole('button', { name: 'v1.5 工程对照' })).toBeVisible()
  await expect(path.getByRole('list')).toBeHidden()

  await disclosure.focus()
  await page.keyboard.press('Enter')
  const list = path.getByRole('list', { name: '学习单元' })
  await expect(list.getByRole('listitem')).toHaveCount(7)
  for (const title of [...units].reverse()) {
    const item = list.getByRole('listitem').filter({ hasText: title })
    await item.locator('summary').click()
    for (const label of [
      '学习目标',
      '前置知识',
      '推荐实验',
      '观察重点',
      '可检验成果',
    ]) {
      await expect(item.getByText(label, { exact: true })).toBeVisible()
    }
    await expect(item.getByRole('button').first()).toBeEnabled()
    await expect(list.locator('details[open]')).toHaveCount(1)
  }
})

test('experiment buttons reach the existing panels and preserve keyboard navigation', async ({
  page,
}) => {
  await openLab(page)
  const path = page.locator('.signal-learning')
  await path.locator(':scope > summary').click()
  await expect(page.locator('#channel-title')).toBeVisible()
  await expect(page.locator('#joint-sync-title')).toBeVisible()

  const destinations = [
    [0, '前往 BPSK 比特与波形', 'bpsk-controls'],
    [0, '前往 QPSK 星座图', 'qpsk-title'],
    [0, '前往 16QAM 星座图', 'qam-title'],
    [1, '前往 BER 曲线实验', 'signal-sweep-title'],
    [1, '前往无线衰落实验', 'channel-title'],
    [2, '前往相位与频率偏移实验', 'carrier-title'],
    [2, '前往 OFDM 接收同步', 'joint-sync-title'],
    ...[3, 4, 5, 6].map(
      (unit) => [unit, '前往 OFDM 实验模式', 'ofdm-experiment'] as const,
    ),
  ] as const
  for (const [unit, label, target] of destinations) {
    const item = path.locator('li > details').nth(unit)
    if ((await item.getAttribute('open')) === null) {
      await item.locator('summary').click()
    }
    await item.getByRole('button', { name: label, exact: true }).press('Enter')
    await expect(page.locator(`#${target}`)).toBeFocused()
    await expect(page).toHaveURL(/#\/signallab$/)
  }
  await page.keyboard.press('Tab')
  await expect(page.getByLabel('OFDM 实验模式')).toBeFocused()
})

test('path links keep the selected OFDM mode and explicit run controls', async ({
  page,
}) => {
  await openLab(page)
  const mode = page.getByLabel('OFDM 实验模式')
  await expect(mode).toHaveValue('training')
  await mode.selectOption('comb')
  const experiment = page.getByRole('region', { name: 'OFDM 梳状导频与插值' })
  const cp = experiment.getByLabel('OFDM CP 长度')
  await cp.fill('7')
  const workerUrls: string[] = []
  page.on('worker', (worker) => workerUrls.push(worker.url()))
  const path = page.locator('.signal-learning')
  await path.locator(':scope > summary').click()
  await path.getByText('高级 OFDM 实验与研究边界', { exact: true }).click()
  await path.getByRole('button', { name: '前往 OFDM 实验模式' }).click()
  await expect(mode).toHaveValue('comb')
  await expect(cp).toHaveValue('7')
  await expect(experiment.getByText('实验引导', { exact: true })).toBeVisible()
  await expect(
    experiment.getByText('交互可视化', { exact: true }),
  ).toBeVisible()
  await expect(
    experiment.getByRole('button', { name: '冻结 OFDM 协议并运行' }),
  ).toBeEnabled()
  expect(workerUrls).toHaveLength(0)
})

test('learning content fits phone and tablet viewports with visible keyboard focus', async ({
  page,
}) => {
  await openLab(page)
  for (const viewport of [
    { width: 360, height: 800 },
    { width: 820, height: 1180 },
  ]) {
    await page.setViewportSize(viewport)
    const path = page.locator('.signal-learning')
    const summary = path.locator(':scope > summary')
    await summary.focus()
    await page.keyboard.press('Space')
    const last = path.locator('li > details').last().locator('summary')
    await last.focus()
    await page.keyboard.press('Enter')
    await expect(last).toBeFocused()
    await expect(last).toHaveCSS('outline-style', 'solid')
    await expect(
      path.locator('li').last().getByText('可检验成果', { exact: true }),
    ).toBeVisible()
    const fits = await path.evaluate((element) => {
      const { right, left } = element.getBoundingClientRect()
      return (
        left >= 0 &&
        right <= innerWidth &&
        element.scrollWidth <= element.clientWidth
      )
    })
    expect(fits).toBe(true)
    await last.press('Enter')
    await summary.press('Enter')
    await expect(last).toBeHidden()
  }
})

test('a pending experiment announces its state without changing routes', async ({
  page,
}) => {
  let release = () => {}
  const pending = new Promise<void>((resolve) => {
    release = resolve
  })
  await page.route(
    /\/assets\/JointSyncExperiment-[^/]+\.js$/,
    async (route) => {
      await pending
      await route.continue()
    },
  )
  try {
    await openLab(page)
    const path = page.locator('.signal-learning')
    await path.locator(':scope > summary').click()
    await path.getByText('载波频偏与同步', { exact: true }).click()
    const destination = path.getByRole('button', { name: '前往 OFDM 接收同步' })
    await destination.press('Enter')
    await expect(path.getByRole('status')).toHaveText(
      '实验区尚未加载完成，请稍后再打开。',
    )
    await expect(destination).toBeFocused()
    await expect(page).toHaveURL(/#\/signallab$/)
    release()
    const panel = page.getByRole('heading', {
      name: 'OFDM 接收同步',
      exact: true,
    })
    await expect(panel).toBeVisible()
    await destination.press('Enter')
    await expect(panel).toBeFocused()
    await expect(path.getByRole('status')).toBeEmpty()
  } finally {
    release()
  }
})
