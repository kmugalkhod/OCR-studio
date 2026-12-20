import { ScanLine, Shield } from 'lucide-react'

import { HardwareBadge } from '@/components/HardwareBadge'
import { ThemeToggle } from '@/components/ThemeToggle'

/** 52px translucent bar: local-only context on the left (brand on phones), hardware badge and theme toggle. */
export function TopBar() {
  const host = typeof window === 'undefined' ? '127.0.0.1:8000' : window.location.host
  return (
    <header className="sticky top-0 z-[6] flex h-[52px] items-center gap-3 border-b border-border bg-card/[0.82] pl-3.5 pr-4 backdrop-blur-[8px] backdrop-saturate-[1.4] [grid-area:top]">
      <div className="hidden items-center gap-2 font-semibold tracking-[-0.01em] max-[700px]:flex">
        <span className="grid size-6 place-items-center rounded-[6px] bg-foreground text-background">
          <ScanLine className="size-[15px]" aria-hidden="true" />
        </span>
        <span className="sr-only">OCR Studio</span>
      </div>
      <span className="inline-flex items-center gap-2 text-sm text-muted-foreground max-[700px]:hidden">
        <Shield className="size-3.5" aria-hidden="true" />
        <b className="font-medium text-foreground">Local</b> · {host} · data stays on this Mac
      </span>
      <div className="flex-1" />
      <HardwareBadge />
      <ThemeToggle />
    </header>
  )
}
