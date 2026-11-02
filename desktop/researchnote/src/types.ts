export type View = 'dashboard' | 'entries' | 'projects' | 'tasks' | 'search' | 'data' | 'settings';

export type ProjectStatus = 'active' | 'paused' | 'done' | 'archived';
export type TaskStatus = 'todo' | 'in_progress' | 'done' | 'paused' | 'cancelled';
export type TaskPriority = 'high' | 'medium' | 'low';

export interface Entry {
  id: string;
  date: string;
  title: string;
  content: string;
  tags: string[];
  projectIds: string[];
  taskIds: string[];
  attachmentIds: string[];
  createdAt: string;
  updatedAt: string;
}

export interface Project {
  id: string;
  name: string;
  description: string;
  status: ProjectStatus;
  tags: string[];
  createdAt: string;
  updatedAt: string;
}

export interface Task {
  id: string;
  title: string;
  description: string;
  status: TaskStatus;
  priority: TaskPriority;
  dueDate: string | null;
  projectId: string | null;
  relatedEntryIds: string[];
  createdAt: string;
  updatedAt: string;
}

export interface Attachment {
  id: string;
  filename: string;
  filePath: string;
  fileType: string;
  size: number;
  linkedEntryIds: string[];
  linkedProjectIds: string[];
  createdAt: string;
  updatedAt: string;
}

export interface Dashboard {
  today: string;
  todayEntry: Entry | null;
  todayTasks: Task[];
  overdueTasks: Task[];
  upcomingTasks: Task[];
  recentEntries: Entry[];
  recentProjects: Project[];
  recentAttachments: Attachment[];
  lastBackupAt: string | null;
}

export interface SearchResult {
  type: 'entry' | 'project' | 'task' | 'attachment';
  id: string;
  title: string;
  date?: string;
  preview: string;
  updatedAt: string;
}

export interface Settings {
  theme: 'light' | 'dark' | 'system';
  editorMode: 'edit' | 'split' | 'preview';
  fontSize: number;
  autosaveInterval: number;
  lastBackupAt: string | null;
}

