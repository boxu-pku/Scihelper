import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query';
import { lazy, Suspense, useEffect, useMemo, useState } from 'react';
import {
  BrowserRouter,
  Navigate,
  NavLink,
  Route,
  Routes,
  useLocation,
  useNavigate,
  useParams
} from 'react-router-dom';
import { BookOpen, Database, FilePenLine, FlaskConical, GraduationCap, Keyboard, ShieldCheck } from 'lucide-react';
import { WorkbenchShell, WORKBENCH_ROUTES, type WorkbenchNavLinkRenderProps } from '../workbench';
import {
  v2Api,
  type AssetKind,
  type AssetRef,
  type Citation,
  type SourceAnchor
} from '../lib/v2';
import { researchAppFetch } from '../lib/researchAppFetch';
import {
  KnowledgeSourcePreviewDialog,
  previewTargetFromAnchor,
  previewTargetFromCitation,
  type KnowledgePreviewTarget
} from '../features/v2/KnowledgeSourcePreviewDialog';
import { Dashboard } from './Dashboard';
import { DirectionsPage, RecordsPage, SearchPage, SettingsPage, SyncBackupPage } from './CorePages';
import { LegacyReadOnlySnapshot } from './LegacyReadOnlySnapshot';
import './app-v2.css';

const WritingWorkspace = lazy(async () => ({
  default: (await import('../features/v2/WritingWorkspace')).WritingWorkspace
}));
const KnowledgeCenter = lazy(async () => ({
  default: (await import('../features/v2/KnowledgeCenter')).KnowledgeCenter
}));
const LearningSpace = lazy(async () => ({
  default: (await import('../features/v2/LearningSpace')).LearningSpace
}));
const InteractiveBooks = lazy(async () => ({
  default: (await import('../features/v2/InteractiveBooks')).InteractiveBooks
}));

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 15_000,
      retry: 1,
      refetchOnWindowFocus: false
    },
    mutations: { retry: 0 }
  }
});

function renderNavLink({ to, className, children, onClick, ...rest }: WorkbenchNavLinkRenderProps) {
  return (
    <NavLink
      to={to}
      className={className}
      onClick={onClick}
      aria-current={rest['aria-current']}
      aria-disabled={rest['aria-disabled']}
      tabIndex={rest.tabIndex}
    >
      {children}
    </NavLink>
  );
}

const routeTitles: Array<[string, string, string]> = [
  ['/writing', 'AI 写作工作台', '产出学习'],
  ['/knowledge', '知识中心', '产出学习'],
  ['/books', '交互式书本', '产出学习'],
  ['/learning', '学习空间', '产出学习'],
  ['/directions', '研究方向', '日常科研'],
  ['/records', '日程与研究记录', '日常科研'],
  ['/search', '全局搜索', '工具'],
  ['/sync', '同步与备份', '工具'],
  ['/settings', '设置', '工具']
];

function PageContext({ path }: { path: string }) {
  const content = path.startsWith('/writing')
    ? { icon: FilePenLine, title: '写作保护', text: 'AI 建议在接受前不会覆盖正文；基础修订变化后建议自动失效。' }
    : path.startsWith('/knowledge')
      ? { icon: Database, title: '索引安全', text: '新索引完成并显式激活前，旧版本继续提供检索。' }
      : path.startsWith('/books')
        ? { icon: BookOpen, title: '来源边界', text: '书本和 Page Chat 只使用明确选择的版本化资料。' }
        : path.startsWith('/learning')
          ? { icon: GraduationCap, title: '学习顺序', text: '待答问题优先，其次到期复习，再进入首个未掌握目标。' }
          : { icon: ShieldCheck, title: '本机数据', text: '用户数据保存在本机后端；浏览器只保存短期草稿与缓存。' };
  const Icon = content.icon;
  return (
    <div className="v2-context-card">
      <Icon aria-hidden="true" />
      <strong>{content.title}</strong>
      <p>{content.text}</p>
      <hr />
      <span><Keyboard size={16} /> Cmd/Ctrl + K：全局搜索</span>
    </div>
  );
}

