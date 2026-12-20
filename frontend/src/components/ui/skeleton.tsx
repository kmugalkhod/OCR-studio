import type { HTMLAttributes } from 'react'

import { cn } from '@/lib/utils'
import './skeleton.css'

/** Shimmer placeholder block. Size it like the content it stands for; mark the container `aria-busy`. */
export function Skeleton({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div aria-hidden="true" className={cn('ocr-skeleton rounded-[6px]', className)} {...props} />
}
