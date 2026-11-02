import {
  ChevronRight,
  Eye,
  FileText,
  Folder,
  FolderOpen,
  LoaderCircle,
  RefreshCw,
  RotateCcw,
  Trash2
} from 'lucide-react';
import {
  useMemo,
  useRef,
  useState,
  type KeyboardEvent
} from 'react';
import type { KnowledgeSource } from '../../lib/v2';
import { formatBytes } from './useAsyncResource';

type FolderNode = {
  kind: 'folder';
  key: string;
  name: string;
  path: string;
  children: SourceTreeNode[];
};

type FileNode = {
  kind: 'file';
  key: string;
  name: string;
  path: string;
  source: KnowledgeSource;
};

export type SourceTreeNode = FolderNode | FileNode;

type VisibleTreeRow = {
  node: SourceTreeNode;
  level: number;
  parentPath?: string;
};

export interface KnowledgeSourceTreeProps {
  sources: KnowledgeSource[];
  busy: string;
  pendingDeleteId: string;
  onPreview(source: KnowledgeSource): void;
  onRetry(source: KnowledgeSource): void;
  onReplace(source: KnowledgeSource, file?: File): void;
  onRequestDelete(sourceId: string): void;
  onConfirmDelete(sourceId: string): void;
  onCancelDelete(): void;
}

const statusLabel: Record<KnowledgeSource['status'], string> = {
  uploaded: '等待解析',
  parsing: '解析中',
  ready: '可用',
  error: '解析失败'
};

function safeDisplaySegments(source: KnowledgeSource): string[] {
  const path = (source.logicalPath || source.filename).trim();
  const segments = path.split('/');
  if (
    !path ||
    path.startsWith('/') ||
    path.startsWith('\\') ||
    path.includes('\\') ||
    path.includes('\0') ||
    /^[A-Za-z]:/.test(path) ||
    segments.some((segment) => !segment || segment === '.' || segment === '..')
  ) {
    return [source.filename || source.id];
  }
  return segments;
}

function sortTree(nodes: SourceTreeNode[]): SourceTreeNode[] {
  return nodes
    .map((node) => node.kind === 'folder'
      ? { ...node, children: sortTree(node.children) }
      : node)
    .sort((left, right) => {
      if (left.kind !== right.kind) return left.kind === 'folder' ? -1 : 1;
      return left.name.localeCompare(right.name, 'zh-CN', {
        numeric: true,
        sensitivity: 'base'
      });
    });
}

export function buildKnowledgeSourceTree(sources: KnowledgeSource[]): SourceTreeNode[] {
  const root: FolderNode = {
    kind: 'folder',
    key: 'folder:',
    name: '',
    path: '',
    children: []
  };
  const folders = new Map<string, FolderNode>([['', root]]);

  for (const source of sources) {
    const segments = safeDisplaySegments(source);
    let parent = root;
    let parentPath = '';
    for (const segment of segments.slice(0, -1)) {
      const path = parentPath ? `${parentPath}/${segment}` : segment;
      let folder = folders.get(path);
      if (!folder) {
        folder = {
          kind: 'folder',
          key: `folder:${path}`,
          name: segment,
          path,
          children: []
        };
        folders.set(path, folder);
        parent.children.push(folder);
      }
      parent = folder;
      parentPath = path;
    }
    const name = segments.at(-1) || source.filename;
    const path = parentPath ? `${parentPath}/${name}` : name;
    parent.children.push({
      kind: 'file',
      key: `source:${source.id}`,
      name,
      path,
      source
    });
  }
  return sortTree(root.children);
}

function countFiles(node: SourceTreeNode): number {
  return node.kind === 'file'
    ? 1
    : node.children.reduce((total, child) => total + countFiles(child), 0);
}

function flattenVisibleRows(
  nodes: SourceTreeNode[],
  collapsed: ReadonlySet<string>,
  level = 1,
  parentPath?: string
): VisibleTreeRow[] {
  const rows: VisibleTreeRow[] = [];
  for (const node of nodes) {
    rows.push({ node, level, ...(parentPath ? { parentPath } : {}) });
    if (node.kind === 'folder' && !collapsed.has(node.path)) {
      rows.push(...flattenVisibleRows(node.children, collapsed, level + 1, node.path));
    }
  }
  return rows;
}

