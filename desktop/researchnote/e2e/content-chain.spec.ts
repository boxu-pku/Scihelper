import { expect, test, type APIRequestContext } from '@playwright/test';
import {
  apiJson,
  bootstrapLocalApi,
  expectNoBlockingAxeIssues,
  expectNoHorizontalOverflow
} from './support';

interface WireKnowledgeBase {
  id: string;
  revision: number;
}

interface WireKnowledgeSource {
  id: string;
  versionId: string;
  status: string;
}

interface WireAsset {
  kind: string;
  id: string;
  title: string;
  version: string;
  fingerprint: string;
  anchor?: Record<string, unknown>;
}

interface WireBook {
  id: string;
  revision: number;
  status: string;
  chapters: Array<{ pages: Array<{ id: string }> }>;
}

async function uploadMarkdown(
  request: APIRequestContext,
  knowledgeBase: WireKnowledgeBase,
  filename: string,
  content: string
): Promise<WireKnowledgeSource> {
  const response = await request.post(`/api/v1/knowledge-bases/${knowledgeBase.id}/sources`, {
    headers: { 'If-Match': `"${knowledgeBase.revision}"` },
    multipart: {
      file: {
        name: filename,
        mimeType: 'text/markdown',
        buffer: Buffer.from(content, 'utf8')
      }
    }
  });
  const body = await response.text();
  expect(response.ok(), `upload source: ${response.status()} ${body}`).toBeTruthy();
  return JSON.parse(body) as WireKnowledgeSource;
}

async function seedInteractiveBook(request: APIRequestContext) {
  await bootstrapLocalApi(request);
  const suffix = Date.now();
  const filename = `可追溯来源-${suffix}.md`;
  const knowledgeBase = await apiJson<WireKnowledgeBase>(request, '/api/v1/knowledge-bases', {
    method: 'POST',
    data: { name: `交互书本验收-${suffix}`, description: '真实浏览器内容链验收' }
  });
  const uploaded = await uploadMarkdown(
    request,
    knowledgeBase,
    filename,
    '# 固定版本来源\n\n冲击波速度与状态方程分析必须保留来源版本、页内笔记和复习记录。'
  );

  await expect.poll(async () => {
    const source = await apiJson<WireKnowledgeSource>(
      request,
      `/api/v1/knowledge-bases/${knowledgeBase.id}/sources/${uploaded.id}`
    );
    return source.status;
  }, { timeout: 15_000 }).toBe('ready');
  const source = await apiJson<WireKnowledgeSource>(
    request,
    `/api/v1/knowledge-bases/${knowledgeBase.id}/sources/${uploaded.id}`
  );
  const assets = await apiJson<WireAsset[]>(request, '/api/v1/assets');
  const sourceAsset = assets.find((asset) => asset.kind === 'knowledge_source' && asset.id === source.id);
  expect(sourceAsset, 'ready knowledge source should be exposed as a versioned AssetRef').toBeTruthy();

  const created = await apiJson<{
    book: WireBook;
    proposal: { id: string };
  }>(request, '/api/v1/books', {
    method: 'POST',
    data: {
      title: `交互式科研读本-${suffix}`,
      audience: '科研学习者',
      goal: '验证 12 类区块、持久互动和固定来源预览',
      sourceRefs: [sourceAsset]
    }
  });
  const spine = await apiJson<{ id: string }>(
    request,
    `/api/v1/books/${created.book.id}/proposal/confirm`,
    {
      method: 'POST',
      data: { proposalId: created.proposal.id },
      headers: { 'If-Match': `"${created.book.revision}"` }
    }
  );
  const withSpine = await apiJson<WireBook>(request, `/api/v1/books/${created.book.id}`);
  const job = await apiJson<{ id: string }>(
    request,
    `/api/v1/books/${created.book.id}/spine/confirm`,
    {
      method: 'POST',
      data: { spineId: spine.id },
      headers: { 'If-Match': `"${withSpine.revision}"` }
    }
  );
  await expect.poll(async () => (
    await apiJson<{ status: string }>(request, `/api/v1/jobs/${job.id}`)
  ).status, { timeout: 20_000 }).toBe('completed');
  const book = await apiJson<WireBook>(request, `/api/v1/books/${created.book.id}`);
  expect(book.status).toBe('ready');
  expect(book.chapters.flatMap((chapter) => chapter.pages).length).toBeGreaterThan(0);
  return { book, filename, sourceVersionId: source.versionId };
}

