import { expect, test } from '@playwright/test';
import { apiJson, bootstrapLocalApi } from './support';

interface RuntimeHealth {
  instance: {
    data_root_fingerprint: string;
    boot_id: string;
  };
  worker: {
    enabled: boolean;
    running: boolean;
    last_error: string | null;
  };
}

interface WireBook {
  id: string;
  revision: number;
  status: string;
  chapters: Array<{ pages: Array<{ id: string }> }>;
}

test('受管本机后端真实重启后，文稿与运行中书本任务均可恢复', async ({ page, request }, testInfo) => {
  test.setTimeout(90_000);
  test.skip(testInfo.project.name !== 'chromium-1440', '持久化重启只需在一个受管 Chromium 项目执行。');
  const controlUrl = process.env.RESEARCHAPP_E2E_CONTROL_URL;
  const controlToken = process.env.RESEARCHAPP_E2E_CONTROL_TOKEN;
  expect(controlUrl).toMatch(/^http:\/\/127\.0\.0\.1:\d+\/restart$/);
  expect(controlToken).toMatch(/^[a-f0-9]{64}$/);

  await bootstrapLocalApi(request);
  const suffix = `${Date.now()}-${testInfo.workerIndex}`;
  const title = `重启恢复 ${suffix}`;
  const content = `# ${title}\n\n该内容在受管 API 进程退出并重新启动后仍应存在。`;
  const document = await apiJson<{ id: string; title: string; content: string }>(request, '/api/v1/documents', {
    method: 'POST',
    data: { title, content }
  });
  const assets = await apiJson<Array<{
    kind: string;
    id: string;
    title: string;
    version: string;
    fingerprint: string;
  }>>(request, '/api/v1/assets');
  const documentAsset = assets.find((asset) =>
    asset.kind === 'document' && asset.id === document.id
  );
  expect(documentAsset).toBeTruthy();
  if (!documentAsset) throw new Error('document AssetRef was not exposed');

  const created = await apiJson<{
    book: WireBook;
    proposal: { id: string };
  }>(request, '/api/v1/books', {
    method: 'POST',
    data: {
      title: `重启任务读本 ${suffix}`,
      audience: '科研学习者',
      goal: '验证运行中的书本编译任务可在真实进程重启后恢复',
      sourceRefs: [documentAsset]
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
  const withSpine = await apiJson<WireBook>(
    request,
    `/api/v1/books/${created.book.id}`
  );
  const job = await apiJson<{ id: string; status: string }>(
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
  ).status, {
    timeout: 5_000,
    intervals: [50, 100, 200]
  }).toBe('running');

  const beforeHealth = await apiJson<RuntimeHealth>(request, '/api/v1/health');
  expect(beforeHealth.worker).toMatchObject({ enabled: true, running: true });
  expect(beforeHealth.instance.boot_id).toMatch(/^[a-f0-9]{32}$/);

  const restarted = await request.post(controlUrl!, {
    headers: { 'x-researchapp-e2e-token': controlToken! },
    timeout: 45_000
  });
  expect(restarted.ok(), await restarted.text()).toBeTruthy();
  const processEvidence = await restarted.json() as {
    status: string;
    previousPid: number;
    currentPid: number;
    previousBootId: string;
    currentBootId: string;
  };
  expect(processEvidence.status).toBe('ready');
  expect(processEvidence.previousPid).toBeGreaterThan(0);
  expect(processEvidence.currentPid).toBeGreaterThan(0);
  expect(processEvidence.currentPid).not.toBe(processEvidence.previousPid);
  expect(processEvidence.previousBootId).toBe(beforeHealth.instance.boot_id);
  expect(processEvidence.currentBootId).toMatch(/^[a-f0-9]{32}$/);
  expect(processEvidence.currentBootId).not.toBe(processEvidence.previousBootId);

  await bootstrapLocalApi(request);
  const afterHealth = await apiJson<RuntimeHealth>(request, '/api/v1/health');
  expect(afterHealth.instance.data_root_fingerprint).toBe(beforeHealth.instance.data_root_fingerprint);
  expect(afterHealth.instance.boot_id).toBe(processEvidence.currentBootId);
  expect(afterHealth.worker).toMatchObject({
    enabled: true,
    running: true,
    last_error: null
  });
  await expect.poll(async () => (
    await apiJson<{ status: string }>(request, `/api/v1/jobs/${job.id}`)
  ).status, { timeout: 20_000 }).toBe('completed');
  const compiledBook = await apiJson<WireBook>(
    request,
    `/api/v1/books/${created.book.id}`
  );
  expect(compiledBook.status).toBe('ready');
  expect(compiledBook.chapters.flatMap((chapter) => chapter.pages).length).toBeGreaterThan(0);

  const recovered = await apiJson<{ id: string; title: string; content: string }>(
    request,
    `/api/v1/documents/${document.id}`
  );
  expect(recovered).toMatchObject({ id: document.id, title, content });

  await page.goto(`/writing/${document.id}`);
  await expect(page.getByRole('textbox', { name: '文稿标题' })).toHaveValue(title);
  await expect.poll(async () => (await page.getByRole('textbox', { name: 'Markdown 源码' }).innerText()).trimEnd())
    .toContain('该内容在受管 API 进程退出并重新启动后仍应存在。');
});
