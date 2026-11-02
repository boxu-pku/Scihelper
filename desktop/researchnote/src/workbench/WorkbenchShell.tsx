import {
  BookOpen,
  ChevronLeft,
  ChevronRight,
  Menu,
  Moon,
  MoreHorizontal,
  PanelRightClose,
  PanelRightOpen,
  Sun,
  X,
} from "lucide-react";
import {
  Fragment,
  type MouseEvent as ReactMouseEvent,
  type ReactNode,
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from "react";

import {
  DEFAULT_WORKBENCH_MOBILE_ITEMS,
  DEFAULT_WORKBENCH_NAV_GROUPS,
  DEFAULT_WORKBENCH_UTILITY_ITEMS,
  WORKBENCH_ROUTES,
  isWorkbenchNavItemActive,
} from "./nav";
import { useWorkbenchTheme } from "./theme";
import type {
  WorkbenchNavigationEvent,
  WorkbenchNavGroup,
  WorkbenchNavItem,
  WorkbenchNavLinkRenderer,
  WorkbenchShellSlots,
  WorkbenchTheme,
} from "./types";

import "./workbench.css";

export interface WorkbenchShellProps extends WorkbenchShellSlots {
  children: ReactNode;
  /** Current path. If omitted, window.location.pathname is used. */
  activeRoute?: string;
  title?: ReactNode;
  eyebrow?: ReactNode;
  navGroups?: readonly WorkbenchNavGroup[];
  utilityNavItems?: readonly WorkbenchNavItem[];
  mobileNavItems?: readonly WorkbenchNavItem[];
  brandRoute?: string;
  onNavigate?: (event: WorkbenchNavigationEvent) => void;
  /** Render-prop bridge for React Router Link/NavLink. */
  renderNavLink?: WorkbenchNavLinkRenderer;
  sidebarCollapsed?: boolean;
  defaultSidebarCollapsed?: boolean;
  onSidebarCollapsedChange?: (collapsed: boolean) => void;
  contextPanelOpen?: boolean;
  defaultContextPanelOpen?: boolean;
  onContextPanelOpenChange?: (open: boolean) => void;
  contextTitle?: ReactNode;
  theme?: WorkbenchTheme;
  defaultTheme?: WorkbenchTheme;
  legacyTheme?: string | null;
  onThemeChange?: (theme: WorkbenchTheme) => void;
  themeStorageKey?: string | false;
  className?: string;
  contentClassName?: string;
  mainAriaLabel?: string;
  skipLinkLabel?: string;
}

interface ControllableBooleanOptions {
  value?: boolean;
  defaultValue: boolean;
  onChange?: (value: boolean) => void;
}

function useControllableBoolean({
  value,
  defaultValue,
  onChange,
}: ControllableBooleanOptions): [boolean, (next: boolean) => void] {
  const [internalValue, setInternalValue] = useState(defaultValue);
  const currentValue = value ?? internalValue;

  const setValue = useCallback(
    (next: boolean) => {
      if (value === undefined) setInternalValue(next);
      onChange?.(next);
    },
    [onChange, value],
  );

  return [currentValue, setValue];
}

function joinClassNames(...names: Array<string | false | null | undefined>): string {
  return names.filter(Boolean).join(" ");
}

const THEME_ICONS = {
  lab: Sun,
  paper: BookOpen,
  dark: Moon,
} as const;

const DRAWER_FOCUSABLE = [
  "a[href]",
  "button:not([disabled])",
  "input:not([disabled])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  '[tabindex]:not([tabindex="-1"])',
].join(",");

function focusFirstControl(container: HTMLElement | null): void {
  container?.querySelector<HTMLElement>(DRAWER_FOCUSABLE)?.focus();
}

function keepFocusInside(event: KeyboardEvent, container: HTMLElement): void {
  if (event.key !== "Tab") return;
  const controls = Array.from(container.querySelectorAll<HTMLElement>(DRAWER_FOCUSABLE));
  if (!controls.length) {
    event.preventDefault();
    container.focus();
    return;
  }
  const first = controls[0];
  const last = controls[controls.length - 1];
  const active = document.activeElement;
  if (!container.contains(active)) {
    event.preventDefault();
    first.focus();
  } else if (event.shiftKey && active === first) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && active === last) {
    event.preventDefault();
    first.focus();
  }
}

