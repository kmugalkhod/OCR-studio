import { json } from '@codemirror/lang-json'
import { HighlightStyle, syntaxHighlighting } from '@codemirror/language'
import { EditorView } from '@codemirror/view'
import { tags } from '@lezer/highlight'
import CodeMirror from '@uiw/react-codemirror'
import { Check, TriangleAlert } from 'lucide-react'
import { useEffect, useId, useMemo } from 'react'

import { cn } from '@/lib/utils'

/* ------------------------------------------------------------------ validation (mirrors core/schema.py) */

const LEAF_TYPES = ['text', 'number', 'date'] as const
const KEY_RE = /^[A-Za-z0-9_][A-Za-z0-9_ -]{0,63}$/

export type SchemaCheck =
  | { state: 'empty' }
  | { state: 'valid'; template: Record<string, unknown>; fields: number; listItems: number }
  | { state: 'invalid'; message: string; line?: number }

function lineAt(text: string, index: number): number {
  return text.slice(0, Math.max(0, index)).split('\n').length
}

/** Line of the first `"key"` occurrence, to point an error at the field that caused it. */
function lineOfKey(text: string, key: string): number | undefined {
  const at = text.indexOf(JSON.stringify(key))
  return at >= 0 ? lineAt(text, at) : undefined
}

function parseError(text: string, err: unknown): { message: string; line?: number } {
  const trailing = /,(\s*)([}\]])/.exec(text)
  if (trailing) {
    return {
      line: lineAt(text, trailing.index + 1 + trailing[1].length),
      message: `trailing comma before ${trailing[2]}. Remove it to save.`,
    }
  }
  const msg = err instanceof Error ? err.message : String(err)
  const lineCol = /line (\d+)/.exec(msg)
  const pos = /position (\d+)/.exec(msg)
  const line = lineCol ? Number(lineCol[1]) : pos ? lineAt(text, Number(pos[1])) : undefined
  const clean = msg.replace(/^JSON\.parse: /, '').replace(/ in JSON at position \d+.*$/, '')
  return { line, message: `not valid JSON (${clean.charAt(0).toLowerCase()}${clean.slice(1)}).` }
}

/** Check a schema template the way the server does: leaves are text/number/date, a list holds one object. */
// eslint-disable-next-line react-refresh/only-export-components -- the validator belongs with its editor
export function checkSchemaTemplate(text: string): SchemaCheck {
  if (!text.trim()) return { state: 'empty' }
  let value: unknown
  try {
    value = JSON.parse(text)
  } catch (err) {
    return { state: 'invalid', ...parseError(text, err) }
  }
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    return { state: 'invalid', line: 1, message: 'the schema must be a JSON object of fields.' }
  }
  const template = value as Record<string, unknown>
  if (Object.keys(template).length === 0) return { state: 'invalid', line: 1, message: 'the schema has no fields.' }
  let fields = 0
  let listItems = 0

  function walk(obj: Record<string, unknown>, prefix: string, inList: boolean): SchemaCheck | null {
    for (const [key, v] of Object.entries(obj)) {
      const path = `${prefix}${key}`
      const line = lineOfKey(text, key)
      if (!KEY_RE.test(key)) {
        return { state: 'invalid', line, message: `field name "${path}" may only use letters, digits, _, - or spaces.` }
      }
      if (typeof v === 'string') {
        if (!(LEAF_TYPES as readonly string[]).includes(v)) {
          return { state: 'invalid', line, message: `unknown type "${v}" for ${path}. Use text, number or date.` }
        }
        fields += 1
        if (inList) listItems += 1
      } else if (Array.isArray(v)) {
        if (inList) return { state: 'invalid', line, message: `${path}: lists inside list items are not supported.` }
        const item = v[0]
        if (v.length !== 1 || !item || typeof item !== 'object' || Array.isArray(item) || !Object.keys(item).length) {
          return { state: 'invalid', line, message: `${path}: a list field holds exactly one object describing an item.` }
        }
        const nested = walk(item as Record<string, unknown>, `${path}[].`, true)
        if (nested) return nested
      } else if (v && typeof v === 'object') {
        if (!Object.keys(v).length) return { state: 'invalid', line, message: `${path}: an object needs at least one field.` }
        const nested = walk(v as Record<string, unknown>, `${path}.`, inList)
        if (nested) return nested
      } else {
        return { state: 'invalid', line, message: `${path}: expected a type name, an object or a one-object list.` }
      }
    }
    return null
  }

  return walk(template, '', false) ?? { state: 'valid', template, fields, listItems }
}

/* ------------------------------------------------------------------ editor */

