import { Check, ChevronLeft, ChevronRight, Pencil, TriangleAlert } from 'lucide-react'
import { forwardRef, type ReactNode } from 'react'

import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

/* --------------------------------------------------------------------------------- flatten / rebuild */

export type Leaf = { path: string; value: unknown }

/** Leaf paths with list indexes (`menu[0].name`), the same paths the auto-label job flags. */
// eslint-disable-next-line react-refresh/only-export-components -- path helpers belong with the form
export function leaves(fields: unknown, prefix = ''): Leaf[] {
  if (Array.isArray(fields)) return fields.flatMap((item, i) => leaves(item, `${prefix}[${i}]`))
  if (fields && typeof fields === 'object') {
    return Object.entries(fields as Record<string, unknown>).flatMap(([k, v]) => leaves(v, prefix ? `${prefix}.${k}` : k))
  }
  return prefix ? [{ path: prefix, value: fields }] : []
}

/** Copy of `fields` with each edited leaf replaced; numbers stay numbers when the text still parses. */
// eslint-disable-next-line react-refresh/only-export-components -- path helpers belong with the form
export function applyEdits(fields: unknown, edits: Record<string, string>): unknown {
  const clone = structuredClone(fields) as Record<string, unknown>
  for (const [path, text] of Object.entries(edits)) {
    const keys = path.match(/[^.[\]]+/g) ?? []
    let node: Record<string, unknown> | unknown[] = clone
    for (let i = 0; i < keys.length - 1; i++) node = (node as Record<string, never>)[keys[i]]
    const last = keys[keys.length - 1]
    const before = (node as Record<string, unknown>)[last]
    let next: unknown = text.trim() === '' ? null : text
    if (typeof before === 'number' && text.trim() !== '' && !Number.isNaN(Number(text))) next = Number(text)
    ;(node as Record<string, unknown>)[last] = next
  }
  return clone
}

function display(value: unknown): string {
  return value === null || value === undefined ? '' : String(value)
}

/* --------------------------------------------------------------------------------- form */

type FieldFormProps = {
  /** Row image name, used in the form's accessible name. */
  name: string
  fields: unknown
  /** Claude's values when the row also has human or imported labels; shown in the reason of flagged fields. */
  claudeFields?: unknown
  lowConfidence: string[]
  editing: boolean
  edits: Record<string, string>
  onEdit: (path: string, value: string) => void
  onAccept: () => void
  onToggleEdit: () => void
  onNext: () => void
  onPrev: () => void
  busy?: boolean
  error?: ReactNode
}

function Kbd({ children, onPrimary = false }: { children: ReactNode; onPrimary?: boolean }) {
  return (
    <span
      className={cn(
        'rounded-[4px] border border-b-2 px-[5px] py-[3px] font-mono text-[11px] font-medium leading-none',
        onPrimary ? 'border-primary-foreground/30 bg-primary-foreground/15 text-inherit' : 'border-border bg-card text-foreground',
      )}
    >
      {children}
    </span>
  )
}

/**
 * Editable fields of the current row. Flagged (low-confidence) fields get the --flag wash, a warning inset
 * ring and a written "Pass 1 · Pass 2" reason, so color is never the only signal. Inputs are read-only until
 * Edit (E) is on; Enter accepts (or saves the edit).
 */
export const FieldForm = forwardRef<HTMLFormElement, FieldFormProps>(function FieldForm(
  { name, fields, claudeFields, lowConfidence, editing, edits, onEdit, onAccept, onToggleEdit, onNext, onPrev, busy, error },
  ref,
) {
  const flagged = new Set(lowConfidence)
  const claude = claudeFields === undefined ? null : new Map(leaves(claudeFields).map((l) => [l.path, l.value]))
  return (
    <form
      ref={ref}
      aria-label={`Fields for ${name}`}
      className="grid content-start gap-1.5 px-5 py-[18px] max-[700px]:p-3.5"
      onSubmit={(e) => {
        e.preventDefault()
        onAccept()
      }}
    >
      {leaves(fields).map(({ path, value }) => {
        const id = `field-${path.replace(/[^\w-]/g, '_')}`
        const isFlagged = flagged.has(path)
        return (
          <div
            key={path}
            data-flagged={isFlagged || undefined}
            className={cn(
              '-mx-2 grid gap-[5px] rounded-md px-2 py-1.5',
              isFlagged && 'bg-flag shadow-[inset_0_0_0_1px_hsl(var(--warning)/.45)]',
            )}
          >
            <label htmlFor={id} className="font-mono text-xs font-medium text-muted-foreground">
              {path}
              {isFlagged ? <span className="sr-only"> (low confidence)</span> : null}
            </label>
            <input
              id={id}
              value={path in edits ? edits[path] : display(value)}
              readOnly={!editing}
              onChange={(e) => onEdit(path, e.target.value)}
              aria-describedby={isFlagged ? `${id}-why` : undefined}
              className={cn(
                'h-[34px] w-full rounded-md border border-input bg-card px-3 text-base text-foreground shadow-control transition-[border-color,box-shadow]',
                'focus-visible:border-ring focus-visible:outline-none focus-visible:shadow-[0_0_0_3px_hsl(var(--ring)/.18)]',
                !editing && 'read-only:bg-card/70',
              )}
            />
            {isFlagged ? (
              <div id={`${id}-why`} className="-mt-1 flex items-center gap-1.5 text-xs text-warning">
                <TriangleAlert className="size-[13px] shrink-0" aria-hidden="true" />
                <span>
                  {claude
                    ? `Label: ${display(value) || 'empty'} · Claude: ${display(claude.get(path)) || 'empty'}`
                    : 'Pass 1 and pass 2 disagreed on this value: check it against the image'}
                </span>
              </div>
            ) : null}
          </div>
        )
      })}
      {error ? (
        <div role="alert" className="flex items-start gap-1.5 text-xs text-danger">
          <TriangleAlert className="mt-px size-3.5 shrink-0" aria-hidden="true" />
          <span>{error}</span>
        </div>
      ) : null}
      <div className="mt-1.5 flex flex-wrap items-center gap-2">
        <Button type="submit" loading={busy}>
          {busy ? (
            'Saving…'
          ) : (
            <>
              <Check className="size-[15px]" aria-hidden="true" />
              {editing ? 'Save and accept' : 'Accept'}
              <Kbd onPrimary>Enter</Kbd>
            </>
          )}
        </Button>
        <Button type="button" variant="outline" onClick={onToggleEdit} aria-pressed={editing}>
          <Pencil className="size-3.5" aria-hidden="true" />
          {editing ? 'Stop editing' : 'Edit'}
          <Kbd>{editing ? 'Esc' : 'E'}</Kbd>
        </Button>
        <Button type="button" variant="ghost" onClick={onNext}>
          Skip
          <Kbd>→</Kbd>
        </Button>
      </div>
      <div className="mt-1 hidden gap-2 max-[700px]:flex">
        <Button type="button" variant="outline" size="sm" onClick={onPrev}>
          <ChevronLeft className="size-3.5" aria-hidden="true" />
          Prev
        </Button>
        <Button type="button" variant="outline" size="sm" onClick={onNext}>
          Next
          <ChevronRight className="size-3.5" aria-hidden="true" />
        </Button>
      </div>
    </form>
  )
})
