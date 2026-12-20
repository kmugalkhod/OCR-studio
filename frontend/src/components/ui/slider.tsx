import * as SliderPrimitive from '@radix-ui/react-slider'
import { forwardRef, type ComponentPropsWithoutRef, type ElementRef } from 'react'

import { cn } from '@/lib/utils'

type SliderProps = ComponentPropsWithoutRef<typeof SliderPrimitive.Root> & {
  /** Accessible names for each thumb (one per value). */
  thumbLabels?: string[]
}

/** Range slider: muted track, cobalt range, card-coloured thumb with a visible focus ring. */
export const Slider = forwardRef<ElementRef<typeof SliderPrimitive.Root>, SliderProps>(
  ({ className, thumbLabels, value, defaultValue, ...props }, ref) => {
    const count = (value ?? defaultValue ?? [0]).length
    return (
      <SliderPrimitive.Root
        ref={ref}
        value={value}
        defaultValue={defaultValue}
        className={cn(
          'relative flex w-full touch-none select-none items-center data-[disabled]:opacity-50',
          className,
        )}
        {...props}
      >
        <SliderPrimitive.Track className="relative h-1.5 w-full grow overflow-hidden rounded-full bg-[hsl(var(--muted))]">
          <SliderPrimitive.Range className="absolute h-full bg-[hsl(var(--primary))]" />
        </SliderPrimitive.Track>
        {Array.from({ length: count }, (_, i) => (
          <SliderPrimitive.Thumb
            key={i}
            aria-label={thumbLabels?.[i]}
            className={cn(
              'block h-4 w-4 rounded-full border-2 border-[hsl(var(--primary))] bg-[hsl(var(--card))] shadow-[var(--shadow-sm)]',
              'transition-colors duration-[160ms] focus-visible:outline focus-visible:outline-2',
              'focus-visible:outline-offset-2 focus-visible:outline-[hsl(var(--ring))] disabled:pointer-events-none',
            )}
          />
        ))}
      </SliderPrimitive.Root>
    )
  },
)
Slider.displayName = 'Slider'