const editorTheme = EditorView.theme({
  '&': {
    backgroundColor: 'hsl(var(--card))',
    color: 'hsl(var(--foreground))',
    fontSize: '12.5px',
    borderRadius: 'var(--radius)',
  },
  '.cm-scroller': { fontFamily: 'var(--font-mono)', lineHeight: '1.6' },
  '.cm-content': { padding: '10px 0', caretColor: 'hsl(var(--foreground))' },
  '.cm-gutters': {
    backgroundColor: 'hsl(var(--card-head))',
    color: 'hsl(var(--muted-foreground))',
    borderRight: '1px solid hsl(var(--border))',
  },
  '.cm-activeLineGutter, .cm-activeLine': { backgroundColor: 'transparent' },
  '&.cm-focused': { outline: 'none' },
  '.cm-cursor': { borderLeftColor: 'hsl(var(--foreground))' },
  '.cm-selectionBackground, &.cm-focused .cm-selectionBackground, ::selection': {
    backgroundColor: 'hsl(var(--accent)) !important',
  },
})

/* Same colors as JsonViewer: keys accent-foreground, strings success, numbers warning, null muted italic. */
const highlight = HighlightStyle.define([
  { tag: tags.propertyName, color: 'hsl(var(--accent-foreground))' },
  { tag: tags.string, color: 'hsl(var(--success))' },
  { tag: [tags.number, tags.bool], color: 'hsl(var(--warning))' },
  { tag: tags.null, color: 'hsl(var(--muted-foreground))', fontStyle: 'italic' },
  { tag: [tags.punctuation, tags.brace, tags.squareBracket, tags.separator], color: 'hsl(var(--muted-foreground))' },
])

type JsonEditorProps = {
  value: string
  onChange: (value: string) => void
  /** Visible label text. */
  label: string
  /** Shown next to the label, e.g. "(optional)". */
  labelHint?: string
  /** Right-aligned helper above the editor. */
  helper?: string
  /** When true an empty editor is fine (no message). */
  optional?: boolean
  /** Reports the current check to the parent (e.g. to disable Save while invalid). */
  onCheck?: (check: SchemaCheck) => void
  minHeight?: string
  className?: string
}

/**
 * CodeMirror JSON editor for schema templates. Validates on every keystroke and shows either an inline error
 * with the line number and the fix, or a green "Valid schema · N fields (M list items)".
 */
export function JsonEditor({
  value,
  onChange,
  label,
  labelHint,
  helper = 'Types: text, number, date · lists of objects become list items',
  optional = false,
  onCheck,
  minHeight = '140px',
  className,
}: JsonEditorProps) {
  const id = useId()
  const check = useMemo(() => checkSchemaTemplate(value), [value])
  useEffect(() => onCheck?.(check), [check, onCheck])
  const invalid = check.state === 'invalid' || (check.state === 'empty' && !optional)
  const extensions = useMemo(() => [json(), syntaxHighlighting(highlight), EditorView.lineWrapping], [])

  return (
    <div className={cn('grid gap-1.5', className)}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <label id={`${id}-label`} htmlFor={`${id}-input`} className="text-sm font-medium">
          {label} {labelHint ? <span className="font-normal text-muted-foreground">{labelHint}</span> : null}
        </label>
        {helper ? <span className="text-xs text-muted-foreground">{helper}</span> : null}
      </div>
      <div
        className={cn(
          'overflow-hidden rounded-md border bg-card shadow-control transition-[border-color,box-shadow]',
          'focus-within:border-ring focus-within:shadow-[0_0_0_3px_hsl(var(--ring)/.18)]',
          check.state === 'invalid'
            ? 'border-danger shadow-[0_0_0_3px_hsl(var(--danger)/.15)] focus-within:border-danger'
            : 'border-input',
        )}
      >
        <CodeMirror
          id={`${id}-input`}
          value={value}
          onChange={onChange}
          theme={editorTheme}
          extensions={extensions}
          minHeight={minHeight}
          basicSetup={{
            lineNumbers: true,
            foldGutter: false,
            highlightActiveLine: false,
            highlightActiveLineGutter: false,
            autocompletion: false,
            searchKeymap: false,
          }}
          aria-labelledby={`${id}-label`}
          aria-invalid={check.state === 'invalid' || undefined}
          aria-describedby={`${id}-status`}
        />
      </div>
      <div id={`${id}-status`} aria-live="polite">
        {check.state === 'invalid' ? (
          <div role="alert" className="flex items-start gap-1.5 text-xs text-danger">
            <TriangleAlert className="mt-px size-3.5 shrink-0" aria-hidden="true" />
            <span>
              {check.line ? `Line ${check.line}: ` : ''}
              {check.message}
            </span>
          </div>
        ) : check.state === 'valid' ? (
          <div className="flex items-center gap-1.5 text-xs text-success">
            <Check className="size-3.5 shrink-0" aria-hidden="true" />
            Valid schema · {check.fields} field{check.fields === 1 ? '' : 's'}
            {check.listItems ? ` (${check.listItems} list item${check.listItems === 1 ? '' : 's'})` : ''}
          </div>
        ) : invalid ? (
          <div className="text-xs text-danger">Enter a schema template to save.</div>
        ) : (
          <div className="text-xs text-muted-foreground">Leave empty to infer the schema from labels.jsonl.</div>
        )}
      </div>
    </div>
  )
}
