import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { AssetRef, Persona, Question, ResearchQASession, ResearchSkill } from '../../lib/v2/types';
import { createMockV2Api } from './__tests__/mockV2Api';
import { LearningSpace } from './LearningSpace';

afterEach(cleanup);

const timestamp = '2026-07-22T00:00:00.000Z';

describe('LearningSpace deep persistent workflows', () => {
  it('opens a real Q&A session and persists an offline message with its session revision', async () => {
    const user = userEvent.setup();
    const session: ResearchQASession = {
      id: 'qa-1', title: '辐射诊断问答', messageCount: 1, revision: 3,
      createdAt: timestamp, updatedAt: timestamp
    };
    const createResearchQAMessage = vi.fn(async (_id, input) => ({
      id: 'message-2', sessionId: session.id, role: input.role, content: input.content,
      sourceAnchors: input.sourceAnchors ?? [], revision: 1, createdAt: timestamp, updatedAt: timestamp
    }));
    const anchoredSource: AssetRef = {
      kind: 'knowledge_source', id: 'source-1', title: '辐射诊断.pdf', version: 'version-2',
      fingerprint: 'a'.repeat(64),
      anchor: { sourceId: 'source-1', sourceVersionId: 'version-2', page: 4, quoteHash: 'a'.repeat(64) }
    };
    const anchorlessDocument: AssetRef = {
      kind: 'document', id: 'document-1', title: '无锚点草稿', version: '3', fingerprint: 'b'.repeat(64)
    };
    const previewKnowledgeSourceVersion = vi.fn(async () => ({
      sourceId: 'source-1', sourceVersionId: 'version-2', knowledgeBaseId: 'kb-1', versionNumber: 2,
      filename: '辐射诊断.pdf', mediaType: 'application/pdf', fingerprint: 'a'.repeat(64), textHash: 'c'.repeat(64),
      page: 4, pageCount: 8, offset: 0, limit: 8000, truncated: false, text: '固定版本证据',
      isCurrent: true, sourceDeleted: false
    }));
    const api = createMockV2Api({
      listResearchQASessions: async () => [session],
      listResearchQAMessages: async () => [{
        id: 'message-1', sessionId: session.id, role: 'user', content: '温度如何反演？',
        sourceAnchors: [anchoredSource.anchor!], revision: 1, createdAt: timestamp, updatedAt: timestamp
      }],
      createResearchQAMessage,
      previewKnowledgeSourceVersion
    });

    render(<LearningSpace api={api} availableAssets={[anchoredSource, anchorlessDocument]} />);
    await user.click(await screen.findByRole('button', { name: '打开研究问答历史' }));
    expect(await screen.findByText('温度如何反演？')).toBeTruthy();
    expect((screen.getByRole('checkbox', { name: /无锚点草稿/ }) as HTMLInputElement).disabled).toBe(true);
    await user.click(screen.getByRole('button', { name: '预览固定版本 辐射诊断.pdf' }));
    expect(await screen.findByText('固定版本证据')).toBeTruthy();
    expect(previewKnowledgeSourceVersion).toHaveBeenCalledWith('source-1', 'version-2', { page: 4, limit: 8000 });
    await user.click(screen.getByRole('button', { name: '关闭来源预览' }));
    await user.selectOptions(screen.getByLabelText('研究问答消息类型'), 'note');
    await user.type(screen.getByLabelText('研究问答消息内容'), '记录标定条件');
    await user.click(screen.getByRole('checkbox', { name: /辐射诊断\.pdf/ }));
    await user.click(screen.getByRole('button', { name: '保存消息' }));
    await waitFor(() => expect(createResearchQAMessage).toHaveBeenCalledWith(
      'qa-1',
      { role: 'note', content: '记录标定条件', sourceAnchors: [anchoredSource.anchor] },
      3
    ));
    expect(await screen.findByText('消息已持久保存。')).toBeTruthy();
  });

  it('submits answer history through the explainable local grading endpoint', async () => {
    const user = userEvent.setup();
    const question: Question = {
      id: 'question-1', prompt: '如何反演温度？', referenceAnswer: '普朗克谱拟合',
      favorite: false, wrong: false, intervalDays: 0, correctStreak: 0, attemptCount: 0,
      assets: [], revision: 2, updatedAt: timestamp
    };
    const submitQuestionAttempt = vi.fn(async (_id, answer) => ({
      question: {
        ...question, answer, intervalDays: 1, correctStreak: 1, attemptCount: 1,
        lastOutcome: 'correct' as const, revision: 3
      },
      attempt: {
        id: 'attempt-1', questionId: question.id, answer, outcome: 'correct' as const,
        score: 1, gradingMethod: 'local_token_overlap_v1' as const,
        gradingExplanation: '规范化后的答案与参考答案完全一致；本地文本重合分数 1.000。',
        matchedTokens: 9, referenceTokens: 9, createdAt: timestamp
      }
    }));
    const api = createMockV2Api({
      listQuestions: async () => [question],
      listQuestionAttempts: async () => [],
      submitQuestionAttempt
    });

    render(<LearningSpace api={api} />);
    await user.click(await screen.findByRole('button', { name: '打开Question Bank' }));
    await user.type(screen.getByLabelText('我的答案'), '普朗克谱拟合');
    await user.click(screen.getByRole('button', { name: '提交并本地判题' }));
    await waitFor(() => expect(submitQuestionAttempt).toHaveBeenCalledWith(
      question.id, '普朗克谱拟合', question.revision
    ));
    expect(await screen.findByText(/本地文本重合分数 1.000/)).toBeTruthy();
  });

  it('moves an individual research Q&A message to trash and restores its anchors', async () => {
    const user = userEvent.setup();
    const session: ResearchQASession = {
      id: 'qa-trash', title: '消息回收测试', messageCount: 1, revision: 2,
      createdAt: timestamp, updatedAt: timestamp
    };
    const message = {
      id: 'message-trash', sessionId: session.id, role: 'note' as const, content: '保留来源的消息',
      sourceAnchors: [], revision: 4, createdAt: timestamp, updatedAt: timestamp
    };
    const deleted = { ...message, revision: 5, deletedAt: timestamp };
    let active = true;
    const listResearchQAMessages = vi.fn(async (_sessionId, includeDeleted = false) => includeDeleted
      ? (active ? [] : [deleted])
      : (active ? [message] : []));
    const deleteResearchQAMessage = vi.fn(async () => { active = false; });
    const restoreResearchQAMessage = vi.fn(async () => { active = true; return { ...message, revision: 6 }; });
    const api = createMockV2Api({
      listResearchQASessions: async () => [session],
      listResearchQAMessages,
      deleteResearchQAMessage,
      restoreResearchQAMessage
    });

    render(<LearningSpace api={api} initialPanel="qa" initialSessionId={session.id} />);
    expect(await screen.findByText(message.content)).toBeTruthy();
    await user.click(screen.getByRole('button', { name: '消息回收站' }));
    await user.click(screen.getByRole('button', { name: `删除消息 ${message.content}` }));
    await waitFor(() => expect(deleteResearchQAMessage).toHaveBeenCalledWith(session.id, message.id, 4));
    await user.click(await screen.findByRole('button', { name: '恢复' }));
    await waitFor(() => expect(restoreResearchQAMessage).toHaveBeenCalledWith(session.id, message.id, 5));
  });

  it('edits and versions Persona and Skill records instead of showing read-only placeholders', async () => {
    const user = userEvent.setup();
    const persona: Persona = {
      id: 'persona-1', name: '严谨模式', description: '检查证据', instructions: '引用来源',
      active: true, revision: 1, createdAt: timestamp, updatedAt: timestamp
    };
    const skill: ResearchSkill = {
      id: 'skill-1', name: '实验 SOP', description: '复盘', content: '记录条件', version: '1.0.0',
      enabled: true, revision: 1, createdAt: timestamp, updatedAt: timestamp
    };
    const updatePersona = vi.fn(async (_id, input) => ({ ...persona, ...input, revision: 2 }));
    const updateSkill = vi.fn(async (_id, input) => ({ ...skill, ...input, revision: 2 }));
    const api = createMockV2Api({
      listPersonas: async () => [persona], listSkills: async () => [skill], updatePersona, updateSkill
    });

    render(<LearningSpace api={api} />);
    await user.click(await screen.findByRole('tab', { name: '工作模式' }));
    const boundary = screen.getByLabelText('行为边界');
    await user.clear(boundary);
    await user.type(boundary, '引用来源并声明边界');
    await user.click(screen.getByRole('button', { name: '保存版本' }));
    await waitFor(() => expect(updatePersona).toHaveBeenCalledWith(
      persona.id,
      { name: persona.name, description: persona.description, instructions: '引用来源并声明边界' },
      persona.revision
    ));

    await user.click(screen.getByRole('tab', { name: 'Skills / SOP' }));
    await user.click(await screen.findByRole('button', { name: '停用' }));
    await waitFor(() => expect(updateSkill).toHaveBeenCalledWith(
      skill.id, { enabled: false }, skill.revision
    ));
  });
});
