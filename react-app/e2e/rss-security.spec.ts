import { expect, test, type Page } from '@playwright/test'

const feed = 'https://reader.example.invalid/news'
const summary = 'Fish &amp; <b>Chips</b> 中文 2 &lt; 3'
const markers =
  '<img src="/rss-fixture/image"><iframe src="/rss-fixture/frame"></iframe>'
const hidden =
  '<style>hiddenStyle</style><script type="application/json">"hiddenData"</script>'
const xml = (format: 'RSS' | 'Atom', title: string) => {
  const description = '<![CDATA[' + summary + markers + hidden + ']]>'
  return format === 'RSS'
    ? `<rss version="2.0"><channel><title>Morning</title><link>https://news.example.invalid/</link><description>Feed</description>
       <item><title>${title}</title><link>http://news.example.invalid/post?q=1</link><description>${description}</description></item>
       <item><title>Other</title><link>data:,unused</link><description>Second</description></item></channel></rss>`
    : `<feed xmlns="http://www.w3.org/2005/Atom"><title>Morning</title><link rel="alternate" href="https://news.example.invalid/"/>
       <entry><title>${title}</title><link rel="alternate" href="http://news.example.invalid/post?q=1"/><summary type="html">${description}</summary></entry>
       <entry><title>Other</title><link rel="alternate" href="data:,unused"/><content>Second</content></entry></feed>`
}

async function intercept(page: Page, getXML: () => string) {
  const resources: string[] = []
  const requests: string[] = []
  await page.context().route('**/*', async (route) => {
    const url = new URL(route.request().url())
    if (
      url.pathname.startsWith('/rss-fixture/') ||
      !['127.0.0.1', 'localhost'].includes(url.hostname)
    ) {
      resources.push(url.pathname)
      return route.fulfill({ status: 204 })
    }
    if (url.pathname === '/api/rss-proxy') {
      requests.push(url.searchParams.get('url') ?? '')
      return route.fulfill({ contentType: 'application/xml', body: getXML() })
    }
    return route.continue()
  })
  return { resources, requests }
}

async function add(page: Page) {
  await page.goto('/#/rss')
  await page.locator('.rss-add-input').fill(feed)
  await page.getByRole('button', { name: 'Add', exact: true }).click()
  await expect(page.locator('.rss-item').first()).toBeVisible()
}

test('plain articles remain searchable and retain the previous result on a bad refresh', async ({
  page,
}) => {
  let body =
    '<rss><channel><title>Bulletin</title><link>http://example.invalid/</link><item><title>Small update</title><description><![CDATA[Normal <em>news</em> &amp; events]]></description></item></channel></rss>'
  const { resources } = await intercept(page, () => body)
  await add(page)
  await expect(page.locator('.rss-item-desc')).toHaveText(
    'Normal news & events',
  )
  await page.getByRole('searchbox').fill('small')
  await expect(page.locator('.rss-item')).toHaveCount(1)
  body = '<rss>'
  await page.getByRole('button', { name: 'Refresh' }).click()
  await expect(page.locator('.rss-error')).toBeVisible()
  await expect(page.locator('.rss-item-title')).toHaveText('Small update')
  await page.reload()
  await expect(page.locator('.rss-item-title')).toHaveText('Small update')
  expect(resources).toEqual([])
  // Positive control proves the local request observer can see a real image request.
  await page.evaluate(
    () =>
      new Promise<void>((resolve) => {
        const img = new Image()
        img.onload = img.onerror = () => resolve()
        img.src = '/rss-fixture/control'
      }),
  )
  expect(resources).toEqual(['/rss-fixture/control'])
})

