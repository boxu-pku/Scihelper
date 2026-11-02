import { expect, test } from '@playwright/test';
import { apiJson, bootstrapLocalApi, waitForRouteReady } from './support';

function normalizeEditorText(value: string): string {
  // CodeMirror exposes each visual line as a block in the accessibility tree,
  // so innerText adds one layout newline around an intentionally blank line.
  return value
    .replace(/\u200b/g, '')
    .replace(/\r\n/g, '\n')
    .replace(/\n{2,}/g, '\n\n')
    .trimEnd();
}

test('@cross-browser 新建 Markdown 文稿会自动保存到本机后端并在刷新后恢复', async ({ page }, testInfo) => {
  const suffix = testInfo.project.name;
  const title = `自动保存闭环 ${suffix}`;
  const markdown = [
    `# ${title}`,
    '',
    '这段内容通过真实写作界面输入，并由本机后端保存。',
    '',
    '- 刷新后标题仍在',
    '- Markdown 正文仍在'
  ].join('\n');

  await waitForRouteReady(page, '/writing', 'AI 写作工作台');
  await expect(page.getByRole('region', { name: 'AI 写作工作台' })).toBeVisible();

  const openLibrary = page.getByRole('button', { name: '打开文稿库' });
  const createDocument = page.getByRole('button', { name: '新建 Markdown 文稿' });
  if (!await createDocument.isVisible()) {
    await expect(openLibrary).toBeVisible();
    await openLibrary.click();
  }
  await expect(createDocument).toBeVisible();
  const createResponsePromise = page.waitForResponse((response) =>
    response.request().method() === 'POST' && new URL(response.url()).pathname === '/api/v1/documents'
  );
  await createDocument.click();
  const createResponse = await createResponsePromise;
  const createBody = await createResponse.text();
  expect(createResponse.ok(), createBody).toBeTruthy();
  const created = JSON.parse(createBody) as { id: string };

  const titleInput = page.getByRole('textbox', { name: '文稿标题' });
  const editor = page.getByRole('textbox', { name: 'Markdown 源码' });
  const saveStatus = page.getByRole('status', { name: '保存状态' });
  await expect(titleInput).toHaveValue('未命名文稿');
  await expect(editor).toBeVisible();
  await expect(saveStatus).toBeVisible();

  await titleInput.fill(title);
  await editor.fill(markdown);
  await expect(saveStatus).toHaveText('本地草稿');
  const autosaveStartedAt = Date.now();
  await expect(saveStatus).toHaveText('已保存', { timeout: 10_000 });
  expect(
    Date.now() - autosaveStartedAt,
    '停止输入后后端自动保存应在 2 秒内完成'
  ).toBeLessThanOrEqual(2_000);

  const restoredDocumentPromise = page.waitForResponse((response) => (
    response.request().method() === 'GET'
    && new URL(response.url()).pathname === `/api/v1/documents/${created.id}`
  ));
  // A same-URL navigation exercises a complete new document while preserving
  // the registered worker, browser storage, and HTTP cache. Firefox can leave
  // Playwright's reload execution context pending after the page is visible.
  await page.goto(page.url(), { waitUntil: 'load' });
  const restoredDocumentResponse = await restoredDocumentPromise;
  expect(
    restoredDocumentResponse.ok(),
    await restoredDocumentResponse.text()
  ).toBeTruthy();

  // Firefox can leave a locator poll pending if it starts while the lazy
  // writing workspace is still mounting. Completion of the selected-document
  // request provides a deterministic rehydration boundary; the assertions
  // below still verify the restored user-facing state.
  await expect(page.locator('section[aria-label="AI 写作工作台"]')).toBeVisible();
  const restoredTitle = page.locator('input[aria-label="文稿标题"]');
  const restoredEditor = page.locator('[role="textbox"][aria-label="Markdown 源码"]');
  await expect(restoredTitle).toHaveValue(title);
  await expect.poll(async () => normalizeEditorText(await restoredEditor.innerText())).toBe(markdown);
  await expect(page.locator('[role="status"][aria-label="保存状态"]')).toHaveText('已保存');
});

