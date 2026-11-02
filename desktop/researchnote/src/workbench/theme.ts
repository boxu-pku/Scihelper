import { useCallback, useEffect, useMemo, useState } from "react";

import type { WorkbenchTheme } from "./types";

export const WORKBENCH_THEME_STORAGE_KEY = "researchapp.workbench.theme";

export const WORKBENCH_THEME_OPTIONS: readonly {
  id: WorkbenchTheme;
  label: string;
  description: string;
}[] = [
  { id: "lab", label: "实验室浅色", description: "清晰、克制的科研工作界面" },
  { id: "paper", label: "纸张阅读", description: "适合长文阅读的暖色纸张" },
  { id: "dark", label: "深色工作台", description: "适合弱光环境的低眩光界面" },
];

/**
 * Maps every v15 ResearchApp theme to the nearest v2 workbench theme.
 * Unknown values intentionally fall back to the stable lab theme.
 */
export const LEGACY_WORKBENCH_THEME_MAP: Readonly<Record<string, WorkbenchTheme>> = {
  light: "lab",
  "sky-breeze": "lab",
  "mint-latte": "lab",
  sepia: "paper",
  coffee: "paper",
  rose: "paper",
  spongebob: "paper",
  "line-dog": "paper",
  "hello-kitty": "paper",
  dark: "dark",
  midnight: "dark",
};

export function isWorkbenchTheme(value: unknown): value is WorkbenchTheme {
  return value === "lab" || value === "paper" || value === "dark";
}

export function mapLegacyWorkbenchTheme(
  value: string | null | undefined,
  fallback: WorkbenchTheme = "lab",
): WorkbenchTheme {
  if (!value) return fallback;
  if (isWorkbenchTheme(value)) return value;
  return LEGACY_WORKBENCH_THEME_MAP[value] ?? fallback;
}

export interface UseWorkbenchThemeOptions {
  /** Controlled theme. */
  value?: WorkbenchTheme;
  defaultTheme?: WorkbenchTheme;
  /** Existing v15 theme id used only when no v2 preference has been stored. */
  legacyTheme?: string | null;
  /** Pass false to disable persistence. */
  storageKey?: string | false;
  onChange?: (theme: WorkbenchTheme) => void;
}

export interface WorkbenchThemeController {
  theme: WorkbenchTheme;
  setTheme: (theme: WorkbenchTheme) => void;
  cycleTheme: () => void;
  options: typeof WORKBENCH_THEME_OPTIONS;
}

function readStoredTheme(storageKey: string | false): WorkbenchTheme | null {
  if (storageKey === false || typeof window === "undefined") return null;
  try {
    const value = window.localStorage.getItem(storageKey);
    return isWorkbenchTheme(value) ? value : null;
  } catch {
    return null;
  }
}

export function useWorkbenchTheme(
  options: UseWorkbenchThemeOptions = {},
): WorkbenchThemeController {
  const {
    value,
    defaultTheme = "lab",
    legacyTheme,
    storageKey = WORKBENCH_THEME_STORAGE_KEY,
    onChange,
  } = options;

  const [internalTheme, setInternalTheme] = useState<WorkbenchTheme>(() => {
    return readStoredTheme(storageKey) ?? mapLegacyWorkbenchTheme(legacyTheme, defaultTheme);
  });

  const theme = value ?? internalTheme;

  useEffect(() => {
    if (storageKey === false || typeof window === "undefined") return;
    try {
      window.localStorage.setItem(storageKey, theme);
    } catch {
      // Storage can be unavailable in private mode. The in-memory theme remains valid.
    }
  }, [storageKey, theme]);

  const setTheme = useCallback(
    (nextTheme: WorkbenchTheme) => {
      if (value === undefined) setInternalTheme(nextTheme);
      onChange?.(nextTheme);
    },
    [onChange, value],
  );

  const cycleTheme = useCallback(() => {
    const index = WORKBENCH_THEME_OPTIONS.findIndex((option) => option.id === theme);
    const next = WORKBENCH_THEME_OPTIONS[(index + 1) % WORKBENCH_THEME_OPTIONS.length];
    setTheme(next.id);
  }, [setTheme, theme]);

  return useMemo(
    () => ({ theme, setTheme, cycleTheme, options: WORKBENCH_THEME_OPTIONS }),
    [cycleTheme, setTheme, theme],
  );
}

