import assert from 'node:assert/strict';
import { mkdtemp, rm } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';

import { handleApi } from '../server/http.mjs';
import { createStore } from '../server/store.mjs';

async function withApi(fn) {
  const root = await mkdtemp(path.join(os.tmpdir(), 'research-diary-api-'));
  const store = createStore({ dataDir: root });
  try {
    await fn((url, options) => callApi(store, url, options), store, root);
  } finally {
    store.close();
    await rm(root, { recursive: true, force: true });
  }
}

async function callApi(store, url, options = {}) {
  const body = options.body ?? '';
  const request = {
    url,
    method: options.method ?? 'GET',
    async *[Symbol.asyncIterator]() {
      if (body) yield Buffer.from(body);
    }
  };
  let status = 0;
  let text = '';
  const response = {
    writeHead(code) {
      status = code;
    },
    end(chunk = '') {
      text += Buffer.isBuffer(chunk) ? chunk.toString('utf8') : String(chunk);
    }
  };
  await handleApi({ request, response, store });
  return {
    response: { status },
    body: text ? JSON.parse(text) : null
  };
}

test('entry API creates and returns a persisted diary entry', async () => {
  await withApi(async (requestJson) => {
    const created = await requestJson('/api/entries', {
      method: 'POST',
      body: JSON.stringify({
        date: '2026-07-09',
        title: '接口测试日记',
        content: '通过 HTTP API 保存。',
        tags: ['API'],
        projectIds: [],
        taskIds: []
      })
    });

    assert.equal(created.response.status, 201);
    assert.equal(created.body.title, '接口测试日记');

    const listed = await requestJson('/api/entries');
    assert.equal(listed.response.status, 200);
    assert.equal(listed.body[0].title, '接口测试日记');
  });
});

test('search, export, backup, and settings APIs return actionable JSON', async () => {
  await withApi(async (requestJson) => {
    await requestJson('/api/projects', {
      method: 'POST',
      body: JSON.stringify({ name: 'API 项目', description: '搜索验证', status: 'active', tags: ['接口'] })
    });
    await requestJson('/api/entries', {
      method: 'POST',
      body: JSON.stringify({
        date: '2026-07-10',
        title: '搜索接口验证',
        content: '搜索关键字：等离子体。',
        tags: ['搜索'],
        projectIds: [],
        taskIds: []
      })
    });

    const search = await requestJson(`/api/search?q=${encodeURIComponent('等离子体')}`);
    const markdown = await requestJson('/api/export/markdown', { method: 'POST', body: '{}' });
    const backup = await requestJson('/api/backup', { method: 'POST', body: '{}' });
    const settings = await requestJson('/api/settings', {
      method: 'PUT',
      body: JSON.stringify({ theme: 'dark', fontSize: 18 })
    });

    assert.equal(search.response.status, 200);
    assert.ok(search.body.some((item) => item.title === '搜索接口验证'));
    assert.equal(markdown.response.status, 200);
    assert.ok(markdown.body.files.length >= 1);
    assert.equal(backup.response.status, 200);
    assert.ok(backup.body.directory.includes('backups'));
    assert.equal(settings.body.theme, 'dark');
    assert.equal(settings.body.fontSize, 18);
  });
});