export async function loadAssetRefs(): Promise<AssetRef[]> {
  const response = await researchAppFetch('/api/v1/assets', { headers: { accept: 'application/json' } });
  if (!response.ok) throw new Error(`版本化来源请求失败（HTTP ${response.status}）`);
  const payload = await response.json();
  return Array.isArray(payload) ? payload : payload.items ?? [];
}

export function WritingRoute() {
  const { documentId } = useParams();
  const assets = useQuery({ queryKey: ['asset-refs'], queryFn: loadAssetRefs });
  return (
    <WritingWorkspace
      initialDocumentId={documentId}
      availableAssets={assets.data ?? []}
      assetsLoading={assets.isLoading}
      assetsError={assets.error instanceof Error ? assets.error.message : undefined}
    />
  );
}

function KnowledgeRoute() {
  const { knowledgeBaseId } = useParams();
  const location = useLocation();
  const sourceId = new URLSearchParams(location.search).get('source') ?? undefined;
  return <KnowledgeCenter initialKnowledgeBaseId={knowledgeBaseId} initialSourceId={sourceId} />;
}

export function bookSourceKind(
  assets: AssetRef[], sourceId: string, supplied?: AssetKind
): AssetKind | undefined {
  return supplied ?? assets.find((asset) => asset.id === sourceId)?.kind;
}

export function BookRoute() {
  const { bookId } = useParams();
  const location = useLocation();
  const assets = useQuery({ queryKey: ['asset-refs'], queryFn: loadAssetRefs });
  const [previewTarget, setPreviewTarget] = useState<KnowledgePreviewTarget>();
  const availableAssets = assets.data ?? [];

  function openCitation(citation: Citation, asset?: AssetRef) {
    setPreviewTarget(previewTargetFromCitation({
      ...citation,
      sourceKind: bookSourceKind(availableAssets, citation.anchor.sourceId, citation.sourceKind)
    }, asset));
  }

  function openAnchor(
    anchor: SourceAnchor,
    label?: string,
    sourceKind?: AssetKind,
    asset?: AssetRef
  ) {
    setPreviewTarget(previewTargetFromAnchor(
      anchor,
      bookSourceKind(availableAssets, anchor.sourceId, sourceKind),
      label,
      asset
    ));
  }

  return (
    <>
      <InteractiveBooks
        initialBookId={bookId}
        initialPageId={new URLSearchParams(location.search).get('page') ?? undefined}
        availableAssets={availableAssets}
        onOpenCitation={openCitation}
        onOpenSourceAnchor={openAnchor}
      />
      <KnowledgeSourcePreviewDialog
        api={v2Api}
        target={previewTarget}
        onClose={() => setPreviewTarget(undefined)}
      />
    </>
  );
}

export function LearningRoute() {
  const location = useLocation();
  const assets = useQuery({ queryKey: ['asset-refs'], queryFn: loadAssetRefs });
  const requestedPanel = new URLSearchParams(location.search).get('panel');
  const search = new URLSearchParams(location.search);
  const learningPanels = new Set(['notebooks', 'questions', 'qa', 'mastery', 'personas', 'skills']);
  const initialPanel = learningPanels.has(requestedPanel ?? '')
    ? requestedPanel as 'notebooks' | 'questions' | 'qa' | 'mastery' | 'personas' | 'skills'
    : 'notebooks';
  return (
    <LearningSpace
      availableAssets={assets.data ?? []}
      assetsLoading={assets.isLoading}
      assetsError={assets.error instanceof Error ? assets.error.message : undefined}
      initialPanel={initialPanel}
      initialNotebookId={search.get('notebook') ?? undefined}
      initialRecordId={search.get('record') ?? undefined}
      initialQuestionId={search.get('question') ?? undefined}
      initialSessionId={search.get('session') ?? undefined}
      initialMasteryPathId={search.get('path') ?? undefined}
      initialPersonaId={search.get('persona') ?? undefined}
      initialSkillId={search.get('skill') ?? undefined}
    />
  );
}

