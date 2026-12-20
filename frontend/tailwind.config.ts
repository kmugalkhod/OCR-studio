import type { Config } from 'tailwindcss'
import animate from 'tailwindcss-animate'

/** Every color is a DESIGN.md token stored as an HSL triplet in src/index.css (`:root` light, `.dark`). */
const token = (name: string) => `hsl(var(--${name}) / <alpha-value>)`

export default {
  darkMode: 'class',
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        border: token('border'),
        input: token('input'),
        ring: token('ring'),
        background: token('background'),
        foreground: token('foreground'),
        primary: { DEFAULT: token('primary'), foreground: token('primary-foreground') },
        secondary: { DEFAULT: token('secondary'), foreground: token('secondary-foreground') },
        destructive: { DEFAULT: token('destructive'), foreground: token('destructive-foreground') },
        muted: { DEFAULT: token('muted'), foreground: token('muted-foreground') },
        accent: { DEFAULT: token('accent'), foreground: token('accent-foreground') },
        popover: { DEFAULT: token('popover'), foreground: token('popover-foreground') },
        card: { DEFAULT: token('card'), foreground: token('card-foreground'), head: token('card-head') },
        success: { DEFAULT: token('success'), soft: token('success-soft') },
        warning: { DEFAULT: token('warning'), soft: token('warning-soft') },
        danger: { DEFAULT: token('danger'), soft: token('danger-soft') },
        info: { DEFAULT: token('info'), soft: token('info-soft') },
        flag: token('flag'),
        band: token('band'),
        graticule: token('graticule'),
        code: token('code-bg'),
        series: { base: token('series-base'), claude: token('series-claude'), trained: token('series-trained') },
        sidebar: {
          DEFAULT: token('sidebar'),
          foreground: token('sidebar-foreground'),
          muted: token('sidebar-muted'),
          border: token('sidebar-border'),
          hover: token('sidebar-hover'),
          active: token('sidebar-active'),
          accent: token('sidebar-accent'),
        },
      },
      borderRadius: {
        lg: 'var(--radius-lg)',
        md: 'var(--radius)',
        sm: 'calc(var(--radius) - 2px)',
      },
      fontFamily: {
        sans: ['var(--font-sans)'],
        display: ['var(--font-display)'],
        mono: ['var(--font-mono)'],
      },
      fontSize: {
        xs: 'var(--text-xs)',
        sm: 'var(--text-sm)',
        base: 'var(--text-base)',
        md: 'var(--text-md)',
        lg: 'var(--text-lg)',
        xl: 'var(--text-xl)',
        '2xl': 'var(--text-2xl)',
        '3xl': 'var(--text-3xl)',
      },
      boxShadow: {
        hair: 'var(--shadow-sm)',
        card: 'var(--shadow-card)',
        raised: 'var(--shadow-md)',
        overlay: 'var(--shadow-lg)',
        primary:
          'inset 0 1px 0 hsl(0 0% 100% / .18), 0 1px 2px hsl(var(--shadow-color) / .2), 0 4px 10px -4px hsl(var(--shadow-color) / .35)',
        control: '0 1px 2px hsl(var(--shadow-color) / .06)',
      },
      transitionTimingFunction: { out: 'var(--ease-out)' },
      transitionDuration: { DEFAULT: '160ms' },
    },
  },
  plugins: [animate],
} satisfies Config
