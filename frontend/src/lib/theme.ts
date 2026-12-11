// Dark is the default; the choice is a per-browser convenience kept in localStorage.
// index.html applies the stored theme before first paint, so there is no flash.
export type Theme = "dark" | "light";

const THEME_STORAGE_KEY = "pe_analyst_theme";

export function getTheme(): Theme {
  return document.documentElement.dataset.theme === "light" ? "light" : "dark";
}

export function setTheme(theme: Theme): void {
  document.documentElement.dataset.theme = theme;
  try {
    localStorage.setItem(THEME_STORAGE_KEY, theme);
  } catch {
    // Storage unavailable: the theme still applies for this page view.
  }
}
