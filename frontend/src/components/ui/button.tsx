import * as React from 'react'
import { Slot } from '@radix-ui/react-slot'
import { cva, type VariantProps } from 'class-variance-authority'
import { Loader2 } from 'lucide-react'

import { cn } from '@/lib/utils'

/* DESIGN.md → Button: primary, outline, ghost, danger; sm and icon sizes; hover, focus ring, disabled, loading. */
const buttonVariants = cva(
  'inline-flex items-center justify-center gap-[7px] whitespace-nowrap rounded-md border border-transparent font-sans font-medium leading-none transition-[background-color,border-color,box-shadow,color] duration-[160ms] ease-out focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:cursor-not-allowed disabled:opacity-50 disabled:shadow-none aria-disabled:cursor-not-allowed aria-disabled:opacity-50 [&_svg]:shrink-0',
  {
    variants: {
      variant: {
        primary: 'bg-primary text-primary-foreground shadow-primary hover:bg-primary/90',
        outline: 'border-input bg-card text-foreground shadow-control hover:bg-muted',
        ghost: 'bg-transparent text-foreground hover:bg-muted',
        danger: 'border-danger/45 bg-card text-danger hover:bg-danger-soft',
        quiet: 'bg-transparent text-muted-foreground hover:bg-muted hover:text-foreground',
      },
      size: {
        default: 'h-[34px] px-[13px] text-base',
        sm: 'h-7 px-2.5 text-sm',
        icon: 'h-8 w-8 p-0 text-base',
      },
    },
    defaultVariants: { variant: 'primary', size: 'default' },
  },
)

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {
  asChild?: boolean
  /** Shows a spinner, disables the button and sets aria-busy. Pass a gerund label ("Importing") as children. */
  loading?: boolean
}

const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, asChild = false, loading = false, disabled, children, ...props }, ref) => {
    const Comp = asChild ? Slot : 'button'
    return (
      <Comp
        ref={ref}
        className={cn(buttonVariants({ variant, size }), className)}
        disabled={asChild ? undefined : disabled || loading}
        aria-busy={loading || undefined}
        {...props}
      >
        {loading && !asChild ? (
          <>
            <Loader2 className="size-[15px] animate-spin" aria-hidden="true" />
            {children}
          </>
        ) : (
          children
        )}
      </Comp>
    )
  },
)
Button.displayName = 'Button'

// eslint-disable-next-line react-refresh/only-export-components -- shadcn convention: variants are shared
export { Button, buttonVariants }
