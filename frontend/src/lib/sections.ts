/** The five sections (FR-60), in sidebar order, with the page-head copy from the approved mockup. */
import { ChartColumn, Cpu, Database, ScanLine, Tag, type LucideIcon } from 'lucide-react'

export interface Section {
  key: 'datasets' | 'review' | 'playground' | 'train' | 'evaluate'
  path: string
  label: string
  /** Short label for the mobile tab bar. */
  short: string
  description: string
}

export const SECTIONS: readonly Section[] = [
  {
    key: 'datasets',
    path: '/datasets',
    label: 'Datasets',
    short: 'Datasets',
    description:
      'Document sets with their schema, splits and validation report. The test split is locked at creation and never used for training.',
  },
  {
    key: 'review',
    path: '/review',
    label: 'Label Review',
    short: 'Review',
    description:
      'Auto-label images with Claude, then verify every test row by hand. Low-confidence rows come first.',
  },
  {
    key: 'playground',
    path: '/playground',
    label: 'Playground',
    short: 'Playground',
    description: 'Drop a receipt, invoice or form and get schema-validated JSON.',
  },
  {
    key: 'train',
    path: '/train',
    label: 'Train',
    short: 'Train',
    description: 'Fine-tune a LoRA adapter on this Mac with MLX. Training runs in the background; you can leave this page.',
  },
  {
    key: 'evaluate',
    path: '/evaluate',
    label: 'Evaluate',
    short: 'Evaluate',
    description:
      'Score up to 3 models on the locked test split: per-field precision, recall and F1, valid JSON, latency and cost.',
  },
]

/** Section icons (mockup: db, tag, scan, cpu, chart). */
export const SECTION_ICONS: Record<Section['key'], LucideIcon> = {
  datasets: Database,
  review: Tag,
  playground: ScanLine,
  train: Cpu,
  evaluate: ChartColumn,
}
