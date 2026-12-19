/**
 * Server-sent events over fetch, so a reconnect can send the `Last-Event-ID` header and the server replays only
 * what was missed. The stream closes for good once a `status` event carries a terminal status.
 */
import { useEffect, useRef, useState } from 'react'

export interface StreamEvent {
  type: 'progress' | 'log' | 'metric' | 'status' | string
  status?: string
  [key: string]: unknown
}

export type StreamState = 'connecting' | 'open' | 'reconnecting' | 'closed' | 'error'

export const TERMINAL_STATUSES = ['done', 'completed', 'succeeded', 'failed', 'error', 'cancelled', 'canceled']

export interface EventStreamOptions {
  onEvent: (event: StreamEvent, id: string | null) => void
  onState?: (state: StreamState) => void
  terminalStatuses?: readonly string[]
  /** Delay before reconnecting, in ms (doubles per consecutive failure, capped at 10 s). */
  retryMs?: number
  /** Give up after this many consecutive failed attempts. */
  maxRetries?: number
  fetchImpl?: typeof fetch
}

export interface SseMessage {
  id: string | null
  event: string
  data: string
}

/** Incremental parser for the text/event-stream format. Feed chunks, get complete messages. */
export function createSseParser(onMessage: (msg: SseMessage) => void, onRetry?: (ms: number) => void) {
  let buffer = ''
  let data: string[] = []
  let event = ''
  let id: string | null = null

  const dispatch = () => {
    if (data.length > 0) onMessage({ id, event: event || 'message', data: data.join('\n') })
    data = []
    event = ''
  }

  return (chunk: string) => {
    buffer += chunk
    const lines = buffer.split(/\r\n|\r|\n/)
    buffer = lines.pop() ?? ''
    for (const line of lines) {
      if (line === '') {
        dispatch()
        continue
      }
      if (line.startsWith(':')) continue
      const colon = line.indexOf(':')
      const field = colon === -1 ? line : line.slice(0, colon)
      let value = colon === -1 ? '' : line.slice(colon + 1)
      if (value.startsWith(' ')) value = value.slice(1)
      if (field === 'data') data.push(value)
      else if (field === 'event') event = value
      else if (field === 'id' && !value.includes('\0')) id = value
      else if (field === 'retry' && /^\d+$/.test(value)) onRetry?.(Number(value))
    }
  }
}

/** Open a reconnecting event stream. Returns a function that closes it. */
export function openEventStream(url: string, options: EventStreamOptions): () => void {
  const terminal = new Set(options.terminalStatuses ?? TERMINAL_STATUSES)
  const doFetch = options.fetchImpl ?? fetch
  const maxRetries = options.maxRetries ?? 20
  let retryMs = options.retryMs ?? 1000
  let lastEventId: string | null = null
  let failures = 0
  let finished = false
  let controller: AbortController | null = null
  let timer: ReturnType<typeof setTimeout> | null = null

  const setState = (s: StreamState) => options.onState?.(s)

  const finish = (state: StreamState) => {
    if (finished) return
    finished = true
    if (timer) clearTimeout(timer)
    controller?.abort()
    setState(state)
  }

  const scheduleReconnect = () => {
    if (finished) return
    failures += 1
    if (failures > maxRetries) {
      finish('error')
      return
    }
    setState('reconnecting')
    timer = setTimeout(connect, Math.min(retryMs * 2 ** (failures - 1), 10_000))
  }

  async function connect() {
    if (finished) return
    controller = new AbortController()
    const headers: Record<string, string> = { Accept: 'text/event-stream' }
    if (lastEventId !== null) headers['Last-Event-ID'] = lastEventId
    try {
      const res = await doFetch(url, { headers, signal: controller.signal, cache: 'no-store' })
      if (res.status === 404 || res.status === 410) {
        finish('error')
        return
      }
      if (!res.ok || !res.body) throw new Error(`stream failed: ${res.status}`)
      setState('open')
      const reader = res.body.getReader()
      const decoder = new TextDecoder()
      const parse = createSseParser(
        (msg) => {
          if (msg.id !== null) lastEventId = msg.id
          failures = 0
          let parsed: StreamEvent
          try {
            parsed = JSON.parse(msg.data) as StreamEvent
          } catch {
            parsed = { type: msg.event === 'message' ? 'log' : msg.event, line: msg.data }
          }
          options.onEvent(parsed, msg.id)
          if (parsed.type === 'status' && typeof parsed.status === 'string' && terminal.has(parsed.status)) {
            finish('closed')
          }
        },
        (ms) => {
          retryMs = ms
        },
      )
      while (!finished) {
        const { done, value } = await reader.read()
        if (done) break
        parse(decoder.decode(value, { stream: true }))
      }
      if (!finished) scheduleReconnect()
    } catch (err) {
      if (finished) return
      if (err instanceof DOMException && err.name === 'AbortError') return
      scheduleReconnect()
    }
  }

  setState('connecting')
  void connect()
  return () => finish('closed')
}

export interface UseEventStreamResult {
  events: StreamEvent[]
  last: StreamEvent | null
  state: StreamState
}

/**
 * Subscribe to an SSE endpoint while `url` is non-null. Keeps every event (capped at `maxEvents`), reconnects with
 * Last-Event-ID, and stops once a terminal status arrives.
 */
export function useEventStream(
  url: string | null,
  options: { onEvent?: (event: StreamEvent) => void; maxEvents?: number; terminalStatuses?: readonly string[] } = {},
): UseEventStreamResult {
  const [events, setEvents] = useState<StreamEvent[]>([])
  const [state, setState] = useState<StreamState>(url ? 'connecting' : 'closed')
  const onEventRef = useRef(options.onEvent)
  onEventRef.current = options.onEvent
  const maxEvents = options.maxEvents ?? 5000
  const terminalKey = (options.terminalStatuses ?? TERMINAL_STATUSES).join('|')

  useEffect(() => {
    setEvents([])
    if (!url) {
      setState('closed')
      return
    }
    return openEventStream(url, {
      terminalStatuses: terminalKey.split('|'),
      onState: setState,
      onEvent: (event) => {
        onEventRef.current?.(event)
        setEvents((prev) => {
          const next = prev.length >= maxEvents ? prev.slice(prev.length - maxEvents + 1) : prev.slice()
          next.push(event)
          return next
        })
      },
    })
  }, [url, maxEvents, terminalKey])

  return { events, last: events.length > 0 ? events[events.length - 1] : null, state }
}
