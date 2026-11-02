import {
  expect,
  type APIRequestContext,
  type Page,
  type Request
} from '@playwright/test';
import axe from 'axe-core';

const API_IDLE_QUIET_MS = 200;

function isFiniteLocalApiRequest(request: Request): boolean {
  const url = new URL(request.url());
  return url.pathname.startsWith('/api/v1/')
    && !url.pathname.endsWith('/events');
}

export interface LocalApiActivity {
  waitForIdle: (options?: { timeout?: number }) => Promise<void>;
  dispose: () => void;
}

/**
 * Observe one navigation before it starts, then wait until every finite local
 * API request has settled and React has stopped scheduling dependent queries.
 */
export function observeLocalApiActivity(page: Page): LocalApiActivity {
  const pending = new Set<Request>();
  let lastActivityAt = Date.now();

  const onRequest = (request: Request) => {
    if (!isFiniteLocalApiRequest(request)) return;
    pending.add(request);
    lastActivityAt = Date.now();
  };
  const onSettled = (request: Request) => {
    if (!pending.delete(request)) return;
    lastActivityAt = Date.now();
  };
  page.on('request', onRequest);
  page.on('requestfinished', onSettled);
  page.on('requestfailed', onSettled);

  return {
    waitForIdle: async ({ timeout = 15_000 } = {}) => {
      await expect.poll(
        () => pending.size === 0 && Date.now() - lastActivityAt >= API_IDLE_QUIET_MS,
        {
          message: '本机 API 请求应全部结束，且不再派生新的页面查询',
          timeout,
          intervals: [25, 50, 100, 200]
        }
      ).toBe(true);
    },
    dispose: () => {
      page.off('request', onRequest);
      page.off('requestfinished', onSettled);
      page.off('requestfailed', onSettled);
    }
  };
}

export async function bootstrapLocalApi(request: APIRequestContext): Promise<void> {
  const response = await request.get('/api/v1/session');
  expect(response.ok(), await response.text()).toBeTruthy();
}

export async function apiJson<T>(
  request: APIRequestContext,
  path: string,
  options: { method?: string; data?: unknown; headers?: Record<string, string> } = {}
): Promise<T> {
  const response = await request.fetch(path, {
    method: options.method,
    data: options.data,
    headers: options.headers
  });
  const body = await response.text();
  expect(response.ok(), `${options.method ?? 'GET'} ${path}: ${response.status()} ${body}`).toBeTruthy();
  return JSON.parse(body) as T;
}

export async function expectNoHorizontalOverflow(page: Page): Promise<void> {
  const overflow = await page.evaluate(() => ({
    body: document.body.scrollWidth - document.body.clientWidth,
    root: document.documentElement.scrollWidth - document.documentElement.clientWidth
  }));
  expect(overflow.body).toBeLessThanOrEqual(1);
  expect(overflow.root).toBeLessThanOrEqual(1);
}

export interface BlockingAxeIssue {
  id: string;
  impact: string | null;
  help: string;
  nodes: Array<{ target: unknown; summary: string | undefined }>;
}

export async function scanBlockingAxeIssues(page: Page): Promise<BlockingAxeIssue[]> {
  await page.addScriptTag({ content: axe.source });
  const result = await page.evaluate(async () => {
    const axeApi = (window as unknown as { axe: typeof axe }).axe;
    return axeApi.run(document, { resultTypes: ['violations'] });
  });
  return result.violations
    .filter((violation) => violation.impact === 'critical' || violation.impact === 'serious')
    .map((violation) => ({
      id: violation.id,
      impact: violation.impact,
      help: violation.help,
      nodes: violation.nodes.map((node) => ({ target: node.target, summary: node.failureSummary }))
    }));
}

export async function expectNoBlockingAxeIssues(page: Page, route: string): Promise<void> {
  const blocking = await scanBlockingAxeIssues(page);
  expect(blocking, `${route} axe serious/critical violations:\n${JSON.stringify(blocking, null, 2)}`).toEqual([]);
}

export async function waitForRouteReady(page: Page, path: string, heading: string): Promise<void> {
  const apiActivity = observeLocalApiActivity(page);
  try {
    await page.goto(path);
    await expect(page.getByRole('main', { name: '工作区内容' })).toBeVisible();
    await expect(page.getByRole('heading', { name: heading, exact: true }).first()).toBeVisible();
    await expect(page.locator('.v2-route-loading')).toBeHidden();
    await apiActivity.waitForIdle();
  } finally {
    apiActivity.dispose();
  }
}

export function isLoopbackUrl(raw: string): boolean {
  const hostname = new URL(raw).hostname;
  return hostname === '127.0.0.1' || hostname === 'localhost' || hostname === '::1';
}
