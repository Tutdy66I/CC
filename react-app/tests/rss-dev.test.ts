import assert from 'node:assert/strict'
import test from 'node:test'
import { createServer } from 'vite'

test('RSS dev proxy handles same-origin requests without a cross-origin grant', async () => {
  const server = await createServer({
    envDir: false,
    logLevel: 'error',
    server: {
      host: '127.0.0.1',
      port: 0,
      open: false,
      hmr: false,
      watch: null,
    },
    optimizeDeps: { noDiscovery: true },
  })
  try {
    await server.listen()
    const address = server.httpServer?.address()
    assert.ok(address && typeof address !== 'string')
    const origin = 'http://127.0.0.1:' + address.port
    const grants = []
    for (const source of [
      origin,
      'https://reader.example.invalid',
      'null',
      'http://localhost:8123',
    ]) {
      // Missing input exercises the actual middleware without contacting a feed.
      const response = await fetch(origin + '/api/rss-proxy', {
        headers: { Origin: source },
      })
      assert.equal(response.status, 400)
      assert.equal(await response.text(), 'Missing "url" query parameter')
      const grant = response.headers.get('access-control-allow-origin')
      console.log(source, response.status, grant)
      if (grant && !(source === origin && grant === origin))
        grants.push({ source, grant })
    }
    assert.deepEqual(grants, [])
  } finally {
    await server.close()
  }
})
