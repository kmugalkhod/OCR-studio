/**
 * Theme store (DESIGN.md → Theme): follows the OS until the user picks one, then persists it in localStorage
 * under `ocr-studio-theme` and applies it as the `dark` class on <html>. index.html applies the stored theme
 * before React renders, so there is no flash.
 */
import { useSyncExternalStore } from 'react'

export type Theme = 'light' | 'dark'
export const THEME_KEY = 'ocr-studio-theme'

const listeners = new Set<() => void>()

function systemTheme(): Theme {
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}

export function storedTheme(): Theme | null {
  try {
    const value = window.localStorage.getItem(THEME_KEY)
    return value === 'light' || value === 'dark' ? value : null
  } catch {
    return null
  }
}

export function currentTheme(): Theme {
  return document.documentElement.classList.contains('dark') ? 'dark' : 'light'
}

export function applyTheme(theme: Theme): void {
  document.documentElement.classList.toggle('dark', theme === 'dark')
  listeners.forEach((listener) => listener())
}

/** Persist the user's choice and apply it. */
export function setTheme(theme: Theme): void {
  try {
    window.localStorage.setItem(THEME_KEY, theme)
  } catch {
    // storage can be unavailable (private mode); the theme still applies for this session
  }
  applyTheme(theme)
}

let watchingSystem = false
function watchSystem(): void {
  if (watchingSystem || !window.matchMedia) return
  watchingSystem = true
  window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {
    if (!storedTheme()) applyTheme(systemTheme())
  })
}

function subscribe(listener: () => void): () => void {
  watchSystem()
  listeners.add(listener)
  return () => listeners.delete(listener)
}

/** The active theme, re-rendering when it changes. */
export function useTheme(): [Theme, (theme: Theme) => void] {
  const theme = useSyncExternalStore(subscribe, currentTheme, () => 'light' as Theme)
  return [theme, setTheme]
}

export function initialTheme(): Theme {
  return storedTheme() ?? systemTheme()
}
