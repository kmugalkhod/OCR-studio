import { useEffect, useRef } from 'react'

import type { LogLine } from '@/lib/runs'
import { cn } from '@/lib/utils'

function time(ts: number | null): string {
  if (ts === null) return ''
  return new Date(ts * 1000).toLocaleTimeString('en-GB', { hour12: false })
}

/**
 * DESIGN.md → LogConsole: dark in both themes, role=log, monospace. It follows new lines unless the user has
 * scrolled up to read.
 */
export function LogConsole({ lines, title = 'Log', caption }: { lines: LogLine[]; title?: string; caption?: string }) {
  const ref = useRef<HTMLDivElement>(null)
  const stick = useRef(true)

  useEffect(() => {
    const el = ref.current
    if (el && stick.current) el.scrollTop = el.scrollHeight
  }, [lines.length])

  return (
    <div className="grid content-start gap-2">
      <div className="flex items-center justify-between gap-2">
        <h4 className="m-0 font-sans text-base font-semibold">{title}</h4>
        {caption && <span className="text-xs text-muted-foreground">{caption}</span>}
      </div>
      <div
        ref={ref}
        role="log"
        aria-live="off"
        aria-label="Training log"
        tabIndex={0}
        data-testid="log-console"
        onScroll={(e) => {
          const el = e.currentTarget
          stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24
        }}
        className="h-[180px] overflow-auto whitespace-pre-wrap rounded-md border border-[hsl(222_14%_18%)] bg-[hsl(222_22%_9%)] px-3.5 py-3 font-mono text-[12px] leading-[1.7] text-[hsl(220_14%_82%)]"
      >
        {lines.length === 0 ? (
          <div className="text-[hsl(220_10%_52%)]">Waiting for output…</div>
        ) : (
          lines.map((line, i) => (
            <div key={i}>
              {line.ts !== null && <span className="text-[hsl(220_10%_52%)]">{time(line.ts)} </span>}
              <span
                className={cn(
                  line.kind === 'warn' && 'text-[hsl(38_92%_66%)]',
                  line.kind === 'metric' && 'text-[hsl(228_92%_78%)]',
                )}
              >
                {line.text}
              </span>
            </div>
          ))
        )}
      </div>
    </div>
  )
}
