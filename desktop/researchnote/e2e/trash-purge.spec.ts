import { expect, test } from '@playwright/test';
import { apiJson, bootstrapLocalApi } from './support';

interface WireDocumentSummary {
  id: string;
  title: string;
  deleted_at?: string | null;
}

test('全局回收站经两步精确确认后物理删除文稿且不调用原生 confirm', async ({
  page,
  request
}, testInfo) => {
  test.skip(testInfo.project.name !== 'chromium-1440', '永久清理只在主发布 Chromium 执行一次。');
  await bootstrapLocalApi(request);

  const nativeDialogs: Array<{ type: string; message: string }> = [];
  page.on('dialog', async (dialog) => {
    nativeDialogs.push({ type: dialog.type(), message: dialog.message() });
    await dialog.accept();
  });

  const title = `全局回收站物理清理 ${Date.now()}`;
  const created = await apiJson<WireDocumentSummary>(request, '/api/v1/documents', {
    method: 'POST',
    data: {
      title,
      content: `# ${title}\n\n该文稿只用于验证软删除后的显式物理清理。`
    }
  });

  await page.goto(`/writing/${created.id}`);
  await expect(page.getByRole('region', { name: 'AI 写作工作台' })).toBeVisible();
  await expect(page.getByRole('textbox', { name: '文稿标题' })).toHaveValue(title);
  await page.getByRole('button', { name: '删除当前文稿' }).click();
  const softDeleteResponsePromise = page.waitForResponse((response) => (
    response.request().method() === 'DELETE'
    && new URL(response.url()).pathname === `/api/v1/documents/${created.id}`
  ));
  await page.getByRole('button', { name: '确认删除', exact: true }).click();
  const softDeleteResponse = await softDeleteResponsePromise;
  expect(softDeleteResponse.ok(), await softDeleteResponse.text()).toBeTruthy();

  const softDeleted = await apiJson<WireDocumentSummary[]>(
    request,
    '/api/v1/documents?include_deleted=true'
  );
  expect(softDeleted).toContainEqual(expect.objectContaining({
    id: created.id,
    title,
    deleted_at: expect.any(String)
  }));

  await page.goto('/sync');
  await expect(
    page.getByRole('main', { name: '工作区内容' })
      .getByRole('heading', { name: '同步与备份', exact: true })
  ).toBeVisible();
  const purgeCard = page.locator('.v2-trash-empty-card');
  await expect(purgeCard.getByText('直接回收项')).toBeVisible();

  await purgeCard.getByRole('button', { name: '进入永久清理确认', exact: true }).click();
  const confirmation = purgeCard.getByRole('group', { name: '永久清空回收站确认' });
  await expect(confirmation).toBeVisible();

  const phrase = await confirmation.locator('code').textContent();
  expect(phrase).toBe('永久清空回收站');
  const phraseInput = confirmation.getByRole('textbox', { name: '输入确认短语' });
  const purgeButton = confirmation.getByRole('button', { name: '永久清空回收站', exact: true });
  await expect(purgeButton).toBeDisabled();
  await phraseInput.fill(`${phrase} `);
  await expect(purgeButton).toBeDisabled();
  await phraseInput.fill(phrase);
  await expect(purgeButton).toBeEnabled();

  const purgeResponsePromise = page.waitForResponse((response) => (
    response.request().method() === 'POST'
    && new URL(response.url()).pathname === '/api/v1/trash/empty'
  ));
  await purgeButton.click();
  const purgeResponse = await purgeResponsePromise;
  expect(purgeResponse.ok(), await purgeResponse.text()).toBeTruthy();
  const purgeResult = await purgeResponse.json() as {
    database: { tables: Record<string, number> };
    remaining: { trashRows: number };
  };
  expect(purgeResult.database.tables.documents).toBeGreaterThanOrEqual(1);
  expect(purgeResult.remaining.trashRows).toBe(0);
  await expect(page.getByRole('status')).toContainText('回收站已永久清理');
  await expect(purgeCard.getByRole('button', { name: '回收站为空', exact: true })).toBeDisabled();

  await expect.poll(async () => {
    const allDocuments = await apiJson<WireDocumentSummary[]>(
      request,
      '/api/v1/documents?include_deleted=true'
    );
    return allDocuments.some((document) => document.id === created.id);
  }).toBe(false);
  await expect.poll(async () => {
    const trash = await apiJson<WireDocumentSummary[]>(request, '/api/v1/documents/trash');
    return trash.some((document) => document.id === created.id);
  }).toBe(false);
  expect(nativeDialogs, '应用内两步确认不能退化为原生 confirm/alert/prompt').toEqual([]);
});
