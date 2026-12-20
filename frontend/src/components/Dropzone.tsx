import { CircleX, TriangleAlert, Upload } from 'lucide-react'
import { useId, useState, type ReactNode } from 'react'
import { useDropzone, type Accept, type FileRejection } from 'react-dropzone'

import { cn } from '@/lib/utils'

type DropzoneProps = {
  /** Called with the accepted file. */
  onFile: (file: File) => void
  /** MIME types / extensions, react-dropzone style, e.g. { 'application/zip': ['.zip'] }. */
  accept?: Accept
  /** Bytes. */
  maxSize?: number
  /** Idle title, e.g. "Drag a .zip here, or press Enter to choose". */
  title?: string
  /** Idle hint, e.g. "images/ (PNG, JPG, PDF) + optional labels.jsonl · up to 2 GB". */
  hint?: ReactNode
  /** Accessible name of the zone, e.g. "Choose a zip file or drag one here". */
  label?: string
  /** Rejection banner text that names the expected input, e.g. the expected zip layout. */
  expected?: ReactNode
  /** An error from the caller (e.g. the server rejected the upload). Shows the rejected state. */
  error?: { title: string; detail?: ReactNode } | null
  /** Short file description shown while dragging, e.g. "Release to upload". */
  dragTitle?: string
  disabled?: boolean
  /** Extra classes for the zone, e.g. a min-height. */
  className?: string
  /** Rendered below the zone (keep interactive controls out of the zone itself). */
  footer?: ReactNode
}

function describe(rejection: FileRejection, maxSize?: number): string {
  const code = rejection.errors[0]?.code
  if (code === 'file-too-large' && maxSize) return `${rejection.file.name} is larger than ${formatBytes(maxSize)}.`
  if (code === 'file-invalid-type') return `${rejection.file.name} is not a supported file type.`
  if (code === 'too-many-files') return 'Drop one file at a time.'
  return rejection.errors[0]?.message ?? `${rejection.file.name} was not accepted.`
}

function formatBytes(n: number): string {
  if (n >= 1024 ** 3) return `${(n / 1024 ** 3).toFixed(n % 1024 ** 3 ? 1 : 0)} GB`
  if (n >= 1024 ** 2) return `${Math.round(n / 1024 ** 2)} MB`
  return `${Math.round(n / 1024)} KB`
}

/**
 * File drop zone (react-dropzone). Dashed at rest, solid cobalt on the accent wash while dragging, a focus ring
 * for keyboard users (role=button: Enter or Space opens the picker), and a red border plus a danger banner that
 * names the expected input when a file is rejected.
 */
export function Dropzone({
  onFile,
  accept,
  maxSize,
  title = 'Drag a file here, or press Enter to choose',
  hint,
  label,
  expected,
  error,
  dragTitle = 'Release to upload',
  disabled = false,
  className,
  footer,
}: DropzoneProps) {
  const errorId = useId()
  const [rejection, setRejection] = useState<{ title: string; detail?: ReactNode } | null>(null)
  const { getRootProps, getInputProps, isDragActive, isDragReject } = useDropzone({
    accept,
    maxSize,
    multiple: false,
    disabled,
    onDrop: (accepted, rejected) => {
      if (rejected.length > 0) {
        setRejection({ title: describe(rejected[0], maxSize), detail: expected })
        return
      }
      setRejection(null)
      if (accepted[0]) onFile(accepted[0])
    },
  })
  const shown = error ?? rejection
  const rejected = Boolean(shown) || isDragReject

  return (
    <div className="grid gap-3">
      <div
        {...getRootProps({
          role: 'button',
          'aria-label': label ?? title,
          'aria-disabled': disabled || undefined,
          'aria-describedby': shown ? errorId : undefined,
          className: cn(
            'grid cursor-pointer justify-items-center gap-2 rounded-[var(--radius-lg)] border-[1.5px] border-dashed px-5 py-7 text-center',
            'border-[hsl(var(--input))] bg-[linear-gradient(180deg,hsl(var(--card))_0%,hsl(var(--card-head))_100%)]',
            'transition-[border-color,background] duration-[160ms] motion-reduce:transition-none',
            'hover:border-[hsl(var(--foreground)/0.4)]',
            'focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[hsl(var(--ring))]',
            isDragActive && !isDragReject && 'border-solid border-[hsl(var(--primary))] bg-[hsl(var(--accent))] hover:border-[hsl(var(--primary))]',
            rejected && 'border-[hsl(var(--danger))] hover:border-[hsl(var(--danger))]',
            disabled && 'cursor-not-allowed opacity-50',
            className,
          ),
        })}
      >
        <input {...getInputProps()} />
        <span
          className={cn(
            'grid h-10 w-10 place-items-center rounded-[10px] border',
            rejected
              ? 'border-[hsl(var(--danger)/0.35)] bg-[hsl(var(--danger-soft))] text-[hsl(var(--danger))]'
              : 'border-[hsl(var(--primary)/0.2)] bg-[hsl(var(--accent))] text-[hsl(var(--accent-foreground))]',
            isDragActive && !isDragReject && 'border-[hsl(var(--primary)/0.4)] text-[hsl(var(--primary))]',
          )}
        >
          {rejected ? (
            <TriangleAlert aria-hidden="true" className="h-5 w-5" />
          ) : (
            <Upload aria-hidden="true" className="h-5 w-5" />
          )}
        </span>
        <b className="text-sm font-semibold">
          {isDragActive ? (isDragReject ? 'This file type is not supported' : dragTitle) : shown ? shown.title : title}
        </b>
        {hint && !isDragActive ? (
          <span className="text-xs text-[hsl(var(--muted-foreground))]">
            {shown ? 'Drop another file or press Enter to choose' : hint}
          </span>
        ) : null}
      </div>
      {shown ? (
        <div
          id={errorId}
          role="alert"
          className="grid grid-cols-[auto_1fr] items-start gap-3 rounded-[var(--radius-lg)] border border-[hsl(var(--danger)/0.35)] bg-[hsl(var(--danger-soft))] px-4 py-3.5 text-[hsl(var(--foreground))]"
        >
          <CircleX aria-hidden="true" className="mt-0.5 h-[18px] w-[18px] text-[hsl(var(--danger))]" />
          <div>
            <h4 className="mb-0.5 text-sm font-semibold">{shown.title}</h4>
            {shown.detail ? <p className="m-0 text-[0.8125rem]">{shown.detail}</p> : null}
          </div>
        </div>
      ) : null}
      {footer}
    </div>
  )
}
