import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { EditorView } from '@uiw/react-codemirror';
import type { WritingDocument } from '../../lib/v2';
import { sha256 } from '../../lib/v2';
import { WritingWorkspace } from './WritingWorkspace';
import { createMockV2Api } from './__tests__/mockV2Api';

afterEach(() => cleanup());

// jsdom 缺少浏览器布局 API，CodeMirror 在测量光标时会调用它们；补空实现以消除噪音。
if (!Range.prototype.getClientRects) {
  Range.prototype.getClientRects = function getClientRects() {
    return { length: 0, item: () => null, [Symbol.iterator]: function* () {} } as unknown as DOMRectList;
  };
}
if (!Range.prototype.getBoundingClientRect) {
  Range.prototype.getBoundingClientRect = function getBoundingClientRect() {
    return { x: 0, y: 0, width: 0, height: 0, top: 0, right: 0, bottom: 0, left: 0, toJSON: () => ({}) } as DOMRect;
  };
}

async function fixture(id: string, content: string): Promise<WritingDocument> {
  return {
    id,
    title: id === 'doc-a' ? '甲文稿' : '乙文稿',
    excerpt: content,
    revisionId: id + '-rev',
    revision: 1,
    contentHash: await sha256(content),
    content,
    assets: [],
    createdAt: '2026-07-21T00:00:00.000Z',
    updatedAt: '2026-07-21T00:00:00.000Z'
  };
}

function currentView(): EditorView | null {
  const editorDom = document.querySelector<HTMLElement>('#v2-writing-editor .cm-editor');
  return editorDom ? EditorView.findFromDOM(editorDom) : null;
}

/**
 * 用真实 CodeMirror 验证：切换文档后编辑器实例被 key 重建，新实例光标位于开头。
 * 这正是"点开文档自动跳到末尾"的根治点——重建实例绕开了受控 value 的延迟全量替换。
 */
describe('WritingWorkspace 打开文档后回到开头（真实 CodeMirror）', () => {
  it('切换文档时重建编辑器实例且新实例光标位于开头', async () => {
    const a = await fixture('doc-a', '甲文稿第一行\n甲文稿第二行\n甲文稿末尾行');
    const b = await fixture('doc-b', '乙文稿第一行\n乙文稿第二行\n乙文稿末尾行');
    const api = createMockV2Api({
      listDocuments: async () => [a, b],
      getDocument: async (id: string) => (id === b.id ? b : a),
      listModelProfiles: async () => []
    });

    render(<WritingWorkspace api={api} initialDocumentId={a.id} />);

    await waitFor(() => {
      const view = currentView();
      expect(view).not.toBeNull();
      expect(view!.state.doc.toString()).toContain('甲文稿');
    });

    const firstView = currentView()!;
    // 模拟用户编辑：把旧 view 光标移到末尾
    firstView.dispatch({ selection: { anchor: firstView.state.doc.length } });
    expect(firstView.state.selection.main.from).toBeGreaterThan(0);

    // 切换到第二篇文档
    const target = screen.getAllByRole('button', { name: /文稿/ })
      .find((el) => (el.textContent || '').includes('乙文稿'));
    expect(target).toBeTruthy();
    target!.click();

    await waitFor(() => {
      const view = currentView();
      expect(view).not.toBeNull();
      expect(view).not.toBe(firstView);
      expect(view!.state.doc.toString()).toContain('乙文稿');
      expect(view!.state.selection.main.from).toBe(0);
    });
  });
});
