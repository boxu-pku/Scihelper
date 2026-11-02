import { createReadStream, existsSync } from 'node:fs';
import { readFile, stat } from 'node:fs/promises';
import http from 'node:http';
import path from 'node:path';

const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp'
};

function sendJson(response, status, payload) {
  response.writeHead(status, { 'content-type': 'application/json; charset=utf-8' });
  response.end(JSON.stringify(payload));
}

function sendNoContent(response) {
  response.writeHead(204);
  response.end();
}

function sendError(response, status, message) {
  sendJson(response, status, { error: message });
}

async function readJson(request) {
  const chunks = [];
  for await (const chunk of request) {
    chunks.push(chunk);
  }
  const raw = Buffer.concat(chunks).toString('utf8');
  if (!raw.trim()) return {};
  return JSON.parse(raw);
}

function routeParts(url) {
  return url.pathname.split('/').filter(Boolean);
}

function matchId(parts, resource) {
  return parts.length === 3 && parts[0] === 'api' && parts[1] === resource ? parts[2] : null;
}

async function serveStatic(request, response, staticDir) {
  if (!staticDir) {
    sendError(response, 404, 'Not found');
    return;
  }

  const url = new URL(request.url, 'http://localhost');
  const requested = url.pathname === '/' ? '/index.html' : url.pathname;
  const target = path.resolve(staticDir, `.${requested}`);
  const root = path.resolve(staticDir);
  const file = target.startsWith(root) ? target : path.join(root, 'index.html');
  const fallback = path.join(root, 'index.html');
  const candidate = existsSync(file) ? file : fallback;

  try {
    const info = await stat(candidate);
    if (!info.isFile()) {
      sendError(response, 404, 'Not found');
      return;
    }
    const ext = path.extname(candidate);
    response.writeHead(200, { 'content-type': MIME_TYPES[ext] ?? 'application/octet-stream' });
    createReadStream(candidate).pipe(response);
  } catch {
    sendError(response, 404, 'Not found');
  }
}

export async function handleApi({ request, response, store }) {
  const url = new URL(request.url, 'http://localhost');
  const parts = routeParts(url);
  const method = request.method ?? 'GET';

  if (method === 'GET' && url.pathname === '/api/dashboard') {
    sendJson(response, 200, store.getDashboard(url.searchParams.get('today') ?? undefined));
    return;
  }

  if (url.pathname === '/api/settings') {
    if (method === 'GET') {
      sendJson(response, 200, store.getSettings());
      return;
    }
    if (method === 'PUT') {
      sendJson(response, 200, store.updateSettings(await readJson(request)));
      return;
    }
  }

  if (url.pathname === '/api/search' && method === 'GET') {
    sendJson(response, 200, store.search({
      query: url.searchParams.get('q') ?? '',
      type: url.searchParams.get('type') ?? 'all',
      project: url.searchParams.get('project') ?? '',
      tag: url.searchParams.get('tag') ?? '',
      from: url.searchParams.get('from') ?? '',
      to: url.searchParams.get('to') ?? ''
    }));
    return;
  }

  if (url.pathname === '/api/export/markdown' && method === 'POST') {
    sendJson(response, 200, await store.exportMarkdown());
    return;
  }

  if (url.pathname === '/api/export/json' && method === 'POST') {
    sendJson(response, 200, await store.exportJson());
    return;
  }

  if (url.pathname === '/api/backup' && method === 'POST') {
    sendJson(response, 200, await store.createBackup());
    return;
  }

  if (url.pathname === '/api/entries') {
    if (method === 'GET') {
      sendJson(response, 200, store.listEntries());
      return;
    }
    if (method === 'POST') {
      sendJson(response, 201, store.upsertEntry(await readJson(request)));
      return;
    }
  }

  const entryId = matchId(parts, 'entries');
  if (entryId) {
    if (method === 'GET') {
      const entry = store.getEntry(entryId);
      entry ? sendJson(response, 200, entry) : sendError(response, 404, 'Entry not found');
      return;
    }
    if (method === 'PUT') {
      sendJson(response, 200, store.upsertEntry({ ...(await readJson(request)), id: entryId }));
      return;
    }
    if (method === 'DELETE') {
      store.deleteEntry(entryId) ? sendNoContent(response) : sendError(response, 404, 'Entry not found');
      return;
    }
  }

  if (url.pathname === '/api/projects') {
    if (method === 'GET') {
      sendJson(response, 200, store.listProjects());
      return;
    }
    if (method === 'POST') {
      sendJson(response, 201, store.createProject(await readJson(request)));
      return;
    }
  }

  const projectId = matchId(parts, 'projects');
  if (projectId) {
    if (method === 'GET') {
      const item = store.getProject(projectId);
      item ? sendJson(response, 200, item) : sendError(response, 404, 'Project not found');
      return;
    }
    if (method === 'PUT') {
      const item = store.updateProject(projectId, await readJson(request));
      item ? sendJson(response, 200, item) : sendError(response, 404, 'Project not found');
      return;
    }
    if (method === 'DELETE') {
      store.deleteProject(projectId) ? sendNoContent(response) : sendError(response, 404, 'Project not found');
      return;
    }
  }

  if (url.pathname === '/api/tasks') {
    if (method === 'GET') {
      sendJson(response, 200, store.listTasks());
      return;
    }
    if (method === 'POST') {
      sendJson(response, 201, store.createTask(await readJson(request)));
      return;
    }
  }

  const taskId = matchId(parts, 'tasks');
  if (taskId) {
    if (method === 'GET') {
      const item = store.getTask(taskId);
      item ? sendJson(response, 200, item) : sendError(response, 404, 'Task not found');
      return;
    }
    if (method === 'PUT') {
      const item = store.updateTask(taskId, await readJson(request));
      item ? sendJson(response, 200, item) : sendError(response, 404, 'Task not found');
      return;
    }
    if (method === 'DELETE') {
      store.deleteTask(taskId) ? sendNoContent(response) : sendError(response, 404, 'Task not found');
      return;
    }
  }

  if (url.pathname === '/api/attachments') {
    if (method === 'GET') {
      sendJson(response, 200, store.listAttachments());
      return;
    }
    if (method === 'POST') {
      sendJson(response, 201, store.createAttachment(await readJson(request)));
      return;
    }
  }

  if (parts.length === 4 && parts[0] === 'api' && parts[1] === 'attachments' && parts[3] === 'raw') {
    const raw = await store.readAttachment(parts[2]);
    if (!raw) {
      sendError(response, 404, 'Attachment not found');
      return;
    }
    response.writeHead(200, { 'content-type': raw.attachment.fileType });
    response.end(raw.buffer);
    return;
  }

  sendError(response, 404, 'API route not found');
}

export function createHttpServer({ store, staticDir }) {
  return http.createServer(async (request, response) => {
    try {
      if (request.url?.startsWith('/api/')) {
        await handleApi({ request, response, store });
        return;
      }
      await serveStatic(request, response, staticDir);
    } catch (error) {
      const message = error instanceof Error ? error.message : 'Unexpected error';
      sendError(response, 500, message);
    }
  });
}
