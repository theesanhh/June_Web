export type Theme = 'system' | 'light' | 'dark'

const key = 'june-theme'

export function readTheme(): Theme {
  try {
    const value = localStorage.getItem(key)
    return value === 'light' || value === 'dark' ? value : 'system'
  } catch {
    return 'system'
  }
}

export function applyTheme(theme: Theme) {
  document.documentElement.dataset.theme = theme
}

export function saveTheme(theme: Theme) {
  applyTheme(theme)
  try { localStorage.setItem(key, theme) } catch { /* Keep the preference for this tab. */ }
}
