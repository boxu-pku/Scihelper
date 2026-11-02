import {
  Archive,
  BookOpenText,
  CalendarRange,
  CloudCog,
  Compass,
  Database,
  FilePenLine,
  GraduationCap,
  LayoutDashboard,
  Search,
  Settings,
} from "lucide-react";

import type { WorkbenchNavGroup, WorkbenchNavItem } from "./types";

export const WORKBENCH_ROUTES = {
  dashboard: "/workbench",
  directions: "/directions",
  records: "/records",
  writing: "/writing",
  knowledge: "/knowledge",
  books: "/books",
  learning: "/learning",
  search: "/search",
  sync: "/sync",
  settings: "/settings",
} as const;

export const DEFAULT_WORKBENCH_NAV_GROUPS: readonly WorkbenchNavGroup[] = [
  {
    id: "daily-research",
    label: "日常科研",
    items: [
      {
        id: "dashboard",
        label: "工作台",
        shortLabel: "首页",
        route: WORKBENCH_ROUTES.dashboard,
        icon: LayoutDashboard,
        match: "exact",
      },
      {
        id: "directions",
        label: "研究方向",
        shortLabel: "方向",
        route: WORKBENCH_ROUTES.directions,
        icon: Compass,
      },
      {
        id: "records",
        label: "日程与研究记录",
        shortLabel: "记录",
        route: WORKBENCH_ROUTES.records,
        icon: CalendarRange,
      },
    ],
  },
  {
    id: "outputs-and-learning",
    label: "产出学习",
    items: [
      {
        id: "writing",
        label: "写作",
        shortLabel: "写作",
        route: WORKBENCH_ROUTES.writing,
        icon: FilePenLine,
      },
      {
        id: "knowledge",
        label: "知识中心",
        shortLabel: "知识",
        route: WORKBENCH_ROUTES.knowledge,
        icon: Database,
      },
      {
        id: "books",
        label: "交互式书本",
        shortLabel: "书本",
        route: WORKBENCH_ROUTES.books,
        icon: BookOpenText,
      },
      {
        id: "learning",
        label: "学习空间",
        shortLabel: "学习",
        route: WORKBENCH_ROUTES.learning,
        icon: GraduationCap,
      },
    ],
  },
];

export const DEFAULT_WORKBENCH_UTILITY_ITEMS: readonly WorkbenchNavItem[] = [
  {
    id: "search",
    label: "全局搜索",
    shortLabel: "搜索",
    route: WORKBENCH_ROUTES.search,
    icon: Search,
  },
  {
    id: "sync",
    label: "同步与备份",
    shortLabel: "备份",
    route: WORKBENCH_ROUTES.sync,
    icon: CloudCog,
  },
  {
    id: "settings",
    label: "设置",
    shortLabel: "设置",
    route: WORKBENCH_ROUTES.settings,
    icon: Settings,
  },
];

export const DEFAULT_WORKBENCH_MOBILE_ITEMS: readonly WorkbenchNavItem[] = [
  DEFAULT_WORKBENCH_NAV_GROUPS[0].items[0],
  DEFAULT_WORKBENCH_NAV_GROUPS[0].items[2],
  DEFAULT_WORKBENCH_NAV_GROUPS[1].items[0],
  DEFAULT_WORKBENCH_NAV_GROUPS[1].items[1],
];

/** Reserved icon for integrations that expose archived/recycled research assets. */
export const WORKBENCH_ARCHIVE_ICON = Archive;

function normalizeRoute(route: string): string {
  const path = route.split(/[?#]/, 1)[0] || "/";
  if (path === "/") return path;
  return path.replace(/\/+$/, "");
}

export function isWorkbenchNavItemActive(
  activeRoute: string,
  item: WorkbenchNavItem,
): boolean {
  const current = normalizeRoute(activeRoute);
  const target = normalizeRoute(item.route);

  if (item.match === "exact") return current === target;
  return current === target || current.startsWith(`${target}/`);
}

