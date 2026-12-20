import { Hand, ZoomIn, ZoomOut } from 'lucide-react'
import { useEffect, useRef, useState, type PointerEvent } from 'react'

import { cn } from '@/lib/utils'

const STEPS = [0.5, 0.75, 1, 1.1, 1.25, 1.5, 2, 3]

type ImageViewerProps = {
  src: string
  alt: string
  className?: string
}

/**
 * Document viewer: muted ground, the page with --shadow-lg, a floating zoom / pan toolbar and a zoom % pill.
 * With Pan on, drag (or use the arrow keys while the image has focus) to move the page.
 */
export function ImageViewer({ src, alt, className }: ImageViewerProps) {
  const [zoom, setZoom] = useState(1.1)
  const [pan, setPan] = useState(false)
  const [offset, setOffset] = useState({ x: 0, y: 0 })
  const drag = useRef<{ x: number; y: number; ox: number; oy: number } | null>(null)

  // A new document starts centred at the default zoom.
  useEffect(() => {
    setZoom(1.1)
    setOffset({ x: 0, y: 0 })
  }, [src])

  const step = (dir: 1 | -1) => {
    const i = STEPS.findIndex((s) => s >= zoom - 1e-6)
    const next = STEPS[Math.max(0, Math.min(STEPS.length - 1, (i < 0 ? STEPS.length - 1 : i) + dir))]
    setZoom(next)
  }

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (!pan) return
    e.currentTarget.setPointerCapture(e.pointerId)
    drag.current = { x: e.clientX, y: e.clientY, ox: offset.x, oy: offset.y }
  }
  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    if (!drag.current) return
    setOffset({ x: drag.current.ox + e.clientX - drag.current.x, y: drag.current.oy + e.clientY - drag.current.y })
  }
  const onPointerUp = () => {
    drag.current = null
  }

  const pct = Math.round(zoom * 100)
  return (
    <div
      className={cn(
        'relative grid min-h-[520px] place-items-center overflow-hidden bg-[linear-gradient(180deg,hsl(var(--card-head))_0%,hsl(var(--muted))_100%)] p-6',
        'max-[700px]:min-h-[300px]',
        pan && 'cursor-grab active:cursor-grabbing',
        className,
      )}
      role="group"
      aria-label={`Document image, zoom ${pct}%.${pan ? ' Drag to pan.' : ''}`}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerUp}
    >
      <div
        role="toolbar"
        aria-label="Image tools"
        className="absolute left-3 top-3 z-[1] flex gap-1 rounded-md border border-border bg-card p-[3px] shadow-hair"
      >
        {[
          { label: 'Zoom in', icon: ZoomIn, onClick: () => step(1), disabled: zoom >= STEPS[STEPS.length - 1] },
          { label: 'Zoom out', icon: ZoomOut, onClick: () => step(-1), disabled: zoom <= STEPS[0] },
        ].map(({ label, icon: Icon, onClick, disabled }) => (
          <button
            key={label}
            type="button"
            aria-label={label}
            onClick={onClick}
            disabled={disabled}
            className="grid size-7 place-items-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-40 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
          >
            <Icon className="size-[15px]" aria-hidden="true" />
          </button>
        ))}
        <button
          type="button"
          aria-label="Pan"
          aria-pressed={pan}
          onClick={() => setPan((p) => !p)}
          className={cn(
            'grid size-7 place-items-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring',
            pan && 'bg-accent text-accent-foreground',
          )}
        >
          <Hand className="size-[15px]" aria-hidden="true" />
        </button>
      </div>
      <img
        src={src}
        alt={alt}
        draggable={false}
        className="block w-[300px] max-w-[80%] select-none bg-card shadow-overlay transition-transform duration-[160ms] ease-out motion-reduce:transition-none max-[700px]:w-[200px]"
        style={{ transform: `translate(${offset.x}px, ${offset.y}px) scale(${zoom})` }}
      />
      <span className="absolute bottom-3 left-3 rounded-full border border-border bg-card px-2 py-[3px] text-xs text-muted-foreground tabular-nums" aria-hidden="true">
        {pct}%
      </span>
    </div>
  )
}
