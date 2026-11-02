import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { AssetRef, MasteryPath, Question } from '../../lib/v2/types';
import { LearningSpace } from './LearningSpace';
import { createMockV2Api } from './__tests__/mockV2Api';

afterEach(cleanup);

describe('LearningSpace independent resources', () => {
  it('implements roving focus and automatic activation for the category tabs', async () => {
    const user = userEvent.setup();
    render(<LearningSpace api={createMockV2Api()} />);

    const tabs = await screen.findAllByRole('tab');
    expect(tabs.map((tab) => tab.getAttribute('tabindex'))).toEqual(['0', '-1', '-1', '-1', '-1', '-1']);
    expect(tabs[0].getAttribute('aria-selected')).toBe('true');
    expect(tabs[0].getAttribute('aria-controls')).toBe('v2-learning-panel-notebooks');
    tabs[0].focus();

    await user.keyboard('{ArrowRight}');
    expect(document.activeElement).toBe(tabs[1]);
    expect(tabs[1].getAttribute('aria-selected')).toBe('true');
    expect(tabs.map((tab) => tab.getAttribute('tabindex'))).toEqual(['-1', '0', '-1', '-1', '-1', '-1']);
    let panel = screen.getByRole('tabpanel');
    expect(panel.id).toBe('v2-learning-panel-questions');
    expect(panel.getAttribute('aria-labelledby')).toBe(tabs[1].id);

    await user.keyboard('{End}');
    expect(document.activeElement).toBe(tabs[5]);
    expect(tabs[5].getAttribute('aria-selected')).toBe('true');
    panel = screen.getByRole('tabpanel');
    expect(panel.id).toBe('v2-learning-panel-skills');
    expect(panel.getAttribute('aria-labelledby')).toBe(tabs[5].id);

    await user.keyboard('{Home}');
    expect(document.activeElement).toBe(tabs[0]);
    await user.keyboard('{ArrowLeft}');
    expect(document.activeElement).toBe(tabs[5]);
    expect(tabs[5].getAttribute('aria-selected')).toBe('true');
  });

  it('keeps successful cards usable when one endpoint fails', async () => {
    const listNotebooks = vi.fn(async () => { throw new Error('Notebook 服务离线'); });
    const listQuestions = vi.fn(async () => [{
      id: 'question-1',
      prompt: '需要补充实验对照吗？',
      favorite: false,
      wrong: false,
      intervalDays: 0,
      correctStreak: 0,
      attemptCount: 0,
      assets: [],
      revision: 1,
      updatedAt: '2026-07-21T00:00:00.000Z'
    }]);
    const api = createMockV2Api({ listNotebooks, listQuestions });

    render(<LearningSpace api={api} />);

    expect((await screen.findByRole('button', { name: '重试加载Notebook' })).textContent).toContain('Notebook 服务离线');
    expect(await screen.findByText('需要补充实验对照吗？')).toBeTruthy();
    await waitFor(() => {
      expect(listNotebooks).toHaveBeenCalledTimes(1);
      expect(listQuestions).toHaveBeenCalledTimes(1);
    });
    expect((screen.getByRole('button', { name: '打开Question Bank' }) as HTMLButtonElement).disabled).toBe(false);
  });

  it('opens a notebook and creates a versioned record without coupling other cards', async () => {
    const user = userEvent.setup();
    const notebook = {
      id: 'notebook-1', title: '实验笔记', description: '冲击实验', recordCount: 1,
      revision: 1, updatedAt: '2026-07-21T00:00:00.000Z'
    };
    const record = {
      id: 'record-1', notebookId: notebook.id, title: 'Shot 01', content: '初始速度记录',
      assets: [], revision: 1, createdAt: '2026-07-21T00:00:00.000Z', updatedAt: '2026-07-21T00:00:00.000Z'
    };
    const listNotebookRecords = vi.fn(async () => [record]);
    const createNotebookRecord = vi.fn(async (_notebookId, input) => ({
      ...record,
      id: 'record-2',
      title: input.title ?? '',
      content: input.content,
      assets: input.assets ?? []
    }));
    const api = createMockV2Api({
      listNotebooks: async () => [notebook],
      listNotebookRecords,
      createNotebookRecord
    });
    const source: AssetRef = {
      kind: 'knowledge_source', id: 'source-1', title: '诊断资料.pdf', version: 'source-version-3',
      fingerprint: 'a'.repeat(64),
      anchor: { sourceId: 'source-1', sourceVersionId: 'source-version-3', page: 2, quoteHash: 'a'.repeat(64) }
    };

    render(<LearningSpace api={api} availableAssets={[source]} />);

    expect(await screen.findByRole('region', { name: '研究方向绑定' })).toBeTruthy();
    expect(await screen.findByText('初始速度记录')).toBeTruthy();
    await user.type(screen.getByLabelText('记录标题（可选）'), 'Shot 02');
    await user.type(screen.getByLabelText('Notebook 记录内容'), '第二次测速结果');
    await user.click(screen.getByRole('checkbox', { name: /诊断资料\.pdf/ }));
    await user.click(screen.getByRole('button', { name: '保存记录' }));

    await waitFor(() => expect(createNotebookRecord).toHaveBeenCalledWith(notebook.id, {
      title: 'Shot 02',
      content: '第二次测速结果',
      assets: [source]
    }, 1));
    expect(listNotebookRecords.mock.calls.length).toBeGreaterThanOrEqual(2);
  });

  it('creates a Question Bank item with selected immutable sources', async () => {
    const user = userEvent.setup();
    const source: AssetRef = {
      kind: 'document', id: 'document-1', title: '温度反演草稿', version: '7', fingerprint: 'b'.repeat(64)
    };
    const createQuestion = vi.fn(async (input) => ({
      id: 'question-new', prompt: input.prompt, referenceAnswer: input.referenceAnswer,
      favorite: false, wrong: false, intervalDays: 0, correctStreak: 0, attemptCount: 0,
      assets: input.assets ?? [], revision: 1, updatedAt: '2026-07-22T00:00:00.000Z'
    }));
    render(<LearningSpace api={createMockV2Api({ createQuestion })} availableAssets={[source]} />);

    await user.click(await screen.findByRole('button', { name: '打开Question Bank' }));
    await user.type(screen.getByLabelText('新研究问题'), '如何验证温度反演？');
    await user.click(screen.getByRole('checkbox', { name: /温度反演草稿/ }));
    await user.click(screen.getByRole('button', { name: '加入问题库' }));

    await waitFor(() => expect(createQuestion).toHaveBeenCalledWith({
      prompt: '如何验证温度反演？',
      referenceAnswer: '',
      assets: [source]
    }));
  });

  it('confirms Notebook deletion and restores the preserved container from trash', async () => {
    const user = userEvent.setup();
    const notebook = {
      id: 'notebook-1', title: '实验笔记', description: '冲击实验', recordCount: 1,
      revision: 1, updatedAt: '2026-07-21T00:00:00.000Z'
    };
    const deleted = { ...notebook, revision: 2, deletedAt: '2026-07-22T00:00:00.000Z' };
    let active = true;
    const listNotebooks = vi.fn(async (includeDeleted = false) => includeDeleted
      ? (active ? [] : [deleted])
      : (active ? [notebook] : []));
    const deleteNotebook = vi.fn(async () => { active = false; return deleted; });
    const restoreNotebook = vi.fn(async () => { active = true; return { ...notebook, revision: 3 }; });
    render(<LearningSpace api={createMockV2Api({
      listNotebooks, deleteNotebook, restoreNotebook, listNotebookRecords: async () => []
    })} />);

    await screen.findByRole('button', { name: '删除 Notebook' });
    await user.click(screen.getByRole('button', { name: '删除 Notebook' }));
    await user.click(screen.getByRole('button', { name: '确认删除' }));
    await waitFor(() => expect(deleteNotebook).toHaveBeenCalledWith(notebook.id, 1));

    await user.click(screen.getByRole('button', { name: '回收站' }));
    await user.click(await screen.findByRole('button', { name: '恢复' }));
    await waitFor(() => expect(restoreNotebook).toHaveBeenCalledWith(notebook.id, 2));
  });

  it('answers, reviews and classifies a question with its current revision', async () => {
    const user = userEvent.setup();
    let current: Question = {
      id: 'question-1', prompt: '温度如何反演？', favorite: false, wrong: false,
      intervalDays: 0, correctStreak: 0, attemptCount: 0,
      assets: [], revision: 4, updatedAt: '2026-07-21T00:00:00.000Z'
    };
    const updateQuestion = vi.fn(async (_id, input, revision) => {
      expect(revision).toBe(current.revision);
      current = {
        ...current,
        ...input,
        answer: input.answer ?? current.answer,
        referenceAnswer: input.referenceAnswer ?? current.referenceAnswer,
        explanation: input.explanation ?? current.explanation,
        reviewAt: input.reviewAt === null ? undefined : input.reviewAt ?? current.reviewAt,
        revision: current.revision + 1,
        updatedAt: '2026-07-22T00:00:00.000Z'
      };
      return current;
    });
    const api = createMockV2Api({ listQuestions: async () => [current], updateQuestion });

    render(<LearningSpace api={api} />);
    await user.click(await screen.findByRole('button', { name: '打开Question Bank' }));
    expect(await screen.findByRole('region', { name: '研究方向绑定' })).toBeTruthy();
    await user.type(screen.getByLabelText('我的答案'), '由亮度拟合');
    await user.type(screen.getByLabelText('参考答案'), '先标定响应');
    await user.type(screen.getByLabelText('解释'), '避免把仪器响应当作温度');
    await user.click(screen.getByRole('button', { name: '保存答案' }));

    await waitFor(() => expect(updateQuestion).toHaveBeenCalledWith('question-1', {
      answer: '由亮度拟合',
      referenceAnswer: '先标定响应',
      explanation: '避免把仪器响应当作温度'
    }, 4));
    await user.click(screen.getByRole('button', { name: '收藏' }));
    await waitFor(() => expect(updateQuestion).toHaveBeenLastCalledWith('question-1', { favorite: true }, 5));
    await user.type(screen.getByLabelText('温度如何反演？ 复习日期'), '2026-08-01');
    await user.click(screen.getByRole('button', { name: '设置复习' }));
    await waitFor(() => {
      const lastInput = updateQuestion.mock.calls.at(-1)?.[1];
      expect(lastInput?.reviewAt).toContain('2026-08-01');
    });
  });

  it('deep-links to an exact question and restores it from the Question Bank trash', async () => {
    const user = userEvent.setup();
    const question: Question = {
      id: 'question-deep', prompt: '精确定位哪条证据？', favorite: false, wrong: false,
      intervalDays: 0, correctStreak: 0, attemptCount: 0, assets: [], revision: 3,
      updatedAt: '2026-07-21T00:00:00.000Z'
    };
    const deleted = { ...question, revision: 4, deletedAt: '2026-07-22T00:00:00.000Z' };
    let active = true;
    const listQuestions = vi.fn(async (includeDeleted = false) => includeDeleted
      ? (active ? [] : [deleted])
      : (active ? [question] : []));
    const deleteQuestion = vi.fn(async () => { active = false; });
    const restoreQuestion = vi.fn(async () => { active = true; return { ...question, revision: 5 }; });

    render(<LearningSpace
      api={createMockV2Api({ listQuestions, deleteQuestion, restoreQuestion })}
      initialPanel="questions"
      initialQuestionId="question-deep"
    />);

    const target = await screen.findByRole('article', { name: '问题：精确定位哪条证据？' });
    await waitFor(() => expect(document.activeElement).toBe(target));
    await user.click(screen.getByRole('button', { name: '问题回收站' }));
    await user.click(screen.getByRole('button', { name: '移入回收站' }));
    await waitFor(() => expect(deleteQuestion).toHaveBeenCalledWith('question-deep', 3));
    await user.click(await screen.findByRole('button', { name: '恢复' }));
    await waitFor(() => expect(restoreQuestion).toHaveBeenCalledWith('question-deep', 4));
  });

  it('creates a mastery path and advances through the fixed seven-stage workflow', async () => {
    const user = userEvent.setup();
    let path: MasteryPath = {
      id: 'path-1', title: '辐射温度', step: 'diagnosis', progress: 0,
      dueReviewCount: 1, unansweredCount: 2, revision: 1,
      goalCount: 1, masteredGoalCount: 0,
      updatedAt: '2026-07-21T00:00:00.000Z'
    };
    const createMasteryPath = vi.fn(async (input) => ({ ...path, ...input }));
    const updateMasteryPath = vi.fn(async (_id, input, revision) => {
      expect(revision).toBe(path.revision);
      path = { ...path, ...input, revision: path.revision + 1, updatedAt: '2026-07-22T00:00:00.000Z' };
      return path;
    });
    const api = createMockV2Api({
      listMasteryPaths: async () => [path],
      createMasteryPath,
      updateMasteryPath
    });

    render(<LearningSpace api={api} />);
    await user.click(await screen.findByRole('button', { name: '打开Mastery Path' }));
    expect(screen.getByRole('list', { name: '辐射温度 七阶段' }).children).toHaveLength(7);
    await user.click(screen.getByRole('button', { name: '推进到讲解' }));
    await waitFor(() => expect(updateMasteryPath).toHaveBeenCalledWith('path-1', {
      step: 'explanation'
    }, 1));
    expect(await screen.findByRole('button', { name: '推进到费曼检查' })).toBeTruthy();

    await user.type(screen.getByLabelText('新掌握路径名称'), '光谱标定');
    await user.click(screen.getByRole('button', { name: '创建路径' }));
    await waitFor(() => expect(createMasteryPath).toHaveBeenCalledWith({
      title: '光谱标定', step: 'diagnosis'
    }));
  });

  it('soft-deletes and restores a Mastery Path with its preserved goals', async () => {
    const user = userEvent.setup();
    const path: MasteryPath = {
      id: 'path-trash', title: '可恢复路径', step: 'diagnosis', progress: 0,
      dueReviewCount: 0, unansweredCount: 0, revision: 2,
      goalCount: 1, masteredGoalCount: 0,
      updatedAt: '2026-07-21T00:00:00.000Z'
    };
    const deleted = { ...path, revision: 3, deletedAt: '2026-07-22T00:00:00.000Z' };
    let active = true;
    const listMasteryPaths = vi.fn(async (includeDeleted = false) => includeDeleted
      ? (active ? [] : [deleted])
      : (active ? [path] : []));
    const deleteMasteryPath = vi.fn(async () => { active = false; });
    const restoreMasteryPath = vi.fn(async () => { active = true; return { ...path, revision: 4 }; });

    render(<LearningSpace api={createMockV2Api({
      listMasteryPaths, deleteMasteryPath, restoreMasteryPath
    })} initialPanel="mastery" initialMasteryPathId="path-trash" />);

    const target = await screen.findByRole('article', { name: '掌握路径：可恢复路径' });
    await waitFor(() => expect(document.activeElement).toBe(target));
    await user.click(screen.getByRole('button', { name: '路径回收站' }));
    await user.click(screen.getByRole('button', { name: '删除路径' }));
    await waitFor(() => expect(deleteMasteryPath).toHaveBeenCalledWith('path-trash', 2));
    await user.click(await screen.findByRole('button', { name: '恢复' }));
    await waitFor(() => expect(restoreMasteryPath).toHaveBeenCalledWith('path-trash', 3));
  });
});