function NotFound() {
  return (
    <div className="v2-not-found">
      <FlaskConical aria-hidden="true" />
      <h1>没有找到这个工作区</h1>
      <p>入口可能已迁移。返回工作台后可从统一导航重新进入。</p>
      <NavLink className="v2-button primary" to="/workbench">返回工作台</NavLink>
    </div>
  );
}

function WorkbenchRoutes() {
  const location = useLocation();
  const navigate = useNavigate();
  const legacyTheme = useMemo(() => {
    try {
      return window.localStorage.getItem('academicResearchTheme');
    } catch {
      return null;
    }
  }, []);
  const routeMeta = useMemo(
    () => routeTitles.find(([prefix]) => location.pathname.startsWith(prefix)) ?? ['', '科研工作台', 'ResearchApp'],
    [location.pathname]
  );

  useEffect(() => {
    const openGlobalSearch = (event: KeyboardEvent) => {
      if (event.key.toLowerCase() !== 'k' || (!event.metaKey && !event.ctrlKey) || event.altKey) return;
      event.preventDefault();
      navigate('/search');
    };
    window.addEventListener('keydown', openGlobalSearch);
    return () => window.removeEventListener('keydown', openGlobalSearch);
  }, [navigate]);

  if (location.pathname.startsWith('/legacy')) {
    return <LegacyReadOnlySnapshot />;
  }

  const showContext = ['/workbench', '/directions', '/records'].some((prefix) => location.pathname.startsWith(prefix));
  return (
    <WorkbenchShell
      activeRoute={location.pathname}
      eyebrow={routeMeta[2]}
      title={routeMeta[1]}
      renderNavLink={renderNavLink}
      defaultSidebarCollapsed={false}
      defaultContextPanelOpen={showContext}
      legacyTheme={legacyTheme}
      contextTitle="研究上下文"
      contextPanel={showContext ? <PageContext path={location.pathname} /> : undefined}
      brandRoute={WORKBENCH_ROUTES.dashboard}
    >
      <Suspense fallback={<div className="v2-route-loading" role="status">正在载入工作区…</div>}>
        <Routes>
          <Route path="/" element={<Navigate to="/workbench" replace />} />
          <Route path="/workbench" element={<Dashboard />} />
          <Route path="/directions" element={<DirectionsPage />} />
          <Route path="/records" element={<RecordsPage />} />
          <Route path="/writing" element={<WritingRoute />} />
          <Route path="/writing/:documentId" element={<WritingRoute />} />
          <Route path="/knowledge" element={<KnowledgeCenter />} />
          <Route path="/knowledge/:knowledgeBaseId" element={<KnowledgeRoute />} />
          <Route path="/learning" element={<LearningRoute />} />
          <Route path="/books" element={<BookRoute />} />
          <Route path="/books/:bookId" element={<BookRoute />} />
          <Route path="/search" element={<SearchPage />} />
          <Route path="/sync" element={<SyncBackupPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="*" element={<NotFound />} />
        </Routes>
      </Suspense>
    </WorkbenchShell>
  );
}

// 2026-11-02 文献库同源嵌入：宿主（本软件 8790 反代 /rn/）会预写
// localStorage["lit.rnBase"]="/rn"；独立运行（3782）时无此键走根路径。
const routerBasename = (() => {
  try {
    return localStorage.getItem("lit.rnBase") || "/";
  } catch {
    return "/";
  }
})();

export default function ResearchWorkbenchApp() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter basename={routerBasename}>
        <WorkbenchRoutes />
      </BrowserRouter>
    </QueryClientProvider>
  );
}
