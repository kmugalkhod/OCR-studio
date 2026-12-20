import * as React from 'react'
import * as TabsPrimitive from '@radix-ui/react-tabs'

import { cn } from '@/lib/utils'

/* Two looks from the mockup: `underline` (page sections) and `segmented` (split pickers such as Test/Val/Train). */
type TabsLook = 'underline' | 'segmented'
const LookContext = React.createContext<TabsLook>('underline')

const Tabs = TabsPrimitive.Root

const TabsList = React.forwardRef<
  React.ElementRef<typeof TabsPrimitive.List>,
  React.ComponentPropsWithoutRef<typeof TabsPrimitive.List> & { variant?: TabsLook }
>(({ className, variant = 'underline', ...props }, ref) => (
  <LookContext.Provider value={variant}>
    <TabsPrimitive.List
      ref={ref}
      className={cn(
        variant === 'underline'
          ? 'flex gap-[18px] overflow-x-auto border-b border-border'
          : 'inline-flex gap-0.5 rounded-md bg-muted p-[3px]',
        className,
      )}
      {...props}
    />
  </LookContext.Provider>
))
TabsList.displayName = TabsPrimitive.List.displayName

const TabsTrigger = React.forwardRef<
  React.ElementRef<typeof TabsPrimitive.Trigger>,
  React.ComponentPropsWithoutRef<typeof TabsPrimitive.Trigger>
>(({ className, ...props }, ref) => {
  const look = React.useContext(LookContext)
  return (
    <TabsPrimitive.Trigger
      ref={ref}
      className={cn(
        'inline-flex items-center justify-center gap-1.5 whitespace-nowrap font-sans font-medium text-muted-foreground transition-colors duration-[160ms] ease-out hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50',
        look === 'underline'
          ? '-mb-px border-b-2 border-transparent px-0 py-2.5 text-base data-[state=active]:border-foreground data-[state=active]:text-foreground'
          : 'h-7 rounded-sm px-[11px] text-sm data-[state=active]:bg-card data-[state=active]:text-foreground data-[state=active]:shadow-hair',
        className,
      )}
      {...props}
    />
  )
})
TabsTrigger.displayName = TabsPrimitive.Trigger.displayName

const TabsContent = React.forwardRef<
  React.ElementRef<typeof TabsPrimitive.Content>,
  React.ComponentPropsWithoutRef<typeof TabsPrimitive.Content>
>(({ className, ...props }, ref) => (
  <TabsPrimitive.Content ref={ref} className={cn('mt-4', className)} {...props} />
))
TabsContent.displayName = TabsPrimitive.Content.displayName

export { Tabs, TabsList, TabsTrigger, TabsContent }
