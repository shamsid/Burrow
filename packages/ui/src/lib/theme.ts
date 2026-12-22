import type { Settings } from "./api";

/** Light and dark swap by changing the variable set on the root element. */
export function applyTheme(theme: Settings["theme"]): void {
  document.documentElement.dataset.theme = theme;
}
