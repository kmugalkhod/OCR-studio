/**
 * Typed fetch client over the OpenAPI types in api-types.ts (regenerate with `npm run gen:api`).
 * Non-2xx responses throw ApiError whose message is the server's `detail` (or `message`).
 */
import type { paths } from './api-types'

export type HttpMethod = 'get' | 'post' | 'put' | 'patch' | 'delete'

/** Paths that define an operation for method M. */
export type PathsWith<M extends HttpMethod> = {
  [P in keyof paths]: NonNullable<paths[P][M]> extends never ? never : P
}[keyof paths]

type Operation<P extends keyof paths, M extends HttpMethod> = NonNullable<paths[P][M]>

type JsonOf<R> = R extends { content: { 'application/json': infer T } } ? T : unknown

/** JSON body of the operation's 200/201 response. */
export type ResponseOf<P extends keyof paths, M extends HttpMethod> =
  Operation<P, M> extends { responses: infer R }
    ? 200 extends keyof R
      ? JsonOf<R[200]>
      : 201 extends keyof R
        ? JsonOf<R[201]>
        : unknown
    : unknown

type ParamsOf<O> = O extends { parameters: infer Prm } ? Prm : never
type BodyOf<O> = O extends { requestBody?: { content: infer C } }
  ? C extends { 'application/json': infer J }
    ? J
    : FormData
  : never

export interface RequestOptions<P extends keyof paths, M extends HttpMethod> {
  path?: ParamsOf<Operation<P, M>> extends { path?: infer X } ? X : never
  query?: ParamsOf<Operation<P, M>> extends { query?: infer X } ? X : never
  body?: BodyOf<Operation<P, M>>
  signal?: AbortSignal
}

export class ApiError extends Error {
  readonly status: number
  readonly detail: unknown

  constructor(status: number, message: string, detail?: unknown) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
  }
}

/** Turn a FastAPI error payload into a readable message. */
export function errorMessage(payload: unknown, fallback: string): string {
  if (typeof payload === 'string' && payload.trim()) return payload
  if (payload && typeof payload === 'object') {
    const { detail, message } = payload as { detail?: unknown; message?: unknown }
    if (typeof detail === 'string' && detail) return detail
    if (Array.isArray(detail) && detail.length > 0) {
      return detail
        .map((d) => {
          const item = d as { msg?: unknown; loc?: unknown }
          const loc = Array.isArray(item.loc) ? item.loc.filter((p) => p !== 'body').join('.') : ''
          const msg = typeof item.msg === 'string' ? item.msg : JSON.stringify(d)
          return loc ? `${loc}: ${msg}` : msg
        })
        .join('; ')
    }
    if (detail && typeof detail === 'object') return errorMessage(detail, fallback)
    if (typeof message === 'string' && message) return message
  }
  return fallback
}

/** Fill `{name}` placeholders and append the query string. */
export function buildUrl(
  template: string,
  pathParams?: Record<string, unknown>,
  query?: Record<string, unknown>,
): string {
  const url = template.replace(/\{(\w+)\}/g, (_, name: string) => {
    const value = pathParams?.[name]
    if (value === undefined || value === null) throw new Error(`Missing path parameter "${name}" for ${template}`)
    return encodeURIComponent(String(value))
  })
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(query ?? {})) {
    if (value === undefined || value === null) continue
    for (const v of Array.isArray(value) ? value : [value]) search.append(key, String(v))
  }
  const qs = search.toString()
  return qs ? `${url}?${qs}` : url
}

/** Low-level request: returns parsed JSON (or text / undefined) and throws ApiError on failure. */
export async function request<T = unknown>(
  method: string,
  url: string,
  init: { body?: unknown; signal?: AbortSignal } = {},
): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  let body: BodyInit | undefined
  if (init.body instanceof FormData) {
    body = init.body
  } else if (init.body !== undefined) {
    headers['Content-Type'] = 'application/json'
    body = JSON.stringify(init.body)
  }

  let res: Response
  try {
    res = await fetch(url, { method: method.toUpperCase(), headers, body, signal: init.signal })
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') throw err
    throw new ApiError(0, 'Cannot reach the OCR Studio server. Is it running?', err)
  }

  const type = res.headers.get('content-type') ?? ''
  const payload: unknown =
    res.status === 204 ? undefined : type.includes('json') ? await res.json().catch(() => undefined) : await res.text()

  if (!res.ok) {
    throw new ApiError(res.status, errorMessage(payload, `${res.status} ${res.statusText || 'Request failed'}`), payload)
  }
  return payload as T
}

function call<M extends HttpMethod>(method: M) {
  return <P extends PathsWith<M>>(path: P, options: RequestOptions<P, M> = {}): Promise<ResponseOf<P, M>> =>
    request<ResponseOf<P, M>>(
      method,
      buildUrl(
        path as string,
        options.path as Record<string, unknown> | undefined,
        options.query as Record<string, unknown> | undefined,
      ),
      { body: options.body, signal: options.signal },
    )
}

export const api = {
  get: call('get'),
  post: call('post'),
  put: call('put'),
  patch: call('patch'),
  delete: call('delete'),
}
