import { CircleCheck, CircleX, Info, Loader2, TriangleAlert } from 'lucide-react'
import { Toaster as Sonner } from 'sonner'

import { useTheme } from '@/lib/theme'

type ToasterProps = React.ComponentProps<typeof Sonner>

/* DESIGN.md → Toast: bottom right (above the tab bar on phones), icon + title + one-line detail, popover surface,
   radius-lg, --shadow-lg, 200ms rise. Sonner announces toasts in a polite live region. */
function Toaster(props: ToasterProps) {
  const [theme] = useTheme()
  return (
    <Sonner
      theme={theme}
      position="bottom-right"
      closeButton
      className="ocr-toaster"
      icons={{
        success: <CircleCheck className="size-[18px] text-success" aria-hidden="true" />,
        error: <CircleX className="size-[18px] text-danger" aria-hidden="true" />,
        info: <Info className="size-[18px] text-info" aria-hidden="true" />,
        warning: <TriangleAlert className="size-[18px] text-warning" aria-hidden="true" />,
        loading: <Loader2 className="size-[18px] animate-spin text-muted-foreground" aria-hidden="true" />,
      }}
      toastOptions={{
        unstyled: true,
        classNames: {
          toast:
            'group pointer-events-auto grid w-[340px] max-w-[calc(100vw-24px)] grid-cols-[auto_1fr_auto] items-start gap-2.5 rounded-lg border border-border bg-popover px-3.5 py-3 font-sans text-sm text-popover-foreground shadow-overlay',
          icon: 'mt-px',
          content: 'grid gap-0.5',
          title: 'font-semibold leading-snug',
          description: 'text-xs text-muted-foreground',
          actionButton:
            'h-7 rounded-md bg-primary px-2.5 text-sm font-medium text-primary-foreground hover:bg-primary/90',
          cancelButton: 'h-7 rounded-md px-2.5 text-sm font-medium text-foreground hover:bg-muted',
          closeButton:
            'order-last col-start-3 row-start-1 grid size-6 place-items-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground [&_svg]:size-3.5',
        },
      }}
      {...props}
    />
  )
}

export { Toaster }
