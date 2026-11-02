import { useEffect, useState } from 'react';
import { Archive, Download, Eye, ShieldCheck } from 'lucide-react';
import { Link } from 'react-router-dom';
import {
  downloadLegacySnapshot,
  readLegacySnapshot,
  summarizeLegacySnapshot,
  type LegacySnapshot,
  type LegacySnapshotSummary
} from './legacyMigration';

function plainPreview(value: unknown): string {
  const serialized = typeof value === 'string' ? value : JSON.stringify(value ?? '');
  return serialized.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 220);
}

export function LegacyReadOnlySnapshot() {
  const [snapshot, setSnapshot] = useState<LegacySnapshot | null>(null);
  const [source, setSource] = useState<LegacySnapshotSummary['source']>('none');
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    void readLegacySnapshot().then((result) => {
      if (!active) return;
      setSnapshot(result.snapshot);
      setSource(result.source);
      setLoading(false);
    });
    return () => { active = false; };
  }, []);

  const summary = summarizeLegacySnapshot(snapshot, source);
  const sections = Array.isArray(snapshot?.sections) ? snapshot.sections : [];

  return (
    <main className="v2-legacy-readonly" aria-labelledby="legacy-readonly-title">
      <header>
        <div className="v2-legacy-readonly__badge"><Eye aria-hidden="true" />只读兼容视图</div>
        <h1 id="legacy-readonly-title">v15 浏览器数据快照</h1>
        <p>这里不会挂载旧版编辑器，也不会写入 localStorage 或 IndexedDB。请先备份，再通过迁移向导导入本机权威后端。</p>
        <div className="v2-action-row">
          <Link className="v2-button primary" to="/sync">进入迁移与备份</Link>
          <Link className="v2-button secondary" to="/workbench">返回工作台</Link>
          {snapshot ? <button className="v2-button secondary" onClick={() => downloadLegacySnapshot(snapshot)}><Download size={18} />下载原始 JSON</button> : null}
        </div>
      </header>

      {loading ? <p role="status">正在只读扫描浏览器快照…</p> : null}
      {!loading && !snapshot ? <section className="v2-legacy-readonly__empty"><Archive /><h2>没有发现 v15 快照</h2><p>未对浏览器存储做任何修改。</p></section> : null}
      {snapshot ? (
        <>
          <dl className="v2-migration-stats">
            <div><dt>来源</dt><dd>{source === 'indexeddb' ? 'IndexedDB' : source === 'cloud-drive' ? '云盘同步文件' : 'localStorage'}</dd></div>
            <div><dt>版本</dt><dd>{summary.version}</dd></div>
            <div><dt>栏目 / 小节</dt><dd>{summary.sectionCount} / {summary.subsectionCount}</dd></div>
            <div><dt>研究方向</dt><dd>{summary.directionCount}</dd></div>
          </dl>
          <section className="v2-legacy-readonly__sections" aria-label="旧版栏目快照">
            {sections.map((section, index) => {
              const subsections = Array.isArray(section.subsections) ? section.subsections : [];
              const records = Array.isArray(section.entries) ? section.entries : Array.isArray(section.events) ? section.events : [];
              return (
                <article key={String(section.id ?? index)}>
                  <div><ShieldCheck aria-hidden="true" /><span>{String(section.kind ?? section.type ?? 'section')}</span></div>
                  <h2>{String(section.title ?? `栏目 ${index + 1}`)}</h2>
                  <p>{plainPreview(section.diaryNote ?? subsections[0]?.content ?? records[0] ?? '暂无内容预览')}</p>
                  <small>{subsections.length} 个小节 · {records.length} 条记录</small>
                </article>
              );
            })}
          </section>
        </>
      ) : null}
    </main>
  );
}