export function WorkbenchShell({
  children,
  activeRoute,
  title = "科研工作台",
  eyebrow,
  navGroups = DEFAULT_WORKBENCH_NAV_GROUPS,
  utilityNavItems = DEFAULT_WORKBENCH_UTILITY_ITEMS,
  mobileNavItems = DEFAULT_WORKBENCH_MOBILE_ITEMS,
  brandRoute = WORKBENCH_ROUTES.dashboard,
  onNavigate,
  renderNavLink,
  sidebarCollapsed: controlledSidebarCollapsed,
  defaultSidebarCollapsed = false,
  onSidebarCollapsedChange,
  contextPanelOpen: controlledContextPanelOpen,
  defaultContextPanelOpen = true,
  onContextPanelOpenChange,
  contextTitle = "上下文",
  contextPanel,
  theme: controlledTheme,
  defaultTheme = "lab",
  legacyTheme,
  onThemeChange,
  themeStorageKey,
  headerLeading,
  headerActions,
  mobileToolbar,
  sidebarFooter,
  className,
  contentClassName,
  mainAriaLabel = "工作区内容",
  skipLinkLabel = "跳到主要内容",
}: WorkbenchShellProps) {
  const [sidebarCollapsed, setSidebarCollapsed] = useControllableBoolean({
    value: controlledSidebarCollapsed,
    defaultValue: defaultSidebarCollapsed,
    onChange: onSidebarCollapsedChange,
  });
  const defaultContextOpenForViewport =
    defaultContextPanelOpen &&
    (typeof window === "undefined" || typeof window.matchMedia !== "function" || window.matchMedia("(min-width: 1025px)").matches);
  const [contextPanelOpen, setContextPanelOpen] = useControllableBoolean({
    value: controlledContextPanelOpen,
    defaultValue: defaultContextOpenForViewport,
    onChange: onContextPanelOpenChange,
  });
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [mobileViewport, setMobileViewport] = useState(
    () => typeof window !== "undefined" && typeof window.matchMedia === "function"
      ? window.matchMedia("(max-width: 768px)").matches
      : false,
  );
  const [contextDrawerViewport, setContextDrawerViewport] = useState(
    () => typeof window !== "undefined" && typeof window.matchMedia === "function"
      ? window.matchMedia("(max-width: 1024px)").matches
      : false,
  );
  const sidebarRef = useRef<HTMLElement>(null);
  const mobileMenuTriggerRef = useRef<HTMLButtonElement>(null);
  const contextPanelRef = useRef<HTMLElement>(null);
  const contextTriggerRef = useRef<HTMLButtonElement>(null);

  const { theme, setTheme, cycleTheme, options: themeOptions } = useWorkbenchTheme({
    value: controlledTheme,
    defaultTheme,
    legacyTheme,
    storageKey: themeStorageKey,
    onChange: onThemeChange,
  });

  const mainId = useId();
  const contextPanelId = useId();
  const contextTitleId = useId();
  const resolvedActiveRoute =
    activeRoute ??
    (typeof window === "undefined" ? brandRoute : window.location.pathname);
  const allNavItems = useMemo(
    () => [...navGroups.flatMap((group) => group.items), ...utilityNavItems],
    [navGroups, utilityNavItems],
  );
  const directMobileItemIds = useMemo(
    () => new Set(mobileNavItems.map((item) => item.id)),
    [mobileNavItems],
  );
  const moreNavigationActive = allNavItems.some(
    (item) =>
      !directMobileItemIds.has(item.id) &&
      isWorkbenchNavItemActive(resolvedActiveRoute, item),
  );

  useEffect(() => {
    const handleEscape = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      if (mobileMenuOpen) setMobileMenuOpen(false);
      if (contextPanelOpen) setContextPanelOpen(false);
    };

    document.addEventListener("keydown", handleEscape);
    return () => document.removeEventListener("keydown", handleEscape);
  }, [contextPanelOpen, mobileMenuOpen, setContextPanelOpen]);

  useEffect(() => {
    if (
      controlledContextPanelOpen !== undefined ||
      typeof window === "undefined" ||
      typeof window.matchMedia !== "function"
    ) return;
    const narrowViewport = window.matchMedia("(max-width: 1024px)");
    const handleViewportChange = (event: MediaQueryListEvent) => {
      if (event.matches) setContextPanelOpen(false);
    };

    narrowViewport.addEventListener("change", handleViewportChange);
    return () => narrowViewport.removeEventListener("change", handleViewportChange);
  }, [controlledContextPanelOpen, setContextPanelOpen]);

  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const mobile = window.matchMedia("(max-width: 768px)");
    const contextDrawer = window.matchMedia("(max-width: 1024px)");
    const updateMobile = (event: MediaQueryListEvent) => setMobileViewport(event.matches);
    const updateContext = (event: MediaQueryListEvent) => setContextDrawerViewport(event.matches);
    setMobileViewport(mobile.matches);
    setContextDrawerViewport(contextDrawer.matches);
    mobile.addEventListener("change", updateMobile);
    contextDrawer.addEventListener("change", updateContext);
    return () => {
      mobile.removeEventListener("change", updateMobile);
      contextDrawer.removeEventListener("change", updateContext);
    };
  }, []);

  useEffect(() => {
    if (!mobileViewport || !mobileMenuOpen) return;
    const previous = document.activeElement instanceof HTMLElement
      ? document.activeElement
      : mobileMenuTriggerRef.current;
    const frame = window.requestAnimationFrame(() => focusFirstControl(sidebarRef.current));
    const handleTab = (event: KeyboardEvent) => {
      if (sidebarRef.current) keepFocusInside(event, sidebarRef.current);
    };
    document.addEventListener("keydown", handleTab);
    return () => {
      window.cancelAnimationFrame(frame);
      document.removeEventListener("keydown", handleTab);
      const target = previous && document.contains(previous) ? previous : mobileMenuTriggerRef.current;
      target?.focus();
    };
  }, [mobileMenuOpen, mobileViewport]);

  useEffect(() => {
    if (!contextDrawerViewport || !contextPanelOpen) return;
    const previous = document.activeElement instanceof HTMLElement
      ? document.activeElement
      : contextTriggerRef.current;
    const frame = window.requestAnimationFrame(() => focusFirstControl(contextPanelRef.current));
    const handleTab = (event: KeyboardEvent) => {
      if (contextPanelRef.current) keepFocusInside(event, contextPanelRef.current);
    };
    document.addEventListener("keydown", handleTab);
    return () => {
      window.cancelAnimationFrame(frame);
      document.removeEventListener("keydown", handleTab);
      const target = previous && document.contains(previous) ? previous : contextTriggerRef.current;
      target?.focus();
    };
  }, [contextDrawerViewport, contextPanelOpen]);

  const navigate = useCallback(
    (event: ReactMouseEvent<HTMLAnchorElement>, item: WorkbenchNavItem) => {
      if (item.disabled) {
        event.preventDefault();
        return;
      }

      if (onNavigate) {
        event.preventDefault();
        onNavigate({ route: item.route, item });
      }
      setMobileMenuOpen(false);
    },
    [onNavigate],
  );

  const renderNavItem = (
    item: WorkbenchNavItem,
    variant: "sidebar" | "mobile",
  ) => {
    const active = isWorkbenchNavItemActive(resolvedActiveRoute, item);
    const Icon = item.icon;
    const className = joinClassNames(
      "ra-workbench__nav-link",
      `ra-workbench__nav-link--${variant}`,
      active && "is-active",
      item.disabled && "is-disabled",
    );
    const label = variant === "mobile" ? item.shortLabel ?? item.label : item.label;
    const contents = (
      <>
        <Icon aria-hidden="true" className="ra-workbench__nav-icon" strokeWidth={1.75} />
        <span className="ra-workbench__nav-label">{label}</span>
        {item.badge !== undefined ? (
          <span className="ra-workbench__nav-badge" aria-label={`${item.badge} 项`}>
            {item.badge}
          </span>
        ) : null}
      </>
    );
    const linkProps = {
      item,
      href: item.route,
      to: item.route,
      active,
      className,
      children: contents,
      onClick: (event: ReactMouseEvent<HTMLAnchorElement>) => navigate(event, item),
      "aria-current": active ? ("page" as const) : undefined,
      "aria-disabled": item.disabled ? (true as const) : undefined,
      "aria-label": item.ariaLabel ?? (sidebarCollapsed ? item.label : undefined),
      tabIndex: item.disabled ? -1 : undefined,
      title: sidebarCollapsed ? item.label : undefined,
    };

    return (
      <Fragment key={`${variant}-${item.id}`}>
        {renderNavLink ? (
          renderNavLink(linkProps)
        ) : (
          <a
            href={linkProps.href}
            className={linkProps.className}
            onClick={linkProps.onClick}
            aria-current={linkProps["aria-current"]}
            aria-disabled={linkProps["aria-disabled"]}
            aria-label={linkProps["aria-label"]}
            tabIndex={linkProps.tabIndex}
            title={linkProps.title}
          >
            {contents}
          </a>
        )}
      </Fragment>
    );
  };

  const dashboardItem =
    allNavItems.find((item) => item.route === brandRoute) ??
    DEFAULT_WORKBENCH_NAV_GROUPS[0].items[0];
  const CurrentThemeIcon = THEME_ICONS[theme];
  const hasContextPanel = contextPanel !== undefined && contextPanel !== null;
  const showContextPanel = hasContextPanel && contextPanelOpen;

  return (
    <div
      className={joinClassNames(
        "ra-workbench",
        sidebarCollapsed && "ra-workbench--sidebar-collapsed",
        !showContextPanel && "ra-workbench--without-context",
        mobileMenuOpen && "ra-workbench--mobile-menu-open",
        showContextPanel && "ra-workbench--context-open",
        className,
      )}
      data-workbench-theme={theme}
    >
      <a className="ra-workbench__skip-link" href={`#${mainId}`}>
        {skipLinkLabel}
      </a>

      <aside
        ref={sidebarRef}
        className="ra-workbench__sidebar"
        aria-label="全局导航"
        aria-hidden={mobileViewport ? !mobileMenuOpen : undefined}
        aria-modal={mobileViewport && mobileMenuOpen ? true : undefined}
        role={mobileViewport ? "dialog" : undefined}
        inert={mobileViewport && !mobileMenuOpen ? true : undefined}
        tabIndex={mobileViewport ? -1 : undefined}
      >
        <div className="ra-workbench__brand-row">
          <a
            className="ra-workbench__brand"
            href={brandRoute}
            onClick={(event) => navigate(event, dashboardItem)}
            aria-label="ResearchApp 科研工作台首页"
          >
            <img
              className="ra-workbench__brand-mark"
              src="/brand/researchapp-mark.svg"
              alt=""
              width="40"
              height="40"
            />
            <span className="ra-workbench__brand-copy">
              <strong>ResearchApp</strong>
              <small>科研知识工作台</small>
            </span>
          </a>
          <button
            className="ra-workbench__icon-button ra-workbench__mobile-close"
            type="button"
            onClick={() => setMobileMenuOpen(false)}
            aria-label="关闭导航"
          >
            <X aria-hidden="true" strokeWidth={1.75} />
          </button>
        </div>

        <nav className="ra-workbench__primary-nav" aria-label="工作台功能">
          {navGroups.map((group) => (
            <section className="ra-workbench__nav-group" key={group.id}>
              <h2 className="ra-workbench__nav-group-label">{group.label}</h2>
              <div className="ra-workbench__nav-list">
                {group.items.map((item) => renderNavItem(item, "sidebar"))}
              </div>
            </section>
          ))}
        </nav>

        <div className="ra-workbench__sidebar-bottom">
          <nav className="ra-workbench__utility-nav" aria-label="工具与设置">
            {utilityNavItems.map((item) => renderNavItem(item, "sidebar"))}
          </nav>

          <div className="ra-workbench__theme-panel">
            <div className="ra-workbench__theme-heading">
              <span>显示主题</span>
              <CurrentThemeIcon aria-hidden="true" strokeWidth={1.75} />
            </div>
            <div className="ra-workbench__theme-options" role="radiogroup" aria-label="显示主题">
              {themeOptions.map((option) => (
                <button
                  key={option.id}
                  className={joinClassNames(
                    "ra-workbench__theme-option",
                    theme === option.id && "is-active",
                  )}
                  type="button"
                  role="radio"
                  aria-checked={theme === option.id}
                  title={option.description}
                  onClick={() => setTheme(option.id)}
                >
                  <span className={`ra-workbench__theme-swatch is-${option.id}`} aria-hidden="true" />
                  <span>{option.label}</span>
                </button>
              ))}
            </div>
            <button
              className="ra-workbench__theme-cycle"
              type="button"
              onClick={cycleTheme}
              aria-label={`当前为${themeOptions.find((option) => option.id === theme)?.label}，切换主题`}
              title="切换主题"
            >
              <CurrentThemeIcon aria-hidden="true" strokeWidth={1.75} />
            </button>
          </div>
          {sidebarFooter ? (
            <div className="ra-workbench__sidebar-footer">{sidebarFooter}</div>
          ) : null}
        </div>
      </aside>

      <header className="ra-workbench__topbar">
        <div className="ra-workbench__topbar-row">
          <button
            ref={mobileMenuTriggerRef}
            className="ra-workbench__icon-button ra-workbench__mobile-menu-button"
            type="button"
            onClick={() => setMobileMenuOpen(true)}
            aria-label="打开导航"
            aria-expanded={mobileMenuOpen}
          >
            <Menu aria-hidden="true" strokeWidth={1.75} />
          </button>
          <button
            className="ra-workbench__icon-button ra-workbench__sidebar-toggle"
            type="button"
            onClick={() => setSidebarCollapsed(!sidebarCollapsed)}
            aria-label={sidebarCollapsed ? "展开侧边栏" : "折叠侧边栏"}
            aria-expanded={!sidebarCollapsed}
          >
            {sidebarCollapsed ? (
              <ChevronRight aria-hidden="true" strokeWidth={1.75} />
            ) : (
              <ChevronLeft aria-hidden="true" strokeWidth={1.75} />
            )}
          </button>
          {headerLeading ? (
            <div className="ra-workbench__header-leading">{headerLeading}</div>
          ) : null}
          <div className="ra-workbench__page-heading">
            {eyebrow ? <span>{eyebrow}</span> : null}
            <h1>{title}</h1>
          </div>
          <div className="ra-workbench__topbar-actions">
            {headerActions}
            {hasContextPanel ? (
              <button
                ref={contextTriggerRef}
                className="ra-workbench__icon-button"
                type="button"
                onClick={() => setContextPanelOpen(!contextPanelOpen)}
                aria-label={contextPanelOpen ? "关闭上下文面板" : "打开上下文面板"}
                aria-expanded={contextPanelOpen}
                aria-controls={contextPanelId}
              >
                {contextPanelOpen ? (
                  <PanelRightClose aria-hidden="true" strokeWidth={1.75} />
                ) : (
                  <PanelRightOpen aria-hidden="true" strokeWidth={1.75} />
                )}
              </button>
            ) : null}
          </div>
        </div>
        {mobileToolbar ? (
          <div className="ra-workbench__mobile-toolbar">{mobileToolbar}</div>
        ) : null}
      </header>

      <main
        id={mainId}
        className={joinClassNames("ra-workbench__main", contentClassName)}
        aria-label={mainAriaLabel}
        tabIndex={0}
      >
        <div className="ra-workbench__content">{children}</div>
      </main>

      {hasContextPanel ? (
        <aside
          ref={contextPanelRef}
          id={contextPanelId}
          className="ra-workbench__context-panel"
          aria-labelledby={contextTitleId}
          aria-hidden={!contextPanelOpen}
          aria-modal={contextDrawerViewport && contextPanelOpen ? true : undefined}
          role={contextDrawerViewport ? "dialog" : undefined}
          inert={!contextPanelOpen ? true : undefined}
          tabIndex={contextDrawerViewport ? -1 : undefined}
        >
          <div className="ra-workbench__context-header">
            <h2 id={contextTitleId}>{contextTitle}</h2>
            <button
              className="ra-workbench__icon-button"
              type="button"
              onClick={() => setContextPanelOpen(false)}
              aria-label="关闭上下文面板"
            >
              <X aria-hidden="true" strokeWidth={1.75} />
            </button>
          </div>
          <div className="ra-workbench__context-content">{contextPanel}</div>
        </aside>
      ) : null}

      <button
        className="ra-workbench__drawer-backdrop"
        type="button"
        aria-label="关闭抽屉"
        onClick={() => {
          setMobileMenuOpen(false);
          setContextPanelOpen(false);
        }}
      />

      <nav className="ra-workbench__mobile-bottom-nav" aria-label="移动端快捷导航">
        {mobileNavItems.map((item) => renderNavItem(item, "mobile"))}
        <button
          className={joinClassNames(
            "ra-workbench__nav-link",
            "ra-workbench__nav-link--mobile",
            moreNavigationActive && "is-active",
          )}
          type="button"
          onClick={() => setMobileMenuOpen(true)}
          aria-label="打开全部功能"
          aria-expanded={mobileMenuOpen}
        >
          <MoreHorizontal aria-hidden="true" className="ra-workbench__nav-icon" strokeWidth={1.75} />
          <span className="ra-workbench__nav-label">更多</span>
        </button>
      </nav>
    </div>
  );
}
