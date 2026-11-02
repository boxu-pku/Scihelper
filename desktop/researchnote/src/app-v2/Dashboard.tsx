import { useQuery } from '@tanstack/react-query';
import {
  BookOpen,
  BrainCircuit,
  Database,
  FilePenLine,
  FlaskConical,
  LibraryBig,
  NotebookTabs,
  RefreshCw,
  ShieldCheck,
  TimerReset
} from 'lucide-react';
import { Link } from 'react-router-dom';
import {
  v2Api,
  type BookSummary,
  type Capability,
  type DocumentSummary,
  type KnowledgeBase,
  type Notebook,
  type Question,
  type WorkspaceSummary
} from '../lib/v2';
import { MigrationCenter } from './MigrationCenter';
import { researchAppFetch } from '../lib/researchAppFetch';

type Health = {
  status: string;
  version?: string;
  schema_version?: number;
  data_path?: string;
};

type EntrySummary = { id: string; kind?: string; title?: string; updated_at?: string; created_at?: string };

type RecentItem = {
  id: string;
  title: string;
  kind: string;
  updatedAt: string;
  href: string;
};

async function fetchJson<T>(path: string): Promise<T> {
  const response = await researchAppFetch(path, { headers: { accept: 'application/json' } });
  if (!response.ok) throw new Error(`${response.status} ${response.statusText}`);
  return response.json() as Promise<T>;
}

const WORKFLOWS = [
  {
    to: '/writing',
    icon: FilePenLine,
    eyebrow: 'Co-Writer',
    title: 'AI 写作工作台',
    description: 'Markdown 分栏、选区式 AI、引用轨迹与差异审阅。'
  },
  {
    to: '/knowledge',
    icon: Database,
    eyebrow: 'Knowledge',
    title: '知识中心',
    description: '管理资料、解析任务、索引版本与可回溯引用。'
  },
  {
    to: '/learning',
    icon: BrainCircuit,
    eyebrow: 'Learning Space',
    title: '学习空间',
    description: '把笔记、问题、学习路径与研究方法沉淀为长期资产。'
  },
  {
    to: '/books',
    icon: BookOpen,
    eyebrow: 'Living Book',
    title: '交互式书本',
    description: '从资料生成可编辑、可测验、可对话的研究读本。'
  }
] as const;

