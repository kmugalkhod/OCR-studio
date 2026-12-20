import * as React from 'react'

import { cn } from '@/lib/utils'

/* DESIGN.md / mockup .input: 34px, input border, focus = ring border + 3px ring wash, error via aria-invalid. */
const Input = React.forwardRef<HTMLInputElement, React.ComponentProps<'input'>>(({ className, type, ...props }, ref) => (
  <input
    ref={ref}
    type={type}
    className={cn(
      'flex h-[34px] w-full rounded-md border border-input bg-card px-2.5 font-sans text-base text-foreground transition-[border-color,box-shadow] duration-[160ms] ease-out placeholder:text-muted-foreground hover:border-foreground/35 focus:border-ring focus:shadow-[0_0_0_3px_hsl(var(--ring)/0.22)] focus:outline-none focus-visible:outline-none disabled:cursor-not-allowed disabled:bg-muted disabled:text-muted-foreground aria-[invalid=true]:border-danger aria-[invalid=true]:shadow-[0_0_0_3px_hsl(var(--danger)/0.15)] file:border-0 file:bg-transparent file:text-sm file:font-medium',
      className,
    )}
    {...props}
  />
))
Input.displayName = 'Input'

export { Input }
