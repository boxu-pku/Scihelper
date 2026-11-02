import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { FlaskConical } from 'lucide-react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { WorkbenchShell } from './WorkbenchShell';
import { isWorkbenchNavItemActive } from './nav';
import { mapLegacyWorkbenchTheme } from './theme';

const originalMatchMedia = window.matchMedia;

afterEach(() => {
  cleanup();
  Object.defineProperty(window, 'matchMedia', { configurable: true, value: originalMatchMedia });
});

describe('workbench navigation and themes', () => {
  it('maps every legacy family to one of the three v2 themes', () => {
    expect(mapLegacyWorkbenchTheme('light')).toBe('lab');
    expect(mapLegacyWorkbenchTheme('sepia')).toBe('paper');
    expect(mapLegacyWorkbenchTheme('midnight')).toBe('dark');
    expect(mapLegacyWorkbenchTheme('unknown')).toBe('lab');
  });

  it('matches nested feature routes without activating unrelated routes', () => {
    expect(isWorkbenchNavItemActive('/writing/doc-1', { id: 'w', label: '写作', route: '/writing', icon: FlaskConical })).toBe(true);
    expect(isWorkbenchNavItemActive('/books', { id: 'w', label: '写作', route: '/writing', icon: FlaskConical })).toBe(false);
  });

  it('renders accessible navigation and toggles the sidebar', () => {
    render(<WorkbenchShell activeRoute="/workbench">content</WorkbenchShell>);
    expect(screen.getByRole('navigation', { name: '工作台功能' })).toBeTruthy();
    expect(screen.getByRole('main', { name: '工作区内容' }).textContent).toContain('content');
    const collapse = screen.getByRole('button', { name: /折叠侧边栏/ });
    fireEvent.click(collapse);
    expect(document.querySelector('.ra-workbench--sidebar-collapsed')).toBeTruthy();
  });

  it('removes hidden mobile drawers from focus order and restores opener focus', async () => {
    Object.defineProperty(window, 'matchMedia', {
      configurable: true,
      value: vi.fn((query: string) => ({
        matches: query.includes('max-width'),
        media: query,
        onchange: null,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        addListener: vi.fn(),
        removeListener: vi.fn(),
        dispatchEvent: vi.fn(),
      })),
    });
    render(
      <WorkbenchShell activeRoute="/workbench" contextPanel={<button type="button">上下文操作</button>}>
        content
      </WorkbenchShell>,
    );

    const sidebar = document.querySelector<HTMLElement>('.ra-workbench__sidebar');
    expect(sidebar?.hasAttribute('inert')).toBe(true);
    const menuButton = document.querySelector<HTMLButtonElement>('.ra-workbench__mobile-menu-button');
    expect(menuButton).toBeTruthy();
    if (!menuButton) throw new Error('mobile navigation opener is missing');
    menuButton.focus();
    fireEvent.click(menuButton);
    expect(sidebar?.hasAttribute('inert')).toBe(false);
    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => expect(document.activeElement).toBe(menuButton));
    expect(sidebar?.hasAttribute('inert')).toBe(true);

    const context = document.querySelector<HTMLElement>('.ra-workbench__context-panel');
    const contextButton = screen.getByRole('button', { name: '打开上下文面板' });
    contextButton.focus();
    fireEvent.click(contextButton);
    expect(context?.hasAttribute('inert')).toBe(false);
    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => expect(document.activeElement).toBe(contextButton));
    expect(context?.hasAttribute('inert')).toBe(true);
  });
});
