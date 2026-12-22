import { Icon } from "./Icons";

export interface ScreenNavigationProps {
  navigationOpen?: boolean;
  onOpenNavigation?: () => void;
}

/** Present only in the app shell; CSS reveals it when the sidebar becomes a drawer. */
export function NavigationToggle({ navigationOpen = false, onOpenNavigation }: ScreenNavigationProps) {
  if (!onOpenNavigation) return null;
  return (
    <button
      type="button"
      className="icon-btn nav-toggle"
      aria-label="Open navigation"
      aria-controls="main-navigation"
      aria-expanded={navigationOpen}
      onClick={onOpenNavigation}
    >
      <Icon name="menu" size={22} />
    </button>
  );
}
