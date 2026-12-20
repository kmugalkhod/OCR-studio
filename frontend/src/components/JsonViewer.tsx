import { Fragment, type ReactNode } from 'react'

import { cn } from '@/lib/utils'

type JsonViewerProps = {
  /** Parsed JSON to show. When it is `undefined`, `raw` is shown as plain text (e.g. unparseable model output). */
  value?: unknown
  /** Raw text, shown when there is no parsed value. */
  raw?: string
  /** Optional header: a title on the left and a badge slot (e.g. <StatusChip status="valid" />) on the right. */
  title?: ReactNode
  badge?: ReactNode
  /** Accessible name of the scrollable code region. */
  label?: string
  /** CSS max-height of the code block, e.g. 340. */
  maxHeight?: number | string
  className?: string
}

const C = {
  key: 'text-[hsl(var(--accent-foreground))]',
  string: 'text-[hsl(var(--success))]',
  number: 'text-[hsl(var(--warning))]',
  punct: 'text-[hsl(var(--muted-foreground))]',
  nil: 'italic text-[hsl(var(--muted-foreground))]',
}

function render(value: unknown, depth: number): ReactNode {
  const pad = '  '.repeat(depth)
  if (value === null || value === undefined) return <span className={C.nil}>null</span>
  if (typeof value === 'number') return <span className={C.number}>{String(value)}</span>
  if (typeof value === 'boolean') return <span className={C.number}>{String(value)}</span>
  if (typeof value === 'string') return <span className={C.string}>{JSON.stringify(value)}</span>
  if (Array.isArray(value)) {
    if (value.length === 0) return <span className={C.punct}>[]</span>
    return (
      <>
        <span className={C.punct}>[</span>
        {'\n'}
        {value.map((item, i) => (
          <Fragment key={i}>
            {pad}
            {'  '}
            {render(item, depth + 1)}
            {i < value.length - 1 ? <span className={C.punct}>,</span> : null}
            {'\n'}
          </Fragment>
        ))}
        {pad}
        <span className={C.punct}>]</span>
      </>
    )
  }
  if (typeof value === 'object') {
    const entries = Object.entries(value as Record<string, unknown>)
    if (entries.length === 0) return <span className={C.punct}>{'{}'}</span>
    return (
      <>
        <span className={C.punct}>{'{'}</span>
        {'\n'}
        {entries.map(([key, item], i) => (
          <Fragment key={key}>
            {pad}
            {'  '}
            <span className={C.key}>{JSON.stringify(key)}</span>
            <span className={C.punct}>:</span> {render(item, depth + 1)}
            {i < entries.length - 1 ? <span className={C.punct}>,</span> : null}
            {'\n'}
          </Fragment>
        ))}
        {pad}
        <span className={C.punct}>{'}'}</span>
      </>
    )
  }
  return <span>{String(value)}</span>
}

/**
 * Syntax-highlighted, read-only JSON (keys accent, strings success, numbers warning, null italic muted) in the
 * mono code block. The code region is focusable so keyboard users can scroll it.
 */
export function JsonViewer({ value, raw, title, badge, label = 'JSON', maxHeight, className }: JsonViewerProps) {
  const body = value === undefined ? (raw ?? '') : render(value, 0)
  return (
    <div className={cn('grid gap-2', className)}>
      {title || badge ? (
        <div className="flex items-center justify-between gap-3">
          <div className="min-w-0 text-sm font-medium">{title}</div>
          {badge}
        </div>
      ) : null}
      <pre
        tabIndex={0}
        role="region"
        aria-label={label}
        style={maxHeight !== undefined ? { maxHeight } : undefined}
        className={cn(
          'm-0 overflow-auto whitespace-pre rounded-[var(--radius)] border border-[hsl(var(--border))]',
          'bg-[hsl(var(--code-bg))] px-3.5 py-3 text-[12.5px] leading-[1.65] text-[hsl(var(--foreground))]',
          '[font-family:var(--font-mono)] tabular-nums',
          'focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[hsl(var(--ring))]',
        )}
      >
        <code>{body}</code>
      </pre>
    </div>
  )
}
