import * as SwitchPrimitive from '@radix-ui/react-switch'
import { forwardRef, type ComponentPropsWithoutRef, type ElementRef } from 'react'

import { cn } from '@/lib/utils'

/** 34×20 switch (role=switch): input-coloured track when off, cobalt when on. Pair it with a <Label>. */
export const Switch = forwardRef<
  ElementRef<typeof SwitchPrimitive.Root>,
  ComponentPropsWithoutRef<typeof SwitchPrimitive.Root>
>(({ className, ...props }, ref) => (
  <SwitchPrimitive.Root
    ref={ref}
    className={cn(
      'peer relative inline-flex h-5 w-[34px] shrink-0 cursor-pointer items-center rounded-full border-0',
      'bg-[hsl(var(--input))] transition-colors duration-[160ms] data-[state=checked]:bg-[hsl(var(--primary))]',
      'focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[hsl(var(--ring))]',
      'disabled:cursor-not-allowed disabled:opacity-50',
      className,
    )}
    {...props}
  >
    <SwitchPrimitive.Thumb
      className={cn(
        'pointer-events-none block h-4 w-4 translate-x-0.5 rounded-full bg-white shadow-[var(--shadow-sm)]',
        'transition-transform duration-[160ms] ease-[cubic-bezier(.16,1,.3,1)] data-[state=checked]:translate-x-4',
        'motion-reduce:transition-none',
      )}
    />
  </SwitchPrimitive.Root>
))
Switch.displayName = 'Switch'
