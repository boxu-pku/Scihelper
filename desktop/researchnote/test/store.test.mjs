import assert from 'node:assert/strict';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';

import { createStore } from '../server/store.mjs';

async function withStore(fn) {
  const root = await mkdtemp(path.join(os.tmpdir(), 'research-diary-'));
  const store = createStore({ dataDir: root });
  try {
    await fn(store, root);
  } finally {
    store.close();
    await rm(root, { recursive: true, force: true });
  }
}

test('creates entries, projects, and tasks with project relationships', async () => {
  await withStore(async (store) => {
    const project = store.createProject({
      name: 'FLASH 中文手册',
      description: '阅读源码并整理中文说明',
      status: 'active',
      tags: ['FLASH', '手册']
    });

    const entry = store.upsertEntry({
      date: '2026-07-09',
      title: 'Grid 单元阅读',
      content: '今天梳理 FLASH Grid 初始化流程。',
      tags: ['代码阅读', 'Grid'],
      projectIds: [project.id],
      taskIds: []
    });

    const task = store.createTask({
      title: '整理 Grid 初始化流程',
      description: '输出结构化笔记',
      status: 'in_progress',
      priority: 'high',
      dueDate: '2026-07-12',
      projectId: project.id,
      relatedEntryIds: [entry.id]
    });

    const savedEntry = store.getEntry(entry.id);
    const savedTask = store.getTask(task.id);

    assert.deepEqual(savedEntry.projectIds, [project.id]);
    assert.deepEqual(savedTask.relatedEntryIds, [entry.id]);
    assert.equal(savedTask.projectId, project.id);
  });
});

test('dashboard returns today, overdue tasks, recent edits, and backup metadata', async () => {
  await withStore(async (store) => {
    const project = store.createProject({ name: '聚变笔记', description: '', status: 'active', tags: [] });
    store.upsertEntry({
      date: '2026-07-09',
      title: '今日科研记录',
      content: '日记正文',
      tags: [],
      projectIds: [project.id],
      taskIds: []
    });
    store.createTask({
      title: '今天完成公式整理',
      description: '',
      status: 'todo',
      priority: 'medium',
      dueDate: '2026-07-09',
      projectId: project.id,
      relatedEntryIds: []
    });
    store.createTask({
      title: '过期任务',
      description: '',
      status: 'todo',
      priority: 'high',
      dueDate: '2026-07-01',
      projectId: project.id,
      relatedEntryIds: []
    });

    const dashboard = store.getDashboard('2026-07-09');

    assert.equal(dashboard.todayEntry.title, '今日科研记录');
    assert.equal(dashboard.todayTasks.length, 1);
    assert.equal(dashboard.overdueTasks.length, 1);
    assert.ok(dashboard.recentEntries.length >= 1);
    assert.equal(dashboard.lastBackupAt, null);
  });
});

test('search finds entries, projects, tasks, and tags with preview snippets', async () => {
  await withStore(async (store) => {
    const project = store.createProject({
      name: '高能量密度物理',
      description: '冲击压缩实验',
      status: 'active',
      tags: ['HEDP']
    });
    store.upsertEntry({
      date: '2026-07-09',
      title: '劳森判据阅读',
      content: '整理惯性约束聚变中的劳森判据。',
      tags: ['核聚变'],
      projectIds: [project.id],
      taskIds: []
    });
    store.createTask({
      title: '复盘劳森判据推导',
      description: '把公式写进日记',
      status: 'todo',
      priority: 'medium',
      dueDate: '2026-07-10',
      projectId: project.id,
      relatedEntryIds: []
    });

    const results = store.search({ query: '劳森' });

    assert.ok(results.some((item) => item.type === 'entry' && item.title === '劳森判据阅读'));
    assert.ok(results.some((item) => item.type === 'task' && item.title === '复盘劳森判据推导'));
    assert.ok(results.every((item) => item.preview.length > 0));
  });
});

test('exports markdown and json into data-managed directories', async () => {
  await withStore(async (store, root) => {
    store.upsertEntry({
      date: '2026-07-09',
      title: '导出测试',
      content: '## 今日完成\n\n- 完成导出。',
      tags: ['导出'],
      projectIds: [],
      taskIds: []
    });

    const markdownResult = await store.exportMarkdown();
    const jsonResult = await store.exportJson();

    assert.ok(markdownResult.files.some((file) => file.endsWith('2026-07-09.md')));
    assert.ok(jsonResult.file.endsWith('.json'));
    assert.ok(markdownResult.directory.startsWith(path.join(root, 'exports')));
    assert.ok(jsonResult.file.startsWith(path.join(root, 'exports')));

    const jsonText = await readFile(jsonResult.file, 'utf8');
    assert.match(jsonText, /导出测试/);
  });
});

test('backup creates a local snapshot that includes database and attachments folders', async () => {
  await withStore(async (store, root) => {
    const backup = await store.createBackup();

    assert.ok(backup.directory.startsWith(path.join(root, 'backups')));
    assert.ok(existsSync(path.join(backup.directory, 'database.sqlite')));
    assert.ok(existsSync(path.join(backup.directory, 'attachments')));
    assert.equal(store.getSetting('lastBackupAt'), backup.createdAt);
  });
});