for (const format of ['RSS', 'Atom'] as const) {
  test(`${format} text, links and search survive refresh and offline cache`, async ({
    page,
  }) => {
    let title = 'First'
    const { resources, requests } = await intercept(page, () =>
      xml(format, title),
    )
    await add(page)
    const reader = page.locator('.rss-reader')
    const check = async () => {
      await expect(reader.locator('.rss-item-title').first()).toHaveText(title)
      await expect(reader.locator('img,iframe,script,style')).toHaveCount(0)
      await expect(reader.locator('.rss-feed-title a')).toHaveAttribute(
        'href',
        'https://news.example.invalid/',
      )
      await expect(reader.locator('.rss-item-title a')).toHaveCount(1)
      await expect(reader.locator('.rss-item-title a')).toHaveAttribute(
        'href',
        'http://news.example.invalid/post?q=1',
      )
      await expect(reader.locator('.rss-item-title a')).toHaveAttribute(
        'rel',
        'noopener noreferrer',
      )
      expect
        .soft(await reader.locator('.rss-item-desc').first().textContent())
        .toBe('Fish & Chips 中文 2 < 3')
    }
    await check()
    const search = reader.getByRole('searchbox')
    await search.fill('CHIPS 中文')
    await expect(reader.locator('.rss-item')).toHaveCount(1)
    await search.fill('hiddenData')
    expect.soft(await reader.locator('.rss-item').count()).toBe(0)
    await reader.getByRole('button', { name: 'Clear' }).click()
    title = 'Updated'
    await reader.getByRole('button', { name: 'Refresh' }).click()
    await check()
    await page.reload()
    await check()
    expect(requests).toEqual([feed, feed])
    console.log(format, 'resource attempts', JSON.stringify(resources))
    expect(resources).toEqual([])
  })
}

test('historical untrusted cache and fresh links have identical rules', async ({
  page,
}) => {
  const rejected = [
    'javascript:',
    'data:,unused',
    'file:///unused',
    'mailto:unused@example.invalid',
    '//relative.invalid',
    '/local',
    'not a url',
    'https://',
    'https://example.invalid:99999',
    'https:missing-slashes.invalid',
    'https:///ambiguous.invalid',
    'https://name\\path.invalid/',
    'https://host.invalid/line\nbreak',
    'https://user@example.invalid/',
  ]
  const allowed = [
    'http://example.invalid/one',
    'HTTPS://Example.invalid/two?word=hello#ok',
  ]
  const links = [...rejected, ...allowed]
  const { requests, resources } = await intercept(
    page,
    () =>
      `<rss><channel><title>Feed</title><link>data:,unused</link>${links.map((url, i) => `<item><title>Article ${i}</title><link>${url}</link><description>Text</description></item>`).join('')}</channel></rss>`,
  )
  await page.goto('/#/rss')
  await page.evaluate(
    ({ links, feed, markers }) => {
      const meta = {
        url: feed,
        title: 'Feed',
        link: 'data:,unused',
        description: 'News',
        lastFetched: new Date().toISOString(),
      }
      const items = links.map((link, i) => ({
        id: String(i),
        title: 'Article ' + i,
        link,
        description: '<em>Text</em>' + markers,
        pubDate: '',
        feedUrl: feed,
      }))
      localStorage.setItem('rss-feeds-v1', JSON.stringify([meta]))
      localStorage.setItem(
        'rss-items-' + btoa(encodeURIComponent(feed)),
        JSON.stringify({ items, savedAt: Date.now() }),
      )
    },
    { links, feed, markers },
  )
  await page.reload()
  const check = async () => {
    await expect(page.locator('.rss-item')).toHaveCount(links.length)
    expect.soft(await page.locator('.rss-feed-title a').count()).toBe(0)
    const targets = await page
      .locator('.rss-item-title a')
      .evaluateAll((nodes) =>
        nodes.map((node) => (node as HTMLAnchorElement).href),
      )
    console.log('visible targets', JSON.stringify(targets))
    expect.soft(targets).toEqual(allowed.map((link) => new URL(link).href))
    await expect(page.locator('.rss-item-desc').first()).toHaveText('Text')
  }
  await check()
  expect(requests).toEqual([])
  const refresh = page.getByRole('button', { name: 'Refresh' })
  await Promise.all([
    page.waitForResponse((res) => res.url().includes('/api/rss-proxy')),
    refresh.click(),
  ])
  await expect(refresh).toBeEnabled()
  await check()
  expect(requests).toEqual([feed])
  console.log('legacy resource attempts', JSON.stringify(resources))
  expect(resources).toEqual([])
})