export function Dashboard() {
  const health = useQuery({
    queryKey: ['backend-health'],
    queryFn: () => fetchJson<Health>('/api/v1/health'),
    retry: 1,
    refetchInterval: 30_000
  });
  const capabilities = useQuery({
    queryKey: ['capabilities'],
    queryFn: () => v2Api.getCapabilities(),
    retry: 1
  });
  const workspaces = useQuery({
    queryKey: ['dashboard', 'workspaces'],
    queryFn: () => v2Api.listWorkspaces(),
    retry: false
  });
  const entries = useQuery({
    queryKey: ['dashboard', 'entries'],
    queryFn: () => fetchJson<EntrySummary[]>('/api/v1/entries'),
    retry: false
  });
  const documents = useQuery({
    queryKey: ['dashboard', 'documents'],
    queryFn: () => v2Api.listDocuments(),
    retry: false
  });
  const knowledgeBases = useQuery({
    queryKey: ['dashboard', 'knowledge-bases'],
    queryFn: () => v2Api.listKnowledgeBases(),
    retry: false
  });
  const notebooks = useQuery({
    queryKey: ['dashboard', 'notebooks'],
    queryFn: () => v2Api.listNotebooks(),
    retry: false
  });
  const questions = useQuery({
    queryKey: ['dashboard', 'questions'],
    queryFn: () => v2Api.listQuestions(),
    retry: false
  });
  const books = useQuery({
    queryKey: ['dashboard', 'books'],
    queryFn: () => v2Api.listBooks(),
    retry: false
  });

  const readyCount = capabilities.data?.filter((item: Capability) => item.status === 'ready').length ?? 0;
  const backendReady = health.isSuccess && health.data.status === 'ok';
  const sourceCount = knowledgeBases.data?.reduce((sum: number, item: KnowledgeBase) => sum + item.sourceCount, 0) ?? 0;
  const notebookRecordCount = notebooks.data?.reduce((sum: number, item: Notebook) => sum + item.recordCount, 0) ?? 0;
  const bookPageCount = books.data?.reduce((sum: number, item: BookSummary) => sum + item.pageCount, 0) ?? 0;
  const directionActivityCount = workspaces.data?.reduce(
    (sum: number, item: WorkspaceSummary) => sum + item.activityCount,
    0
  ) ?? 0;
  const actionableQuestions = questions.data?.filter((item: Question) => {
    if (!item.answer) return true;
    if (!item.reviewAt) return false;
    return new Date(item.reviewAt).getTime() <= Date.now();
  }).length ?? 0;
  const recentItems: RecentItem[] = [
    ...(entries.data ?? []).map((item: EntrySummary) => ({
      id: item.id,
      title: item.title || '未命名科研记录',
      kind: item.kind || '记录',
      updatedAt: item.updated_at || item.created_at || '',
      href: `/records#entry-${item.id}`
    })),
    ...(documents.data ?? []).map((item: DocumentSummary) => ({
      id: item.id,
      title: item.title,
      kind: '写作',
      updatedAt: item.updatedAt,
      href: `/writing/${item.id}`
    }))
  ].sort((left, right) => right.updatedAt.localeCompare(left.updatedAt)).slice(0, 6);
  const assetQueries = [workspaces, entries, documents, knowledgeBases, notebooks, questions, books];
  const failedAssetQueries = assetQueries.filter((query) => query.isError).length;

  return (
    <div className="v2-dashboard">
      <header className="v2-hero">
        <div>
          <p className="v2-eyebrow">Research Operating System</p>
          <h1>把记录变成可以继续工作的知识</h1>
          <p>
            研究方向是所有内容的项目轴。一次实验或一篇文献，可以继续进入写作、知识检索、学习路径和交互式书本。
          </p>
        </div>
        <div className={`v2-runtime-pill ${backendReady ? 'is-ready' : 'is-offline'}`} role="status">
          {backendReady ? <ShieldCheck size={18} /> : <RefreshCw size={18} />}
          <span>{backendReady ? `本机后端 ${health.data.version ?? `schema ${health.data.schema_version ?? '已就绪'}`}` : '本机后端未连接'}</span>
        </div>
      </header>

      <section className="v2-stat-grid" aria-label="工作台状态">
        <article>
          <FlaskConical aria-hidden="true" />
          <span>项目轴</span>
          <strong>研究方向</strong>
          <small>沿用当前方向绑定与未分类语义</small>
        </article>
        <article>
          <LibraryBig aria-hidden="true" />
          <span>可用能力</span>
          <strong>{capabilities.isSuccess ? readyCount : '—'}</strong>
          <small>模型、解析器与检索引擎独立诊断</small>
        </article>
        <article>
          <Database aria-hidden="true" />
          <span>数据权威源</span>
          <strong>{backendReady ? 'SQLite + 文件仓库' : '等待初始化'}</strong>
          <small>浏览器仅保存草稿与缓存</small>
        </article>
      </section>

      <section className="v2-section-heading">
        <div>
          <p className="v2-eyebrow">Research Pulse</p>
          <h2>研究资产与下一步</h2>
        </div>
        <Link className="v2-text-link" to="/search">检索全部内容</Link>
      </section>

      {failedAssetQueries > 0 && (
        <div className="v2-banner v2-banner--warning" role="status">
          {failedAssetQueries} 个聚合接口暂不可用；其他卡片仍按各自成功结果显示。
        </div>
      )}
      <section className="v2-stat-grid" aria-label="研究资产聚合">
        <article>
          <FlaskConical aria-hidden="true" />
          <span>研究方向 / 方向内活动</span>
          <strong>{workspaces.data?.length ?? '—'} / {workspaces.isSuccess ? directionActivityCount : '—'}</strong>
          <small>{entries.data?.length ?? '—'} 条科研记录；方向删除后内容继续保留</small>
        </article>
        <article>
          <FilePenLine aria-hidden="true" />
          <span>写作文档 / 知识资料</span>
          <strong>{documents.data?.length ?? '—'} / {knowledgeBases.isSuccess ? sourceCount : '—'}</strong>
          <small>均可作为版本化来源继续复用</small>
        </article>
        <article>
          <NotebookTabs aria-hidden="true" />
          <span>Notebook 记录 / 书页</span>
          <strong>{notebooks.isSuccess ? notebookRecordCount : '—'} / {books.isSuccess ? bookPageCount : '—'}</strong>
          <small>学习沉淀与交互式出版资产</small>
        </article>
        <article>
          <TimerReset aria-hidden="true" />
          <span>待答或到期复习</span>
          <strong>{questions.isSuccess ? actionableQuestions : '—'}</strong>
          <small><Link to="/learning?panel=questions">进入 Question Bank</Link></small>
        </article>
      </section>

      <section className="v2-dashboard-activity" aria-label="最近研究活动">
        <div className="v2-section-heading">
          <div><p className="v2-eyebrow">Recent Activity</p><h2>最近继续工作的内容</h2></div>
          <Link className="v2-text-link" to="/records">查看全部记录</Link>
        </div>
        <div className="v2-record-list">
          {recentItems.map((item) => (
            <article key={`${item.kind}:${item.id}`}>
              <span className="v2-record-kind">{item.kind}</span>
              <div><h3>{item.title}</h3><Link className="v2-text-link" to={item.href}>继续工作</Link></div>
              <time>{item.updatedAt ? new Date(item.updatedAt).toLocaleString('zh-CN') : '时间未记录'}</time>
            </article>
          ))}
          {!assetQueries.some((query) => query.isLoading) && recentItems.length === 0 && (
            <p className="v2-empty">还没有研究活动。可从研究记录或写作工作台开始。</p>
          )}
        </div>
      </section>

      <section className="v2-section-heading">
        <div>
          <p className="v2-eyebrow">核心工作流</p>
          <h2>从研究素材到科研产出</h2>
        </div>
        <Link className="v2-text-link" to="/legacy">打开迁移期旧界面</Link>
      </section>

      <section className="v2-workflow-grid">
        {WORKFLOWS.map(({ to, icon: Icon, eyebrow, title, description }) => (
          <Link to={to} className="v2-workflow-card" key={to}>
            <span className="v2-workflow-icon"><Icon aria-hidden="true" /></span>
            <span className="v2-eyebrow">{eyebrow}</span>
            <strong>{title}</strong>
            <p>{description}</p>
            <span className="v2-card-action">进入工作区 <span aria-hidden="true">→</span></span>
          </Link>
        ))}
      </section>

      <MigrationCenter compact />
    </div>
  );
}
