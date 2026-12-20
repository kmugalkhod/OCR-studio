// Run with: npm test (node --test).
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { formatDuration, formatStarted, splitError } from './runs.ts'

test('durations read like the mockup', () => {
  assert.equal(formatDuration(undefined), '—')
  assert.equal(formatDuration(14.2), '14 s')
  assert.equal(formatDuration(52 * 60), '52 min')
  assert.equal(formatDuration(72 * 60), '1 h 12 min')
})

test('start times are relative to today', () => {
  const now = new Date(2026, 11, 20, 15, 0)
  assert.equal(formatStarted(new Date(2026, 11, 20, 14, 21).toISOString(), now), 'Today 14:21')
  assert.equal(formatStarted(new Date(2026, 11, 19, 18, 40).toISOString(), now), 'Yesterday 18:40')
  assert.equal(formatStarted(new Date(2026, 11, 2, 9, 5).toISOString(), now), '2 Dec 09:05')
})

test('the stored failure splits into message, kind and hint', () => {
  assert.deepEqual(splitError('Out of memory at step 37 (oom). Lower max_pixels or use 2B 4-bit.'), {
    message: 'Out of memory at step 37',
    kind: 'oom',
    hint: 'Lower max_pixels or use 2B 4-bit.',
  })
  assert.deepEqual(splitError('Server restarted during training'), {
    message: 'Server restarted during training',
    kind: null,
    hint: null,
  })
  assert.deepEqual(splitError(null), { message: '', kind: null, hint: null })
})
