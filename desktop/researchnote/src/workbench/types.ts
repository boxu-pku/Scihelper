import type { LucideIcon } from "lucide-react";
import type { MouseEventHandler, ReactNode } from "react";

export type WorkbenchTheme = "lab" | "paper" | "dark";

export type WorkbenchNavMatch = "exact" | "prefix";

export interface WorkbenchNavItem {
  id: string;
  label: string;
  shortLabel?: string;
  route: string;
  icon: LucideIcon;
  match?: WorkbenchNavMatch;
  badge?: string | number;
  disabled?: boolean;
  ariaLabel?: string;
}

export interface WorkbenchNavGroup {
  id: string;
  label: string;
  items: readonly WorkbenchNavItem[];
}

export interface WorkbenchNavigationEvent {
  route: string;
  item: WorkbenchNavItem;
}

/**
 * Allows integrations to render React Router's Link/NavLink without making the
 * shell depend on a particular router. Both href and to contain item.route.
 */
export interface WorkbenchNavLinkRenderProps {
  item: WorkbenchNavItem;
  href: string;
  to: string;
  active: boolean;
  className: string;
  children: ReactNode;
  onClick: MouseEventHandler<HTMLAnchorElement>;
  "aria-current"?: "page";
  "aria-disabled"?: true;
  "aria-label"?: string;
  tabIndex?: number;
  title?: string;
}

export type WorkbenchNavLinkRenderer = (
  props: WorkbenchNavLinkRenderProps,
) => ReactNode;

export interface WorkbenchShellSlots {
  /** Content rendered before the page title in the top bar. */
  headerLeading?: ReactNode;
  /** Content rendered on the right side of the top bar. */
  headerActions?: ReactNode;
  /** Optional controls shown below the top bar at widths up to 390px. */
  mobileToolbar?: ReactNode;
  /** Content appended beneath the utility navigation. */
  sidebarFooter?: ReactNode;
  /** Optional 320px contextual inspector. */
  contextPanel?: ReactNode;
}
