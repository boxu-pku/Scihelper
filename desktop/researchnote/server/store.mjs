import { DatabaseSync } from 'node:sqlite';
import { randomUUID } from 'node:crypto';
import fs from 'node:fs';
import { cp, mkdir, readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';

const DEFAULT_SETTINGS = {
  theme: 'light',
  editorMode: 'split',
  fontSize: 16,
  autosaveInterval: 3000,
  lastBackupAt: null
};

function nowIso() {
  return new Date().toISOString();
}

function toJson(value) {
  return JSON.stringify(value ?? []);
}

function fromJson(value, fallback = []) {
  if (value === null || value === undefined || value === '') return fallback;
  try {
    return JSON.parse(value);
  } catch {
    return fallback;
  }
}

function entryIdForDate(date) {
  return `entry_${date.replaceAll('-', '_')}`;
}

function ensureArray(value) {
  return Array.isArray(value) ? value : [];
}

function slugDateTime() {
  return new Date().toISOString().replaceAll(':', '-').replaceAll('.', '-');
}

function normalizeEntry(row) {
  if (!row) return null;
  return {
    id: row.id,
    date: row.date,
    title: row.title,
    content: row.content,
    tags: fromJson(row.tags),
    projectIds: fromJson(row.project_ids),
    taskIds: fromJson(row.task_ids),
    attachmentIds: fromJson(row.attachment_ids),
    createdAt: row.created_at,
    updatedAt: row.updated_at
  };
}

function normalizeProject(row) {
  if (!row) return null;
  return {
    id: row.id,
    name: row.name,
    description: row.description,
    status: row.status,
    tags: fromJson(row.tags),
    createdAt: row.created_at,
    updatedAt: row.updated_at
  };
}

function normalizeTask(row) {
  if (!row) return null;
  return {
    id: row.id,
    title: row.title,
    description: row.description,
    status: row.status,
    priority: row.priority,
    dueDate: row.due_date,
    projectId: row.project_id,
    relatedEntryIds: fromJson(row.related_entry_ids),
    createdAt: row.created_at,
    updatedAt: row.updated_at
  };
}

function normalizeAttachment(row) {
  if (!row) return null;
  return {
    id: row.id,
    filename: row.filename,
    filePath: row.file_path,
    fileType: row.file_type,
    size: row.size,
    linkedEntryIds: fromJson(row.linked_entry_ids),
    linkedProjectIds: fromJson(row.linked_project_ids),
    createdAt: row.created_at,
    updatedAt: row.updated_at
  };
}

function includesText(values, query) {
  const normalized = query.trim().toLowerCase();
  if (!normalized) return true;
  return values.filter(Boolean).some((value) => String(value).toLowerCase().includes(normalized));
}

function snippet(values, query) {
  const joined = values.filter(Boolean).join(' · ');
  if (!joined) return '无预览';
  const index = joined.toLowerCase().indexOf(query.trim().toLowerCase());
  if (index < 0) return joined.slice(0, 120);
  const start = Math.max(0, index - 28);
  return joined.slice(start, start + 140);
}

export function createStore(options = {}) {
  return new ResearchDiaryStore(options);
}

export class ResearchDiaryStore {
  constructor({ dataDir = path.resolve('data') } = {}) {
    this.dataDir = path.resolve(dataDir);
    this.dbPath = path.join(this.dataDir, 'database.sqlite');
    this.attachmentsDir = path.join(this.dataDir, 'attachments');
    this.exportsDir = path.join(this.dataDir, 'exports');
    this.backupsDir = path.join(this.dataDir, 'backups');

    fs.mkdirSync(this.attachmentsDir, { recursive: true });
    fs.mkdirSync(this.exportsDir, { recursive: true });
    fs.mkdirSync(this.backupsDir, { recursive: true });

    this.db = new DatabaseSync(this.dbPath);
    this.db.exec('PRAGMA foreign_keys = ON;');
    this.#migrate();
    this.#seedSettings();
  }

  #migrate() {
    this.db.exec(`
      CREATE TABLE IF NOT EXISTS entries (
        id TEXT PRIMARY KEY,
        date TEXT NOT NULL UNIQUE,
        title TEXT NOT NULL,
        content TEXT NOT NULL,
        tags TEXT NOT NULL DEFAULT '[]',
        project_ids TEXT NOT NULL DEFAULT '[]',
        task_ids TEXT NOT NULL DEFAULT '[]',
        attachment_ids TEXT NOT NULL DEFAULT '[]',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
      );

      CREATE TABLE IF NOT EXISTS projects (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        description TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'active',
        tags TEXT NOT NULL DEFAULT '[]',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
      );

      CREATE TABLE IF NOT EXISTS tasks (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        description TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'todo',
        priority TEXT NOT NULL DEFAULT 'medium',
        due_date TEXT,
        project_id TEXT,
        related_entry_ids TEXT NOT NULL DEFAULT '[]',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
      );

      CREATE TABLE IF NOT EXISTS attachments (
        id TEXT PRIMARY KEY,
        filename TEXT NOT NULL,
        file_path TEXT NOT NULL,
        file_type TEXT NOT NULL,
        size INTEGER NOT NULL,
        linked_entry_ids TEXT NOT NULL DEFAULT '[]',
        linked_project_ids TEXT NOT NULL DEFAULT '[]',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
      );

      CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
      );
    `);
  }

  #seedSettings() {
    const insert = this.db.prepare('INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)');
    for (const [key, value] of Object.entries(DEFAULT_SETTINGS)) {
      insert.run(key, JSON.stringify(value));
    }
  }

  close() {
    this.db.close();
  }

  getSetting(key) {
    const row = this.db.prepare('SELECT value FROM settings WHERE key = ?').get(key);
    return row ? fromJson(row.value, null) : null;
  }

  setSetting(key, value) {
    this.db.prepare(`
      INSERT INTO settings (key, value)
      VALUES (?, ?)
      ON CONFLICT(key) DO UPDATE SET value = excluded.value
    `).run(key, JSON.stringify(value));
    return value;
  }

  getSettings() {
    const rows = this.db.prepare('SELECT key, value FROM settings').all();
    return Object.fromEntries(rows.map((row) => [row.key, fromJson(row.value, null)]));
  }

  updateSettings(settings) {
    for (const [key, value] of Object.entries(settings)) {
      this.setSetting(key, value);
    }
    return this.getSettings();
  }

  upsertEntry(input) {
    const existing = input.id ? this.getEntry(input.id) : this.getEntryByDate(input.date);
    const timestamp = nowIso();
    const entry = {
      id: input.id ?? existing?.id ?? entryIdForDate(input.date),
      date: input.date,
      title: input.title?.trim() || `${input.date} 科研日记`,
      content: input.content ?? '',
      tags: ensureArray(input.tags),
      projectIds: ensureArray(input.projectIds),
      taskIds: ensureArray(input.taskIds),
      attachmentIds: ensureArray(input.attachmentIds),
      createdAt: existing?.createdAt ?? timestamp,
      updatedAt: timestamp
    };

    this.db.prepare(`
      INSERT INTO entries (id, date, title, content, tags, project_ids, task_ids, attachment_ids, created_at, updated_at)
      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
      ON CONFLICT(id) DO UPDATE SET
        date = excluded.date,
        title = excluded.title,
        content = excluded.content,
        tags = excluded.tags,
        project_ids = excluded.project_ids,
        task_ids = excluded.task_ids,
        attachment_ids = excluded.attachment_ids,
        updated_at = excluded.updated_at
    `).run(
      entry.id,
      entry.date,
      entry.title,
      entry.content,
      toJson(entry.tags),
      toJson(entry.projectIds),
      toJson(entry.taskIds),
      toJson(entry.attachmentIds),
      entry.createdAt,
      entry.updatedAt
    );

    return this.getEntry(entry.id);
  }

  getEntry(id) {
    return normalizeEntry(this.db.prepare('SELECT * FROM entries WHERE id = ?').get(id));
  }

  getEntryByDate(date) {
    return normalizeEntry(this.db.prepare('SELECT * FROM entries WHERE date = ?').get(date));
  }

  listEntries() {
    return this.db.prepare('SELECT * FROM entries ORDER BY date DESC, updated_at DESC').all().map(normalizeEntry);
  }

  deleteEntry(id) {
    const result = this.db.prepare('DELETE FROM entries WHERE id = ?').run(id);
    return result.changes > 0;
  }

  createProject(input) {
    const timestamp = nowIso();
    const id = input.id ?? `project_${randomUUID()}`;
    this.db.prepare(`
      INSERT INTO projects (id, name, description, status, tags, created_at, updated_at)
      VALUES (?, ?, ?, ?, ?, ?, ?)
    `).run(
      id,
      input.name?.trim() || '未命名项目',
      input.description ?? '',
      input.status ?? 'active',
      toJson(input.tags),
      timestamp,
      timestamp
    );
    return this.getProject(id);
  }

  updateProject(id, input) {
    const current = this.getProject(id);
    if (!current) return null;
    this.db.prepare(`
      UPDATE projects
      SET name = ?, description = ?, status = ?, tags = ?, updated_at = ?
      WHERE id = ?
    `).run(
      input.name ?? current.name,
      input.description ?? current.description,
      input.status ?? current.status,
      toJson(input.tags ?? current.tags),
      nowIso(),
      id
    );
    return this.getProject(id);
  }

  getProject(id) {
    return normalizeProject(this.db.prepare('SELECT * FROM projects WHERE id = ?').get(id));
  }

  listProjects() {
    return this.db.prepare('SELECT * FROM projects ORDER BY updated_at DESC').all().map(normalizeProject);
  }

  deleteProject(id) {
    const result = this.db.prepare('DELETE FROM projects WHERE id = ?').run(id);
    return result.changes > 0;
  }

  createTask(input) {
    const timestamp = nowIso();
    const id = input.id ?? `task_${randomUUID()}`;
    this.db.prepare(`
      INSERT INTO tasks (id, title, description, status, priority, due_date, project_id, related_entry_ids, created_at, updated_at)
      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    `).run(
      id,
      input.title?.trim() || '未命名任务',
      input.description ?? '',
      input.status ?? 'todo',
      input.priority ?? 'medium',
      input.dueDate ?? null,
      input.projectId ?? null,
      toJson(input.relatedEntryIds),
      timestamp,
      timestamp
    );
    return this.getTask(id);
  }

  updateTask(id, input) {
    const current = this.getTask(id);
    if (!current) return null;
    this.db.prepare(`
      UPDATE tasks
      SET title = ?, description = ?, status = ?, priority = ?, due_date = ?, project_id = ?, related_entry_ids = ?, updated_at = ?
      WHERE id = ?
    `).run(
      input.title ?? current.title,
      input.description ?? current.description,
      input.status ?? current.status,
      input.priority ?? current.priority,
      input.dueDate ?? current.dueDate,
      input.projectId ?? current.projectId,
      toJson(input.relatedEntryIds ?? current.relatedEntryIds),
      nowIso(),
      id
    );
    return this.getTask(id);
  }

  getTask(id) {
    return normalizeTask(this.db.prepare('SELECT * FROM tasks WHERE id = ?').get(id));
  }

  listTasks() {
    return this.db.prepare("SELECT * FROM tasks ORDER BY COALESCE(due_date, '9999-12-31'), updated_at DESC").all().map(normalizeTask);
  }

  deleteTask(id) {
    const result = this.db.prepare('DELETE FROM tasks WHERE id = ?').run(id);
    return result.changes > 0;
  }

  createAttachment(input) {
    const timestamp = nowIso();
    const id = input.id ?? `attachment_${randomUUID()}`;
    const safeName = path.basename(input.filename || 'attachment.bin');
    const targetDir = path.join(this.attachmentsDir, input.fileType?.split('/')[0] || 'files');
    fs.mkdirSync(targetDir, { recursive: true });
    const target = path.join(targetDir, `${id}_${safeName}`);
    const buffer = Buffer.from(input.dataBase64 ?? '', 'base64');
    fs.writeFileSync(target, buffer);

    this.db.prepare(`
      INSERT INTO attachments (id, filename, file_path, file_type, size, linked_entry_ids, linked_project_ids, created_at, updated_at)
      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    `).run(
      id,
      safeName,
      target,
      input.fileType ?? 'application/octet-stream',
      buffer.byteLength,
      toJson(input.linkedEntryIds),
      toJson(input.linkedProjectIds),
      timestamp,
      timestamp
    );
    return this.getAttachment(id);
  }

  getAttachment(id) {
    return normalizeAttachment(this.db.prepare('SELECT * FROM attachments WHERE id = ?').get(id));
  }

  listAttachments() {
    return this.db.prepare('SELECT * FROM attachments ORDER BY updated_at DESC').all().map(normalizeAttachment);
  }

  async readAttachment(id) {
    const attachment = this.getAttachment(id);
    if (!attachment) return null;
    return {
      attachment,
      buffer: await readFile(attachment.filePath)
    };
  }

  getDashboard(today = new Date().toISOString().slice(0, 10)) {
    const tasks = this.listTasks();
    const active = (task) => !['done', 'cancelled'].includes(task.status);
    return {
      today,
      todayEntry: this.getEntryByDate(today),
      todayTasks: tasks.filter((task) => task.dueDate === today && active(task)),
      overdueTasks: tasks.filter((task) => task.dueDate && task.dueDate < today && active(task)),
      upcomingTasks: tasks.filter((task) => task.dueDate && task.dueDate > today && active(task)).slice(0, 7),
      recentEntries: this.listEntries().slice(0, 8),
      recentProjects: this.listProjects().slice(0, 6),
      recentAttachments: this.listAttachments().slice(0, 6),
      lastBackupAt: this.getSetting('lastBackupAt')
    };
  }

  search(filters = {}) {
    const query = filters.query ?? filters.q ?? '';
    const type = filters.type ?? 'all';
    const project = filters.project ?? '';
    const tag = filters.tag ?? '';
    const from = filters.from ?? '';
    const to = filters.to ?? '';
    const results = [];

    if (type === 'all' || type === 'entry') {
      for (const entry of this.listEntries()) {
        const matchesProject = !project || entry.projectIds.includes(project);
        const matchesTag = !tag || entry.tags.includes(tag);
        const matchesFrom = !from || entry.date >= from;
        const matchesTo = !to || entry.date <= to;
        const haystack = [entry.title, entry.content, entry.date, entry.tags.join(' ')];
        if (matchesProject && matchesTag && matchesFrom && matchesTo && includesText(haystack, query)) {
          results.push({
            type: 'entry',
            id: entry.id,
            title: entry.title,
            date: entry.date,
            preview: snippet(haystack, query),
            updatedAt: entry.updatedAt
          });
        }
      }
    }

    if (type === 'all' || type === 'project') {
      for (const item of this.listProjects()) {
        const haystack = [item.name, item.description, item.status, item.tags.join(' ')];
        if ((!tag || item.tags.includes(tag)) && includesText(haystack, query)) {
          results.push({
            type: 'project',
            id: item.id,
            title: item.name,
            preview: snippet(haystack, query),
            updatedAt: item.updatedAt
          });
        }
      }
    }

    if (type === 'all' || type === 'task') {
      for (const item of this.listTasks()) {
        const haystack = [item.title, item.description, item.status, item.priority, item.dueDate];
        if ((!project || item.projectId === project) && includesText(haystack, query)) {
          results.push({
            type: 'task',
            id: item.id,
            title: item.title,
            date: item.dueDate,
            preview: snippet(haystack, query),
            updatedAt: item.updatedAt
          });
        }
      }
    }

    if (type === 'all' || type === 'attachment') {
      for (const item of this.listAttachments()) {
        const haystack = [item.filename, item.fileType];
        if (includesText(haystack, query)) {
          results.push({
            type: 'attachment',
            id: item.id,
            title: item.filename,
            preview: snippet(haystack, query),
            updatedAt: item.updatedAt
          });
        }
      }
    }

    return results.sort((a, b) => String(b.updatedAt).localeCompare(String(a.updatedAt)));
  }

  async exportMarkdown() {
    const timestamp = slugDateTime();
    const directory = path.join(this.exportsDir, `markdown-${timestamp}`);
    await mkdir(directory, { recursive: true });
    const files = [];
    for (const entry of this.listEntries()) {
      const filename = `${entry.date}.md`;
      const file = path.join(directory, filename);
      const tags = entry.tags.length ? `\n\n标签：${entry.tags.map((item) => `#${item}`).join(' ')}` : '';
      await writeFile(file, `# ${entry.title}\n\n日期：${entry.date}${tags}\n\n${entry.content}\n`, 'utf8');
      files.push(file);
    }
    return { directory, files };
  }

  async exportJson() {
    const timestamp = slugDateTime();
    const directory = path.join(this.exportsDir, `json-${timestamp}`);
    await mkdir(directory, { recursive: true });
    const file = path.join(directory, 'research-diary-export.json');
    const payload = {
      exportedAt: nowIso(),
      entries: this.listEntries(),
      projects: this.listProjects(),
      tasks: this.listTasks(),
      attachments: this.listAttachments(),
      settings: this.getSettings()
    };
    await writeFile(file, JSON.stringify(payload, null, 2), 'utf8');
    return { directory, file };
  }

  async createBackup() {
    const createdAt = nowIso();
    const directory = path.join(this.backupsDir, `backup-${slugDateTime()}`);
    await mkdir(directory, { recursive: true });
    await cp(this.dbPath, path.join(directory, 'database.sqlite'));
    await cp(this.attachmentsDir, path.join(directory, 'attachments'), { recursive: true, force: true });
    await writeFile(path.join(directory, 'manifest.json'), JSON.stringify({ createdAt }, null, 2), 'utf8');
    this.setSetting('lastBackupAt', createdAt);
    return { directory, createdAt };
  }
}
