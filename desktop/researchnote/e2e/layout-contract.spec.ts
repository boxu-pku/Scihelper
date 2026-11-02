import { expect, test } from '@playwright/test';
import { expectNoHorizontalOverflow } from './support';

const EXPECTED_LAYOUT = {
  'chromium-1440': { viewport: 1440, sidebar: 248, main: 872, context: 320, bottomNav: 'none', contentPadding: 32 },
  'chromium-1024': { viewport: 1024, sidebar: 248, main: 776, context: 320, bottomNav: 'none', contentPadding: 32 },
  'chromium-768': { viewport: 768, sidebar: 320, main: 768, context: 320, bottomNav: 'grid', contentPadding: 16 },
  'chromium-390': { viewport: 390, sidebar: 320, main: 390, context: 390, bottomNav: 'grid', contentPadding: 12 }
} as const;

test('四档科研工作台 DOM、令牌与关键布局符合可审计文本契约', async ({ page }, testInfo) => {
  const expected = EXPECTED_LAYOUT[testInfo.project.name as keyof typeof EXPECTED_LAYOUT];
  if (!expected) {
    test.skip(true, '文本布局契约只对 Chromium 四档发布矩阵生效。');
    return;
  }

  await page.goto('/workbench');
  await expect(page.getByRole('heading', { name: '把记录变成可以继续工作的知识' })).toBeVisible();
  await expectNoHorizontalOverflow(page);

  const contract = await page.evaluate(() => {
    const root = document.querySelector<HTMLElement>('.ra-workbench')!;
    const sidebar = document.querySelector<HTMLElement>('.ra-workbench__sidebar')!;
    const main = document.querySelector<HTMLElement>('.ra-workbench__main')!;
    const context = document.querySelector<HTMLElement>('.ra-workbench__context-panel')!;
    const content = document.querySelector<HTMLElement>('.ra-workbench__content')!;
    const bottomNav = document.querySelector<HTMLElement>('.ra-workbench__mobile-bottom-nav')!;
    const style = getComputedStyle(root);
    return {
      viewport: window.innerWidth,
      theme: root.dataset.workbenchTheme,
      colors: {
        background: style.getPropertyValue('--ra-bg').trim().toLowerCase(),
        card: style.getPropertyValue('--ra-card').trim().toLowerCase(),
        text: style.getPropertyValue('--ra-text').trim().toLowerCase(),
        border: style.getPropertyValue('--ra-border').trim().toLowerCase(),
        primary: style.getPropertyValue('--ra-primary').trim().toLowerCase(),
        science: style.getPropertyValue('--ra-science').trim().toLowerCase()
      },
      fontFamily: style.fontFamily,
      sidebar: Math.round(sidebar.getBoundingClientRect().width),
      sidebarPosition: getComputedStyle(sidebar).position,
      main: Math.round(main.getBoundingClientRect().width),
      contextHidden: context.getAttribute('aria-hidden'),
      bottomNav: getComputedStyle(bottomNav).display,
      contentPadding: Math.round(Number.parseFloat(getComputedStyle(content).paddingLeft))
    };
  });

  expect(contract.viewport).toBe(expected.viewport);
  expect(contract.theme).toBe('lab');
  expect(contract.colors).toEqual({
    background: '#f5f7fa',
    card: '#ffffff',
    text: '#172033',
    border: '#dce2ea',
    primary: '#335cff',
    science: '#0f8b8d'
  });
  expect(contract.fontFamily).toContain('PingFang SC');
  expect(contract.sidebar).toBe(expected.sidebar);
  expect(contract.sidebarPosition).toBe(expected.viewport <= 768 ? 'fixed' : 'relative');
  expect(contract.main).toBe(expected.main);
  expect(contract.contextHidden).toBe(expected.viewport >= 1025 ? 'false' : 'true');
  expect(contract.bottomNav).toBe(expected.bottomNav);
  expect(contract.contentPadding).toBe(expected.contentPadding);
  await testInfo.attach(`workbench-${testInfo.project.name}.png`, {
    body: await page.screenshot({ fullPage: true, animations: 'disabled' }),
    contentType: 'image/png'
  });

  if (testInfo.project.name === 'chromium-1440') {
    const readingFontLoaded = await page.evaluate(async () => {
      await document.fonts.load('400 16px "Noto Serif SC"', '科研知识读本');
      await document.fonts.load('700 16px "Noto Serif SC"', '交互式书本');
      return document.fonts.check('400 16px "Noto Serif SC"', '科研知识读本')
        && document.fonts.check('700 16px "Noto Serif SC"', '交互式书本');
    });
    expect(readingFontLoaded, '自托管简中阅读字体应由本机应用资源加载').toBeTruthy();
  }

  if (expected.viewport <= 1024) {
    await page.getByRole('button', { name: '打开上下文面板' }).click();
    const drawer = page.getByRole('dialog', { name: '研究上下文' });
    await expect(drawer).toBeVisible();
    expect(Math.round((await drawer.boundingBox())?.width ?? 0)).toBe(expected.context);
    await page.keyboard.press('Escape');
  } else {
    const context = page.locator('.ra-workbench__context-panel');
    expect(Math.round((await context.boundingBox())?.width ?? 0)).toBe(expected.context);
  }
});