test('后端自动保存前异常刷新会从 IndexedDB 草稿恢复且不覆盖正文', async ({ page }, testInfo) => {
  const title = `崩溃恢复闭环 ${testInfo.project.name}`;
  const markdown = `# ${title}\n\n这段文字只等待本地 300ms 草稿镜像，不等待 1.5 秒后端自动保存。`;

  await waitForRouteReady(page, '/writing', 'AI 写作工作台');
  await expect(page.getByRole('region', { name: 'AI 写作工作台' })).toBeVisible();
  const openLibrary = page.getByRole('button', { name: '打开文稿库' });
  const createDocument = page.getByRole('button', { name: '新建 Markdown 文稿' });
  if (!await createDocument.isVisible()) {
    await expect(openLibrary).toBeVisible();
    await openLibrary.click();
  }
  await expect(createDocument).toBeVisible();
  const createResponsePromise = page.waitForResponse((response) =>
    response.request().method() === 'POST' && new URL(response.url()).pathname === '/api/v1/documents'
  );
  await createDocument.click();
  const created = await (await createResponsePromise).json() as { id: string; title: string; content: string };

  const documentPattern = `**/api/v1/documents/${created.id}`;
  let prematurePatchAttempts = 0;
  await page.route(documentPattern, async (route) => {
    if (route.request().method() === 'PATCH') {
      prematurePatchAttempts += 1;
      await route.abort('failed');
      return;
    }
    await route.continue();
  });

  await page.getByRole('textbox', { name: '文稿标题' }).fill(title);
  await page.getByRole('textbox', { name: 'Markdown 源码' }).fill(markdown);
  await expect(page.getByRole('status', { name: '保存状态' })).toHaveText('本地草稿');

  const key = `researchapp:v2:writing-draft:${created.id}`;
  await expect.poll(() => page.evaluate(({ draftKey }) => new Promise<unknown>((resolve, reject) => {
    const open = indexedDB.open('keyval-store');
    open.onerror = () => reject(open.error);
    open.onsuccess = () => {
      const transaction = open.result.transaction('keyval', 'readonly');
      const read = transaction.objectStore('keyval').get(draftKey);
      read.onerror = () => reject(read.error);
      read.onsuccess = () => resolve(read.result);
    };
  }), { draftKey: key })).toMatchObject({
    documentId: created.id,
    title,
    content: markdown
  });

  // The IndexedDB write above is the 300 ms crash-recovery mirror. Confirm
  // that the authoritative server still has the original revision, then
  // begin a complete same-URL navigation before the independent 1.5 s
  // autosave can run.
  await bootstrapLocalApi(page.request);
  const beforeCrash = await apiJson<{ title: string; content: string }>(
    page.request,
    `/api/v1/documents/${created.id}`
  );
  expect(beforeCrash).toMatchObject({ title: created.title, content: created.content });
  expect(prematurePatchAttempts).toBe(0);
  const restoredDocumentPromise = page.waitForResponse((response) => (
    response.request().method() === 'GET'
    && new URL(response.url()).pathname === `/api/v1/documents/${created.id}`
  ));
  // Use the same complete new-document boundary as the autosave recovery
  // scenario above so the IndexedDB recovery assertion observes a stable page.
  await page.goto(page.url(), { waitUntil: 'load' });
  const restoredDocumentResponse = await restoredDocumentPromise;
  expect(
    restoredDocumentResponse.ok(),
    await restoredDocumentResponse.text()
  ).toBeTruthy();

  const recovery = page.locator('.v2-recovery').filter({ hasText: '发现未同步的本地草稿' });
  await expect(recovery).toBeVisible();
  await page.unroute(documentPattern);
  await recovery.getByRole('button', { name: '恢复' }).click();
  await expect(page.getByRole('textbox', { name: '文稿标题' })).toHaveValue(title);
  await expect.poll(async () => normalizeEditorText(
    await page.getByRole('textbox', { name: 'Markdown 源码' }).innerText()
  )).toBe(markdown);

  await expect(page.getByRole('status', { name: '保存状态' })).toHaveText('已保存', {
    timeout: 10_000
  });
});

test('Markdown 编辑器同步输入处理 p95 小于 50ms', async ({ page }, testInfo) => {
  test.skip(testInfo.project.name !== 'chromium-1440', '输入延迟基准只在固定桌面 Chromium 执行。');
  await waitForRouteReady(page, '/writing', 'AI 写作工作台');
  await expect(page.getByRole('region', { name: 'AI 写作工作台' })).toBeVisible();
  const createDocument = page.getByRole('button', { name: '新建 Markdown 文稿' });
  if (!await createDocument.isVisible()) {
    await page.getByRole('button', { name: '打开文稿库' }).click();
  }
  const createResponsePromise = page.waitForResponse((response) =>
    response.request().method() === 'POST' && new URL(response.url()).pathname === '/api/v1/documents'
  );
  await createDocument.click();
  const createResponse = await createResponsePromise;
  expect(createResponse.ok(), await createResponse.text()).toBeTruthy();

  const samples = await page.locator('.cm-content').evaluate((content) => {
    const editable = content as HTMLElement;
    editable.focus();
    const durations: number[] = [];
    for (let index = 0; index < 40; index += 1) {
      const before = editable.textContent?.length ?? 0;
      const startedAt = performance.now();
      const accepted = document.execCommand('insertText', false, index % 2 ? '研' : 'A');
      durations.push(performance.now() - startedAt);
      if (!accepted || (editable.textContent?.length ?? 0) <= before) {
        throw new Error('浏览器没有把基准输入提交给 CodeMirror');
      }
    }
    return durations;
  });
  const ordered = [...samples].sort((left, right) => left - right);
  const p95 = ordered[Math.ceil(ordered.length * 0.95) - 1];
  expect(p95, `CodeMirror 同步输入 p95=${p95.toFixed(2)}ms`).toBeLessThan(50);
});