test('写作区可直接固定研究方向中的科研记录，并在刷新后继续作为 AI 来源', async ({
  page,
  request
}, testInfo) => {
  test.skip(testInfo.project.name !== 'chromium-1440', '写作来源闭环只需在主发布浏览器执行一次。');
  await bootstrapLocalApi(request);
  const suffix = Date.now();
  const workspace = await apiJson<{ id: string }>(request, '/api/v1/workspaces', {
    method: 'POST',
    data: { name: `方向来源验收-${suffix}`, description: '写作来源绑定验收' }
  });
  const entry = await apiJson<{ id: string; title: string }>(request, '/api/v1/entries', {
    method: 'POST',
    data: {
      workspace_id: workspace.id,
      kind: 'experiment',
      title: `定向实验记录-${suffix}`,
      content: { markdown: '实验条件、观测结果与误差边界均已记录。' }
    }
  });
  const document = await apiJson<{ id: string }>(request, '/api/v1/documents', {
    method: 'POST',
    data: { title: `来源绑定文稿-${suffix}`, content: '# 待写结论\n\n选择实验记录后再生成提案。' }
  });
  const catalog = await apiJson<WireAsset[]>(request, '/api/v1/assets');
  expect(catalog).toContainEqual(expect.objectContaining({
    kind: 'entry',
    id: entry.id,
    title: entry.title
  }));

  await page.goto(`/writing/${document.id}`);
  await expect(page.getByRole('textbox', { name: '文稿标题' })).toHaveValue(`来源绑定文稿-${suffix}`);
  const researchAssets = page
    .getByRole('tabpanel', { name: 'AI' })
    .locator('summary')
    .filter({ hasText: '研究资料' });
  await researchAssets.click();
  const sourceCheckbox = page.getByRole('checkbox', { name: new RegExp(entry.title) });
  await expect(sourceCheckbox).toBeVisible();
  await sourceCheckbox.check();
  await expect(page.getByRole('button', { name: '生成提案', exact: true })).toBeDisabled();

  const saveResponse = page.waitForResponse((response) =>
    response.request().method() === 'PATCH'
    && new URL(response.url()).pathname === `/api/v1/documents/${document.id}`
  );
  await page.getByRole('button', { name: '保存来源版本' }).click();
  expect((await saveResponse).ok()).toBeTruthy();
  await expect(page.getByText(/已固定 1 个写作来源/)).toBeVisible();

  const persisted = await apiJson<{ assets: WireAsset[] }>(
    request,
    `/api/v1/documents/${document.id}`
  );
  expect(persisted.assets).toEqual([
    expect.objectContaining({ kind: 'entry', id: entry.id, title: entry.title })
  ]);

  await page.reload();
  await researchAssets.click();
  await expect(page.getByRole('checkbox', { name: new RegExp(entry.title) })).toBeChecked();
});

