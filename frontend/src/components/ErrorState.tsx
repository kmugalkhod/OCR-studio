import { Check, Copy, RefreshCw, WifiOff, type LucideIcon } from 'lucide-react'
import { useState, type ReactNode } from 'react'

import { cn } from '@/lib/utils'

type ErrorStateProps = {
  /** Names the problem, e.g. "Could not load datasets". */
  title: string
  /** Names the cause and the recovery, in one or two sentences. */
  description?: ReactNode
  /** Called by the Retry button. Omit to hide it. */
  onRetry?: () => void
  /** Retry button text, e.g. "Retry Claude". */
  retryLabel?: string
  /** Shows the button as busy while a retry is in flight. */
  retrying?: boolean
  /** Technical details copied by "Copy error details" (status, URL, server message). Omit to hide the button. */
  details?: string
  /** Icon in the danger tile; defaults to a disconnected-network glyph. */
  icon?: LucideIcon
  className?: string
}

const BUTTON =
  'inline-flex h-[34px] items-center justify-center gap-[7px] whitespace-nowrap rounded-[var(--radius)] border ' +
  'border-transparent px-[13px] text-sm font-medium transition-[background,border-color,box-shadow] duration-[160ms] ' +
  'focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[hsl(var(--ring))] ' +
  'disabled:cursor-not-allowed disabled:opacity-50'

/** Error state (role=alert): danger icon tile, title, cause + recovery, Retry and "Copy error details". */
export function ErrorState({
  title,
  description,
  onRetry,
  retryLabel = 'Retry',
  retrying = false,
  details,
  icon: Icon = WifiOff,
  className,
}: ErrorStateProps) {
  const [copied, setCopied] = useState(false)

  async function copy() {
    if (!details) return
    try {
      await navigator.clipboard.writeText(details)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 2000)
    } catch {
      setCopied(false)
    }
  }

  return (
    <div role="alert" className={cn('grid justify-items-center gap-2.5 px-6 py-14 text-center', className)}>
      <div className="grid h-11 w-11 place-items-center rounded-[10px] bg-[hsl(var(--danger-soft))] text-[hsl(var(--danger))]">
        <Icon aria-hidden="true" className="h-5 w-5" />
      </div>
      <h3 className="text-[1.375rem] font-bold tracking-[-0.02em] [font-family:var(--font-display)] [font-stretch:110%]">
        {title}
      </h3>
      {description ? (
        <p className="m-0 max-w-[52ch] text-sm text-[hsl(var(--muted-foreground))]">{description}</p>
      ) : null}
      {onRetry || details ? (
        <div className="flex flex-wrap items-center justify-center gap-2">
          {onRetry ? (
            <button
              type="button"
              onClick={onRetry}
              disabled={retrying}
              className={cn(
                BUTTON,
                'bg-[hsl(var(--primary))] text-[hsl(var(--primary-foreground))] shadow-[var(--shadow-sm)]',
                'hover:bg-[hsl(var(--primary)/0.9)]',
              )}
            >
              <RefreshCw aria-hidden="true" className={cn('h-[15px] w-[15px]', retrying && 'motion-safe:animate-spin')} />
              {retrying ? 'Retrying…' : retryLabel}
            </button>
          ) : null}
          {details ? (
            <button
              type="button"
              onClick={copy}
              className={cn(BUTTON, 'bg-transparent text-[hsl(var(--foreground))] hover:bg-[hsl(var(--muted))]')}
            >
              {copied ? (
                <Check aria-hidden="true" className="h-[15px] w-[15px]" />
              ) : (
                <Copy aria-hidden="true" className="h-[15px] w-[15px]" />
              )}
              {copied ? 'Copied' : 'Copy error details'}
            </button>
          ) : null}
        </div>
      ) : null}
      <span className="sr-only" aria-live="polite">
        {copied ? 'Error details copied to the clipboard' : ''}
      </span>
    </div>
  )
}
