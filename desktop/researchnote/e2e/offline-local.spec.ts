import { expect, test, type APIRequestContext } from '@playwright/test';
import { apiJson, bootstrapLocalApi, isLoopbackUrl } from './support';

interface WireDocument {
  id: string;
  title: string;
  content: string;
}

interface WireAsset {
  kind: string;
  id: string;
  title: string;
  version: string;
  fingerprint: string;
}

interface WireBook {
  id: string;
  title: string;
  status: string;
  revision: number;
  chapters: Array<{ pages: Array<{ id: string; title: string }> }>;
}

async function seedLocalReadingChain(request: APIRequestContext, suffix: string) {
  await bootstrapLocalApi(request);
  // Retries and repeat-each executions share the same isolated SQLite store.
  // Keep the fixture title unique so a prior seeded document cannot turn an
  // exact search-result assertion into a strict-locator collision.
  const title = `离线科研链 ${suffix}-${Date.now()}`;
  const content = `# ${title}\n\n这是只依赖本机服务的已有写作文档与书本来源。`;
  const document = await apiJson<WireDocument>(request, '/api/v1/documents', {
    method: 'POST',
    data: { title, content }
  });
  const assets = await apiJson<WireAsset[]>(request, '/api/v1/assets');
  const asset = assets.find((item) => item.kind === 'document' && item.id === document.id);
  expect(asset).toBeTruthy();

  const created = await apiJson<{
    book: WireBook;
    proposal: { id: string };
  }>(request, '/api/v1/books', {
    method: 'POST',
    data: {
      title: `${title}读本`,
      audience: '科研学习者',
      goal: '验证断网时的本机连续阅读',
      sourceRefs: [asset]
    }
  });
  const spine = await apiJson<{ id: string }>(request, `/api/v1/books/${created.book.id}/proposal/confirm`, {
    method: 'POST',
    data: { proposalId: created.proposal.id },
    headers: { 'If-Match': `"${created.book.revision}"` }
  });
  const bookWithSpine = await apiJson<WireBook>(request, `/api/v1/books/${created.book.id}`);
  const job = await apiJson<{ id: string }>(request, `/api/v1/books/${created.book.id}/spine/confirm`, {
    method: 'POST',
    data: { spineId: spine.id },
    headers: { 'If-Match': `"${bookWithSpine.revision}"` }
  });
  await expect.poll(async () => {
    const status = await apiJson<{ status: string }>(request, `/api/v1/jobs/${job.id}`);
    return status.status;
  }, { timeout: 15_000 }).toBe('completed');
  const book = await apiJson<WireBook>(request, `/api/v1/books/${created.book.id}`);
  expect(book.status).toBe('ready');
  expect(book.chapters.flatMap((chapter) => chapter.pages).length).toBeGreaterThan(0);
  return { title, content, document, book };
}

test('禁止所有非 loopback 网络时，已有文档、搜索、书本阅读和导出仍可用', async ({ page, request }, testInfo) => {
  const seeded = await seedLocalReadingChain(request, testInfo.project.name);
  const externalAttempts: string[] = [];
  await page.route('**/*', async (route) => {
    const url = route.request().url();
    if (isLoopbackUrl(url)) {
      await route.continue();
      return;
    }
    externalAttempts.push(url);
    await route.abort('internetdisconnected');
  });

  await page.goto(`/writing/${seeded.document.id}`);
  await expect(page.getByRole('textbox', { name: '文稿标题' })).toHaveValue(seeded.title);
  const downloadPromise = page.waitForEvent('download');
  await page.getByRole('button', { name: '导出 Markdown' }).click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toContain('离线科研链');
  const stream = await download.createReadStream();
  const chunks: Buffer[] = [];
  for await (const chunk of stream) chunks.push(Buffer.from(chunk));
  expect(Buffer.concat(chunks).toString('utf8')).toBe(seeded.content);

  await page.goto('/search');
  await page.getByRole('textbox', { name: '全局搜索关键词' }).fill(seeded.title);
  await page.getByRole('button', { name: '搜索', exact: true }).click();
  await expect(page.getByRole('heading', { name: seeded.title, exact: true })).toBeVisible();

  await page.goto(`/books/${seeded.book.id}`);
  await expect(page.locator('.v2-toolbar__title strong')).toHaveText(`${seeded.title}读本`);
  await expect(page.locator('.v2-book-page h1').first()).toBeVisible();

  await page.goto('/sync');
  await expect(page.getByRole('button', { name: '创建备份' })).toBeVisible();
  expect(externalAttempts, '离线门禁期间不应尝试访问任何非 loopback URL').toEqual([]);
});