test('真实内容链贯通固定来源、12 类区块、持久测验/闪卡/笔记与回收站', async ({
  page,
  request
}, testInfo) => {
  test.setTimeout(90_000);
  test.skip(testInfo.project.name !== 'chromium-1440', '深度交互闭环只需在主发布浏览器执行一次。');
  const seeded = await seedInteractiveBook(request);
  const note = `页内核对记录 ${Date.now()}`;

  await page.goto(`/books/${seeded.book.id}`);
  await expect(page.locator('.v2-book-block')).toHaveCount(12);
  const renderedTypes = await page.locator('.v2-book-block select').evaluateAll((selects) =>
    selects.map((select) => (select as HTMLSelectElement).value).sort()
  );
  expect(renderedTypes).toEqual([
    'callout', 'code', 'deep_reading', 'flashcard', 'formula', 'heading',
    'image', 'mermaid', 'quiz', 'text', 'timeline', 'user_note'
  ]);

  const quiz = page.locator('.v2-book-block.is-quiz');
  await quiz.locator('.v2-quiz > button').first().click();
  await expect(quiz.getByRole('status')).toContainText('回答正确');

  const flashcard = page.locator('.v2-book-block.is-flashcard');
  await flashcard.getByRole('button', { name: '熟悉', exact: true }).click();
  await expect(flashcard.getByText(/熟悉度 5\/5/)).toBeVisible();

  await page.getByRole('textbox', { name: '新页内笔记' }).fill(note);
  await page.getByRole('button', { name: /保存笔记/ }).click();
  await expect(page.locator('.v2-page-note textarea')).toHaveValue(note);

  await page.reload();
  await expect(page.locator('.v2-book-block')).toHaveCount(12);
  await expect(page.locator('.v2-book-block.is-quiz').getByRole('status')).toContainText('回答正确');
  await expect(page.locator('.v2-book-block.is-flashcard').getByText(/熟悉度 5\/5/)).toBeVisible();
  await expect(page.locator('.v2-page-note textarea')).toHaveValue(note);

  const sourceAnchorButton = page.locator('.v2-book-block.is-text footer button').first();
  await sourceAnchorButton.click();
  const preview = page.getByRole('dialog', { name: '区块来源' });
  await expect(preview).toBeVisible();
  await expect(preview.getByText(seeded.filename, { exact: true })).toBeVisible();
  await expect(preview.getByText(seeded.sourceVersionId, { exact: false })).toBeVisible();
  await expect(preview.getByText('冲击波速度与状态方程分析', { exact: false })).toBeVisible();
  const closePreview = preview.getByRole('button', { name: '关闭来源预览' });
  await expect(closePreview).toBeFocused();
  await page.keyboard.press('Shift+Tab');
  await expect.poll(() => preview.evaluate((dialog) => dialog.contains(document.activeElement))).toBeTruthy();
  await page.keyboard.press('Escape');
  await expect(preview).toBeHidden();
  await expect(sourceAnchorButton).toBeFocused();

  const callout = page.locator('.v2-book-block.is-callout');
  await callout.hover();
  await callout.getByRole('button', { name: '移入区块回收站' }).click();
  await callout.getByRole('button', { name: '移入回收站', exact: true }).click();
  await expect(page.locator('.v2-book-block.is-callout')).toHaveCount(0);
  const trash = page.getByRole('region', { name: '区块回收站' });
  await expect(trash).toBeVisible();
  await trash.getByRole('button', { name: '恢复' }).click();
  await expect(page.locator('.v2-book-block.is-callout')).toHaveCount(1);

  await expectNoBlockingAxeIssues(page, `/books/${seeded.book.id}`);
});

test('390px 书本区块工具栏无需悬停且满足触控与无横向溢出要求', async ({
  page,
  request
}, testInfo) => {
  test.setTimeout(90_000);
  test.skip(testInfo.project.name !== 'chromium-390', '移动端触控契约只在 390px 发布视口执行。');
  const seeded = await seedInteractiveBook(request);

  await page.goto(`/books/${seeded.book.id}`);
  await expect(page.locator('.v2-book-block')).toHaveCount(12);
  await expectNoHorizontalOverflow(page);

  const toolbar = page.locator('.v2-book-block__tools').first();
  await expect(toolbar).toBeVisible();
  await expect(toolbar.locator('select')).toBeVisible();
  const controlSizes = await toolbar.locator('button, select').evaluateAll((controls) =>
    controls.map((control) => {
      const rect = control.getBoundingClientRect();
      return { width: rect.width, height: rect.height };
    })
  );
  expect(controlSizes.length).toBeGreaterThan(0);
  expect(controlSizes.every(({ width, height }) => width >= 44 && height >= 44)).toBeTruthy();

  await toolbar.locator('select').selectOption('callout');
  await expect(page.locator('.v2-book-block').first()).toHaveClass(/is-callout/);
  await expectNoHorizontalOverflow(page);
});
