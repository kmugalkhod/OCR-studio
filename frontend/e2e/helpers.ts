import { mkdirSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, type APIRequestContext, type Page } from '@playwright/test'

export const ARTIFACTS_DIR = path.join(path.dirname(fileURLToPath(import.meta.url)), 'artifacts')

/** Save a full-page screenshot to e2e/artifacts/<name>.png. */
export async function screenshot(page: Page, name: string): Promise<string> {
  mkdirSync(ARTIFACTS_DIR, { recursive: true })
  const file = path.join(ARTIFACTS_DIR, `${name}.png`)
  await page.screenshot({ path: file, fullPage: true })
  return file
}

export interface DatasetSummary {
  id: string
  name: string
  [key: string]: unknown
}

/** Import the local CORD-v2 sample with a small row limit (re-importing returns the existing dataset). */
export async function loadCordSample(request: APIRequestContext, limit = 12): Promise<DatasetSummary> {
  const res = await request.post(`/api/datasets/sample/cord?limit=${limit}`)
  expect(res.ok(), `CORD import failed: ${res.status()} ${await res.text()}`).toBeTruthy()
  const body = (await res.json()) as DatasetSummary & { dataset?: DatasetSummary }
  return body.dataset ?? body
}

/** Wait until a job-like resource (eval, run, job) reaches a terminal status; returns its final JSON. */
export async function waitForStatus(
  request: APIRequestContext,
  url: string,
  statuses: readonly string[] = ['done', 'completed', 'succeeded', 'failed', 'error', 'cancelled'],
  timeoutMs = 90_000,
): Promise<Record<string, unknown>> {
  let last: Record<string, unknown> = {}
  await expect
    .poll(
      async () => {
        const res = await request.get(url)
        last = res.ok() ? ((await res.json()) as Record<string, unknown>) : {}
        return String(last.status ?? '')
      },
      { timeout: timeoutMs, intervals: [500, 1000, 2000] },
    )
    .toMatch(new RegExp(`^(${statuses.join('|')})$`))
  return last
}

/** Open an app page and wait for the shell to render. */
export async function openPage(page: Page, route = '/'): Promise<void> {
  await page.goto(route)
  await expect(page.locator('#root')).not.toBeEmpty()
}
