import { FileArchive, X } from 'lucide-react'
import { useCallback, useState, type FormEvent } from 'react'
import { toast } from 'sonner'

import { Dropzone } from '@/components/Dropzone'
import { checkSchemaTemplate, JsonEditor, type SchemaCheck } from '@/components/JsonEditor'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Progress } from '@/components/ui/progress'
import { errorMessage } from '@/lib/api'

export interface ImportReport {
  total: number
  splits: Record<string, number>
  labeled: number
  unlabeled: number
  invalid_count: number
  invalid: { row?: number | null; image?: string | null; reason?: string | null; split?: string | null }[]
}

export interface UploadResult {
  dataset: { id: string; name: string; total: number; [key: string]: unknown }
  report: ImportReport
}

const EXPECTED = (
  <>
    Expected layout: <span className="font-mono">images/</span> with PNG, JPG or PDF files, and optionally{' '}
    <span className="font-mono">labels.jsonl</span> at the top level.
  </>
)

function formatSize(bytes: number): string {
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(1)} GB`
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`
  return `${Math.max(1, Math.round(bytes / 1024))} KB`
}

/** POST /api/datasets as multipart, reporting upload progress (fetch has no upload progress). */
function uploadZip(form: FormData, onProgress: (pct: number) => void): Promise<UploadResult> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', '/api/datasets')
    xhr.setRequestHeader('Accept', 'application/json')
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(Math.round((e.loaded / e.total) * 100))
    }
    xhr.onload = () => {
      let payload: unknown
      try {
        payload = JSON.parse(xhr.responseText)
      } catch {
        payload = xhr.responseText
      }
      if (xhr.status >= 200 && xhr.status < 300) resolve(payload as UploadResult)
      else reject(new Error(errorMessage(payload, `${xhr.status} ${xhr.statusText || 'Upload failed'}`)))
    }
    xhr.onerror = () => reject(new Error('Cannot reach the OCR Studio server. Is it running?'))
    xhr.send(form)
  })
}

type UploadDialogProps = {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** Called with the new dataset and its validation report after a successful import. */
  onImported: (result: UploadResult) => void
}

/** Upload a dataset: name, a zip (Dropzone) and an optional schema template, then import. */
export function UploadDialog({ open, onOpenChange, onImported }: UploadDialogProps) {
  const [name, setName] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [schema, setSchema] = useState('')
  const [check, setCheck] = useState<SchemaCheck>({ state: 'empty' })
  const [progress, setProgress] = useState<number | null>(null)
  const [error, setError] = useState<{ title: string; detail?: string } | null>(null)
  const uploading = progress !== null
  const onCheck = useCallback((c: SchemaCheck) => setCheck(c), [])

  function reset() {
    setName('')
    setFile(null)
    setSchema('')
    setProgress(null)
    setError(null)
  }

  function pick(next: File) {
    setFile(next)
    setError(null)
    if (!name.trim()) setName(next.name.replace(/\.zip$/i, ''))
  }

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (!file || !name.trim() || check.state === 'invalid') return
    const form = new FormData()
    form.append('name', name.trim())
    form.append('zip', file)
    if (checkSchemaTemplate(schema).state === 'valid') form.append('schema', schema)
    setProgress(0)
    setError(null)
    try {
      const result = await uploadZip(form, setProgress)
      const invalid = result.report.invalid_count
      toast.success('Dataset imported', {
        description: `${result.dataset.name} · ${result.report.total.toLocaleString()} rows · ${invalid} invalid`,
      })
      onImported(result)
      reset()
      onOpenChange(false)
    } catch (err) {
      const detail = err instanceof Error ? err.message : String(err)
      setError({ title: `${file.name} was not imported`, detail })
      setProgress(null)
      toast.error('Upload rejected', { description: detail })
    }
  }

  const blocked = !file || !name.trim() || check.state === 'invalid' || uploading

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (uploading) return
        if (!next) reset()
        onOpenChange(next)
      }}
    >
      <DialogContent className="max-w-[640px]">
        <form onSubmit={submit} noValidate>
          <DialogHeader>
            <DialogTitle>Upload a dataset</DialogTitle>
            <DialogDescription>
              Rows without a split are divided 80 / 10 / 10 with seed 42. A zip without labels.jsonl becomes an
              images-only set for auto-labelling.
            </DialogDescription>
          </DialogHeader>
          <DialogBody>
            <div className="grid gap-1.5">
              <Label htmlFor="upload-name">Name</Label>
              <Input
                id="upload-name"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="e.g. invoices-q3"
                maxLength={200}
                disabled={uploading}
                required
              />
            </div>
            {uploading && file ? (
              <div className="grid gap-2 rounded-lg border border-border bg-card p-3.5 shadow-card">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="flex items-center gap-2">
                    <FileArchive className="size-4 text-muted-foreground" aria-hidden="true" />
                    <b className="text-sm font-semibold">{file.name}</b>
                    <span className="text-sm text-muted-foreground">{formatSize(file.size)}</span>
                  </span>
                  <span className="text-sm text-muted-foreground tabular-nums">
                    {progress < 100 ? `Uploading ${progress}%` : 'Validating rows…'}
                  </span>
                </div>
                <Progress value={progress} aria-label={`Importing ${file.name}`} />
              </div>
            ) : (
              <Dropzone
                onFile={pick}
                accept={{ 'application/zip': ['.zip'], 'application/x-zip-compressed': ['.zip'] }}
                title={file ? `${file.name} · ${formatSize(file.size)}` : 'Drag a .zip here, or press Enter to choose'}
                hint={
                  file
                    ? 'Drop another zip or press Enter to replace it'
                    : 'images/ (PNG, JPG, PDF) + optional labels.jsonl · PDF pages become one row each'
                }
                label={file ? `Selected ${file.name}. Choose another zip` : 'Choose a zip file or drag one here'}
                dragTitle="Release to upload"
                expected={EXPECTED}
                error={error}
                footer={
                  file && !error ? (
                    <div className="flex justify-end">
                      <Button type="button" variant="quiet" size="sm" onClick={() => setFile(null)}>
                        <X className="size-3.5" aria-hidden="true" />
                        Remove {file.name}
                      </Button>
                    </div>
                  ) : null
                }
              />
            )}
            <JsonEditor
              label="Output schema"
              labelHint="(optional)"
              value={schema}
              onChange={setSchema}
              onCheck={onCheck}
              optional
            />
          </DialogBody>
          <DialogFooter>
            <Button type="button" variant="ghost" disabled={uploading} onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={blocked} loading={uploading}>
              {uploading ? 'Importing…' : 'Import dataset'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
