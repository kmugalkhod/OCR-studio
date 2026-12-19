// Run with: npm test (node --test, no browser needed).
import assert from 'node:assert/strict'
import { afterEach, test } from 'node:test'
import { api, ApiError, buildUrl, errorMessage } from './api.ts'

const realFetch = globalThis.fetch
afterEach(() => {
  globalThis.fetch = realFetch
})

function mockFetch(status: number, body: unknown, seen?: { url?: string; init?: RequestInit }) {
  globalThis.fetch = (async (url: string, init?: RequestInit) => {
    if (seen) Object.assign(seen, { url, init })
    return new Response(typeof body === 'string' ? body : JSON.stringify(body), {
      status,
      headers: { 'content-type': typeof body === 'string' ? 'text/plain' : 'application/json' },
    })
  }) as typeof fetch
}

test('errorMessage reads FastAPI detail strings and validation lists', () => {
  assert.equal(errorMessage({ detail: 'Dataset not found' }, 'x'), 'Dataset not found')
  assert.equal(
    errorMessage({ detail: [{ loc: ['body', 'model_ids'], msg: 'Field required' }] }, 'x'),
    'model_ids: Field required',
  )
  assert.equal(errorMessage({ message: 'boom' }, 'x'), 'boom')
  assert.equal(errorMessage(undefined, 'fallback'), 'fallback')
})

test('buildUrl fills path params and skips empty query values', () => {
  assert.equal(
    buildUrl('/api/datasets/{id}/rows', { id: 'a b' }, { split: 'test', status: undefined, limit: 5 }),
    '/api/datasets/a%20b/rows?split=test&limit=5',
  )
  assert.throws(() => buildUrl('/api/datasets/{id}', {}), /Missing path parameter "id"/)
})

test('typed get returns the JSON body', async () => {
  const seen: { url?: string; init?: RequestInit } = {}
  mockFetch(200, { status: 'ok', mock: true }, seen)
  const health = await api.get('/api/health')
  assert.deepEqual(health, { status: 'ok', mock: true })
  assert.equal(seen.url, '/api/health')
  assert.equal(seen.init?.method, 'GET')
})

test('error responses throw ApiError carrying the server message', async () => {
  mockFetch(409, { detail: 'Test split has unverified rows' })
  await assert.rejects(api.get('/api/health'), (err: unknown) => {
    assert.ok(err instanceof ApiError)
    assert.equal(err.status, 409)
    assert.equal(err.message, 'Test split has unverified rows')
    return true
  })
})
