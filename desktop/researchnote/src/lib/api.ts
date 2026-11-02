import type { Dashboard, Entry, Project, SearchResult, Settings, Task } from '../types';

async function json<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(path, {
    ...options,
    headers: {
      'content-type': 'application/json',
      ...(options.headers ?? {})
    }
  });
  if (!response.ok) {
    const text = await response.text();
    throw new Error(text || `Request failed: ${response.status}`);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export const api = {
  dashboard: (today?: string) => json<Dashboard>(`/api/dashboard${today ? `?today=${today}` : ''}`),
  entries: () => json<Entry[]>('/api/entries'),
  saveEntry: (entry: Partial<Entry> & { date: string }) =>
    json<Entry>(entry.id ? `/api/entries/${entry.id}` : '/api/entries', {
      method: entry.id ? 'PUT' : 'POST',
      body: JSON.stringify(entry)
    }),
  deleteEntry: (id: string) => json<void>(`/api/entries/${id}`, { method: 'DELETE' }),
  projects: () => json<Project[]>('/api/projects'),
  createProject: (project: Partial<Project>) =>
    json<Project>('/api/projects', { method: 'POST', body: JSON.stringify(project) }),
  updateProject: (project: Project) =>
    json<Project>(`/api/projects/${project.id}`, { method: 'PUT', body: JSON.stringify(project) }),
  deleteProject: (id: string) => json<void>(`/api/projects/${id}`, { method: 'DELETE' }),
  tasks: () => json<Task[]>('/api/tasks'),
  createTask: (task: Partial<Task>) => json<Task>('/api/tasks', { method: 'POST', body: JSON.stringify(task) }),
  updateTask: (task: Task) => json<Task>(`/api/tasks/${task.id}`, { method: 'PUT', body: JSON.stringify(task) }),
  deleteTask: (id: string) => json<void>(`/api/tasks/${id}`, { method: 'DELETE' }),
  search: (params: URLSearchParams) => json<SearchResult[]>(`/api/search?${params.toString()}`),
  exportMarkdown: () => json<{ directory: string; files: string[] }>('/api/export/markdown', { method: 'POST', body: '{}' }),
  exportJson: () => json<{ directory: string; file: string }>('/api/export/json', { method: 'POST', body: '{}' }),
  backup: () => json<{ directory: string; createdAt: string }>('/api/backup', { method: 'POST', body: '{}' }),
  settings: () => json<Settings>('/api/settings'),
  updateSettings: (settings: Partial<Settings>) =>
    json<Settings>('/api/settings', { method: 'PUT', body: JSON.stringify(settings) }),
  uploadAttachment: (payload: {
    filename: string;
    fileType: string;
    dataBase64: string;
    linkedEntryIds?: string[];
    linkedProjectIds?: string[];
  }) => json<{ id: string; filename: string }>('/api/attachments', { method: 'POST', body: JSON.stringify(payload) })
};

