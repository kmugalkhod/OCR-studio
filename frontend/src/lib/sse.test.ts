// Run with: npm test (node --test, no browser needed).
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createSseParser, openEventStream, type SseMessage, type StreamEvent, type StreamState } from './sse.ts'

function streamResponse(body: string): Response {
  return new Response(
    new ReadableStream({
      start(controller) {
        controller.enqueue(new TextEncoder().encode(body))
        controller.close()
      },
    }),
    { status: 200, headers: { 'content-type': 'text/event-stream' } },
  )
}

function waitFor(cond: () => boolean, ms = 2000): Promise<void> {
  const start = Date.now()
  return new Promise((resolve, reject) => {
    const tick = () => {
      if (cond()) resolve()
      else if (Date.now() - start > ms) reject(new Error('timed out'))
      else setTimeout(tick, 5)
    }
    tick()
  })
}

test('parser handles ids, multi-line data, comments and split chunks', () => {
  const out: SseMessage[] = []
  const feed = createSseParser((m) => out.push(m))
  feed(': keep-alive\nid: 7\nevent: progress\ndata: {"a":')
  feed('1}\n\ndata: line1\ndata: line2\n\n')
  assert.deepEqual(out, [
    { id: '7', event: 'progress', data: '{"a":1}' },
    { id: '7', event: 'message', data: 'line1\nline2' },
  ])
})

test('reconnect sends Last-Event-ID of the last event received, then closes on terminal status', async () => {
  const calls: Record<string, string>[] = []
  const bodies = [
    'id: 1\ndata: {"type":"progress","done":1}\n\nid: 2\ndata: {"type":"progress","done":2}\n\n',
    'id: 3\ndata: {"type":"status","status":"done"}\n\n',
  ]
  const fakeFetch = (async (_url: string, init?: RequestInit) => {
    calls.push({ ...(init?.headers as Record<string, string>) })
    return streamResponse(bodies[calls.length - 1] ?? '')
  }) as typeof fetch

  const events: StreamEvent[] = []
  const states: StreamState[] = []
  openEventStream('/api/evals/x/events', {
    fetchImpl: fakeFetch,
    retryMs: 1,
    onEvent: (e) => events.push(e),
    onState: (s) => states.push(s),
  })

  await waitFor(() => states.includes('closed'))
  assert.equal(calls.length, 2)
  assert.equal(calls[0]['Last-Event-ID'], undefined)
  assert.equal(calls[1]['Last-Event-ID'], '2')
  assert.deepEqual(
    events.map((e) => e.type),
    ['progress', 'progress', 'status'],
  )
  assert.ok(states.includes('reconnecting'))
  await new Promise((r) => setTimeout(r, 20))
  assert.equal(calls.length, 2, 'no reconnect after a terminal status')
})

test('close() stops the stream and prevents reconnects', async () => {
  let count = 0
  const fakeFetch = (async () => {
    count += 1
    return streamResponse('data: {"type":"log","line":"hi"}\n\n')
  }) as typeof fetch
  const states: StreamState[] = []
  const close = openEventStream('/x', { fetchImpl: fakeFetch, retryMs: 50, onEvent: () => {}, onState: (s) => states.push(s) })
  await waitFor(() => states.includes('reconnecting'))
  close()
  await new Promise((r) => setTimeout(r, 120))
  assert.equal(count, 1)
  assert.equal(states.at(-1), 'closed')
})
