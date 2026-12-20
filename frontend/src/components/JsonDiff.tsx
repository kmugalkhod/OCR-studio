import { cn } from '@/lib/utils'

type Json = unknown

/** Flatten a document to path → values, dropping list indexes (menu[2].name → menu.name), like the metrics. */
function flatten(value: Json, prefix = '', out: Map<string, string[]> = new Map()): Map<string, string[]> {
  if (Array.isArray(value)) {
    for (const item of value) flatten(item, prefix, out)
  } else if (value && typeof value === 'object') {
    for (const [key, item] of Object.entries(value as Record<string, Json>)) flatten(item, prefix ? `${prefix}.${key}` : key, out)
  } else if (prefix) {
    const list = out.get(prefix) ?? []
    list.push(JSON.stringify(value ?? null))
    out.set(prefix, list)
  }
  return out
}

function show(values: string[] | undefined): string {
  if (!values || values.length === 0) return 'null'
  return values.length === 1 ? values[0] : `[${values.join(', ')}]`
}

export interface DiffLine {
  kind: 'gold' | 'pred' | 'same'
  path: string
  value: string
}

/** Lines of a gold-vs-prediction diff: every differing field as a gold + pred pair, then up to `maxSame` matches. */
// eslint-disable-next-line react-refresh/only-export-components -- the diff logic is tested with its view
export function diffLines(gold: Json, pred: Json, maxSame = 2): DiffLine[] {
  const g = flatten(gold)
  const p = pred === null || pred === undefined ? new Map<string, string[]>() : flatten(pred)
  const paths = [...new Set([...g.keys(), ...p.keys()])]
  const changed: DiffLine[] = []
  const same: DiffLine[] = []
  for (const path of paths) {
    const a = [...(g.get(path) ?? [])].sort()
    const b = [...(p.get(path) ?? [])].sort()
    if (a.length === b.length && a.every((v, i) => v === b[i])) {
      same.push({ kind: 'same', path, value: show(g.get(path)) })
    } else {
      changed.push({ kind: 'gold', path, value: show(g.get(path)) }, { kind: 'pred', path, value: show(p.get(path)) })
    }
  }
  return [...changed, ...same.slice(0, maxSame)]
}

type JsonDiffProps = {
  gold: Json
  pred: Json
  /** Raw model output, shown when the prediction was not valid JSON. */
  raw?: string
  maxSame?: number
  className?: string
}

/**
 * Gold vs prediction, field by field: a gold row on danger-soft and a pred row on success-soft for every field
 * that differs, plus a few matching fields, each with a text tag (gold / pred / same) so color is never needed.
 */
export function JsonDiff({ gold, pred, raw, maxSame = 2, className }: JsonDiffProps) {
  const invalid = pred === null || pred === undefined
  const lines = invalid ? [] : diffLines(gold, pred, maxSame)
  return (
    <pre
      tabIndex={0}
      role="region"
      aria-label="Gold versus prediction"
      className={cn(
        'm-0 overflow-auto whitespace-pre rounded-md border border-border bg-code px-3.5 py-2 font-mono text-[11.5px] leading-[1.65] text-foreground',
        'focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring',
        className,
      )}
    >
      {invalid ? (
        <>
          <span className="-mx-3.5 block bg-danger-soft px-3.5">
            <span className="inline-block w-[38px] select-none text-muted-foreground">pred</span>Invalid JSON
          </span>
          {raw ? <span className="block text-muted-foreground">{raw.length > 240 ? `${raw.slice(0, 240)}…` : raw}</span> : null}
        </>
      ) : lines.length === 0 ? (
        <span className="text-muted-foreground">No fields to compare.</span>
      ) : (
        lines.map((line, i) => (
          <span
            key={`${line.kind}-${line.path}-${i}`}
            className={cn(
              'block',
              line.kind === 'gold' && '-mx-3.5 bg-danger-soft px-3.5',
              line.kind === 'pred' && '-mx-3.5 bg-success-soft px-3.5',
            )}
          >
            <span className="inline-block w-[38px] select-none text-muted-foreground">{line.kind}</span>
            &quot;{line.path}&quot;: {line.value}
          </span>
        ))
      )}
    </pre>
  )
}
