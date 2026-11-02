import { expect, test } from '@playwright/test';
import os from 'node:os';
import path from 'node:path';
import { expectNoHorizontalOverflow, scanBlockingAxeIssues, waitForRouteReady } from './support';

test('@cross-browser 核心工作台可导航且没有横向溢出', async ({ page }) => {
  await page.goto('/workbench');
  await expect(page.getByRole('heading', { name: '把记录变成可以继续工作的知识' })).toBeVisible();
  await expectNoHorizontalOverflow(page);

  await page.getByRole('link', { name: /AI 写作工作台/ }).first().click();
  await expect(page).toHaveURL(/\/writing$/);
  await expect(page.getByRole('heading', { name: 'AI 写作工作台' })).toBeVisible();

  await page.goto('/knowledge');
  await expect(page.getByRole('heading', { name: '知识中心' })).toBeVisible();
  await page.goto('/learning');
  await expect(page.getByRole('heading', { name: '学习空间' })).toBeVisible();
  await page.goto('/books');
  await expect(page.getByRole('heading', { name: '交互式书本' })).toBeVisible();
});

test('三套主题的主要工作区路由均无 serious 或 critical axe 问题', async ({ page }) => {
  test.setTimeout(90_000);
  const routes = [
    ['/workbench', '把记录变成可以继续工作的知识'],
    ['/writing', 'AI 写作工作台'],
    ['/knowledge', '知识中心'],
    ['/learning', '学习空间'],
    ['/books', '交互式书本'],
    ['/settings', '模型与运行设置'],
    ['/sync', '同步与备份']
  ] as const;

  const findings: Array<{ theme: string; route: string; issues: Awaited<ReturnType<typeof scanBlockingAxeIssues>> }> = [];
  for (const theme of ['lab', 'paper', 'dark'] as const) {
    await page.goto('/workbench');
    await page.evaluate((nextTheme) => {
      window.localStorage.setItem('researchapp.workbench.theme', nextTheme);
    }, theme);
    await page.reload();
    await expect(page.locator('.ra-workbench')).toHaveAttribute('data-workbench-theme', theme);
    for (const [route, heading] of routes) {
      await waitForRouteReady(page, route, heading);
      const issues = await scanBlockingAxeIssues(page);
      if (issues.length) findings.push({ theme, route, issues });
    }
  }
  expect(findings, `axe serious/critical violations:\n${JSON.stringify(findings, null, 2)}`).toEqual([]);
});

test('键盘可跳到正文、打开全局搜索并遵守 reduced-motion', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/workbench');

  const skipLink = page.getByRole('link', { name: '跳到主要内容' });
  // Headless browsers can start with focus in browser chrome instead of the
  // document. Focus the first DOM control, then continue with keyboard only.
  await skipLink.focus();
  await expect(skipLink).toBeFocused();
  await expect(skipLink).toBeVisible();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('main', { name: '工作区内容' })).toBeFocused();

  const transitionDurations = await page.locator('.v2-workflow-card').first().evaluate((element) =>
    window.getComputedStyle(element).transitionDuration.split(',').map((duration) => {
      const value = Number.parseFloat(duration);
      return duration.trim().endsWith('ms') ? value : value * 1000;
    })
  );
  expect(transitionDurations.every((duration) => duration <= 1)).toBeTruthy();

  await page.keyboard.press('ControlOrMeta+K');
  await expect(page).toHaveURL(/\/search$/);
  await expect(page.getByRole('textbox', { name: '全局搜索关键词' })).toBeFocused();
});

test('响应式抽屉用键盘打开、约束焦点并在关闭后恢复焦点', async ({ page }, testInfo) => {
  await page.goto('/workbench');
  const width = page.viewportSize()?.width ?? 0;

  if (width <= 768) {
    const navigationTrigger = page.getByRole('button', { name: '打开导航' });
    await navigationTrigger.focus();
    await page.keyboard.press('Enter');
    const navigationDrawer = page.getByRole('dialog', { name: '全局导航' });
    await expect(navigationDrawer).toBeVisible();
    await expect.poll(() => navigationDrawer.evaluate((drawer) => drawer.contains(document.activeElement))).toBeTruthy();
    await page.keyboard.press('Escape');
    await expect(navigationDrawer).toBeHidden();
    await expect(navigationTrigger, testInfo.project.name).toBeFocused();
  } else {
    const sidebarToggle = page.getByRole('button', { name: '折叠侧边栏' });
    await sidebarToggle.focus();
    await page.keyboard.press('Enter');
    await expect(page.getByRole('button', { name: '展开侧边栏' })).toBeFocused();
  }

  if (width <= 1024) {
    const contextTrigger = page.getByRole('button', { name: '打开上下文面板' });
    await contextTrigger.focus();
    await page.keyboard.press('Enter');
    const contextDrawer = page.getByRole('dialog', { name: '研究上下文' });
    await expect(contextDrawer).toBeVisible();
    await expect.poll(() => contextDrawer.evaluate((drawer) => drawer.contains(document.activeElement))).toBeTruthy();
    await page.keyboard.press('Tab');
    await expect.poll(() => contextDrawer.evaluate((drawer) => drawer.contains(document.activeElement))).toBeTruthy();
    await page.keyboard.press('Escape');
    await expect(contextDrawer).toBeHidden();
    await expect(contextTrigger).toBeFocused();
  }
});

test('前端代理连接本机权威后端', async ({ request }) => {
  const response = await request.get('/api/v1/health');
  expect(response.ok()).toBeTruthy();
  const health = await response.json();
  expect(health.status).toBe('ok');
  expect(health.service).toBe('researchapp-v2');
  expect(health.instance?.data_root_fingerprint).toMatch(/^[a-f0-9]{64}$/);

  const managedRoot = path.resolve(process.env.RESEARCHAPP_DATA_DIR ?? '');
  expect(path.dirname(managedRoot)).toBe(path.resolve(os.tmpdir()));
  expect(path.basename(managedRoot)).toMatch(/^researchapp-e2e-/);
});