export function KnowledgeSourceTree({
  sources,
  busy,
  pendingDeleteId,
  onPreview,
  onRetry,
  onReplace,
  onRequestDelete,
  onConfirmDelete,
  onCancelDelete
}: KnowledgeSourceTreeProps) {
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set());
  const tree = useMemo(() => buildKnowledgeSourceTree(sources), [sources]);
  const rows = useMemo(() => flattenVisibleRows(tree, collapsed), [tree, collapsed]);
  const nodeRefs = useRef(new Map<string, HTMLButtonElement>());

  function toggleFolder(path: string, forceExpanded?: boolean) {
    setCollapsed((current) => {
      const next = new Set(current);
      const shouldExpand = forceExpanded ?? next.has(path);
      if (shouldExpand) next.delete(path);
      else next.add(path);
      return next;
    });
  }

  function focusRow(index: number) {
    const row = rows[Math.max(0, Math.min(rows.length - 1, index))];
    if (row) nodeRefs.current.get(row.node.key)?.focus();
  }

  function handleTreeKey(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    const row = rows[index];
    if (!row) return;
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      focusRow(index + 1);
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      focusRow(index - 1);
    } else if (event.key === 'Home') {
      event.preventDefault();
      focusRow(0);
    } else if (event.key === 'End') {
      event.preventDefault();
      focusRow(rows.length - 1);
    } else if (event.key === 'ArrowRight' && row.node.kind === 'folder') {
      event.preventDefault();
      if (collapsed.has(row.node.path)) toggleFolder(row.node.path, true);
      else focusRow(index + 1);
    } else if (event.key === 'ArrowLeft') {
      event.preventDefault();
      if (row.node.kind === 'folder' && !collapsed.has(row.node.path)) {
        toggleFolder(row.node.path, false);
        return;
      }
      if (!row.parentPath) return;
      const parentIndex = rows.findIndex(
        ({ node }) => node.kind === 'folder' && node.path === row.parentPath
      );
      if (parentIndex >= 0) focusRow(parentIndex);
    }
  }

  return (
    <div className="v2-source-tree-wrap" role="region" aria-label="知识库资料树，可横向滚动">
      <table
        className="v2-table v2-source-tree"
        role="treegrid"
        aria-label="知识库资料与解析状态"
        aria-rowcount={Math.max(1, rows.length) + 1}
      >
        <thead>
          <tr role="row">
            <th role="columnheader" scope="col">文件</th>
            <th role="columnheader" scope="col">状态</th>
            <th role="columnheader" scope="col">版本</th>
            <th role="columnheader" scope="col">大小/页数</th>
            <th role="columnheader" scope="col">操作</th>
          </tr>
        </thead>
        <tbody>
          {!rows.length && (
            <tr role="row">
              <td role="gridcell" colSpan={5} className="v2-source-tree__empty">
                暂无资料
              </td>
            </tr>
          )}
          {rows.map((row, index) => {
            const { node, level } = row;
            if (node.kind === 'folder') {
              const expanded = !collapsed.has(node.path);
              return (
                <tr
                  key={node.key}
                  role="row"
                  aria-level={level}
                  aria-expanded={expanded}
                  className="v2-source-tree__folder-row"
                >
                  <td role="gridcell">
                    <button
                      ref={(element) => {
                        if (element) nodeRefs.current.set(node.key, element);
                        else nodeRefs.current.delete(node.key);
                      }}
                      className="v2-source-tree__node"
                      type="button"
                      style={{ paddingInlineStart: `${8 + (level - 1) * 22}px` }}
                      onClick={() => toggleFolder(node.path)}
                      onKeyDown={(event) => handleTreeKey(event, index)}
                      aria-label={`${expanded ? '折叠' : '展开'}文件夹 ${node.path}`}
                    >
                      <ChevronRight
                        className={`v2-source-tree__chevron ${expanded ? 'is-expanded' : ''}`}
                        aria-hidden="true"
                      />
                      {expanded
                        ? <FolderOpen aria-hidden="true" />
                        : <Folder aria-hidden="true" />}
                      <strong>{node.name}</strong>
                    </button>
                  </td>
                  <td role="gridcell">{countFiles(node)} 个文件</td>
                  <td role="gridcell">—</td>
                  <td role="gridcell">—</td>
                  <td role="gridcell">—</td>
                </tr>
              );
            }

            const { source } = node;
            return (
              <tr key={node.key} role="row" aria-level={level}>
                <td role="gridcell">
                  <button
                    ref={(element) => {
                      if (element) nodeRefs.current.set(node.key, element);
                      else nodeRefs.current.delete(node.key);
                    }}
                    className="v2-source-tree__node"
                    type="button"
                    style={{ paddingInlineStart: `${8 + (level - 1) * 22}px` }}
                    onClick={() => {
                      if (source.status === 'ready') onPreview(source);
                    }}
                    onKeyDown={(event) => handleTreeKey(event, index)}
                    aria-label={`资料 ${node.path}`}
                  >
                    <span className="v2-source-tree__spacer" aria-hidden="true" />
                    <FileText aria-hidden="true" />
                    <span>
                      <strong>{node.name}</strong>
                      {source.error && <small>{source.error}</small>}
                    </span>
                  </button>
                </td>
                <td role="gridcell">
                  <span className={`v2-status is-${source.status}`}>
                    {source.status === 'parsing' && <LoaderCircle aria-hidden="true" />}
                    {statusLabel[source.status]}
                  </span>
                </td>
                <td role="gridcell" title={source.versionId}>{source.versionId}</td>
                <td role="gridcell">
                  {formatBytes(source.size)}
                  {source.pageCount ? ` · ${source.pageCount} 页` : ''}
                </td>
                <td role="gridcell">
                  {pendingDeleteId === source.id ? (
                    <div
                      className="v2-inline-confirm v2-inline-confirm--compact"
                      role="alert"
                    >
                      <span>删除后需重建相关索引。</span>
                      <button
                        className="v2-button v2-button--danger"
                        type="button"
                        onClick={() => onConfirmDelete(source.id)}
                        disabled={busy === `delete:${source.id}`}
                      >
                        确认删除
                      </button>
                      <button
                        className="v2-button v2-button--quiet"
                        type="button"
                        onClick={onCancelDelete}
                        disabled={Boolean(busy)}
                      >
                        取消
                      </button>
                    </div>
                  ) : (
                    <div className="v2-inline-actions">
                      {source.status === 'ready' && (
                        <button
                          className="v2-button v2-button--quiet"
                          type="button"
                          onClick={() => onPreview(source)}
                          aria-label={`预览固定版本 ${node.path}`}
                        >
                          <Eye />预览
                        </button>
                      )}
                      {source.status === 'error' && (
                        <button
                          className="v2-button v2-button--quiet"
                          type="button"
                          onClick={() => onRetry(source)}
                          disabled={busy === `retry:${source.id}`}
                          aria-label={`重试解析 ${node.path}`}
                        >
                          <RotateCcw />重试
                        </button>
                      )}
                      <label
                        className="v2-button v2-button--quiet"
                      >
                        <RefreshCw />
                        {busy === `replace:${source.id}` ? '替换中…' : '替换'}
                        <input
                          className="v2-visually-hidden"
                          type="file"
                          accept=".pdf,.md,.markdown,.txt"
                          aria-label={`替换 ${node.path}，保留逻辑文件夹`}
                          disabled={Boolean(busy)}
                          onChange={(event) => {
                            onReplace(source, event.target.files?.[0]);
                            event.target.value = '';
                          }}
                        />
                      </label>
                      <button
                        className="v2-icon-button v2-icon-button--danger"
                        type="button"
                        onClick={() => onRequestDelete(source.id)}
                        disabled={Boolean(busy)}
                        aria-label={`删除 ${node.path}`}
                      >
                        <Trash2 />
                      </button>
                    </div>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
