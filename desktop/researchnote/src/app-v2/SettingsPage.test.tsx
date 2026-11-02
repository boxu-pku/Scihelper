import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { researchAppFetch } from '../lib/researchAppFetch';
import { SettingsPage } from './CorePages';

vi.mock('../lib/researchAppFetch', () => ({
  researchAppFetch: vi.fn(),
  resetResearchAppSessionForTests: vi.fn()
}));

const mockedFetch = vi.mocked(researchAppFetch);

type WireProfile = {
  id: string;
  name: string;
  provider: string;
  base_url: string;
  model: string;
  embedding_model: string;
  enabled: boolean;
  ready: boolean;
  etag: string;
  connection_status: 'ready' | 'configured' | 'disabled';
  secret: { configured: boolean; source: string };
};

function jsonResponse(value: unknown, init: ResponseInit = {}): Response {
  const headers = new Headers(init.headers);
  headers.set('content-type', 'application/json');
  return new Response(JSON.stringify(value), { ...init, headers });
}

function installSettingsApi() {
  let capabilityReads = 0;
  const profiles: WireProfile[] = [
    {
      id: 'openai',
      name: 'Cloud model',
      provider: 'openai_compatible',
      base_url: 'https://api.openai.com/v1',
      model: 'gpt-4.1',
      embedding_model: 'text-embedding-3-small',
      enabled: true,
      ready: false,
      etag: '"profile-openai-1"',
      connection_status: 'configured',
      secret: { configured: true, source: 'keyring' }
    },
    {
      id: 'ollama',
      name: 'Ollama',
      provider: 'ollama',
      base_url: 'http://127.0.0.1:11434/v1',
      model: 'qwen2.5',
      embedding_model: '',
      enabled: true,
      ready: false,
      etag: '"profile-ollama-1"',
      connection_status: 'configured',
      secret: { configured: false, source: 'none' }
    }
  ];

  mockedFetch.mockImplementation(async (input, init = {}) => {
    const url = input instanceof Request ? input.url : String(input);
    const method = (init.method ?? 'GET').toUpperCase();
    if (url === '/api/v1/model-profiles' && method === 'GET') {
      return jsonResponse(profiles.map((profile) => ({ ...profile, secret: { ...profile.secret } })));
    }
    if (url === '/api/v1/capabilities' && method === 'GET') {
      capabilityReads += 1;
      return jsonResponse({
        capabilities: profiles.map((profile) => ({
          id: `model:${profile.id}`,
          name: profile.name,
          category: 'model',
          status: profile.connection_status
        }))
      });
    }
    const profileMatch = url.match(/^\/api\/v1\/model-profiles\/([^/]+)$/);
    if (profileMatch && method === 'PUT') {
      const profile = profiles.find((item) => item.id === decodeURIComponent(profileMatch[1]));
      if (!profile) return jsonResponse({ detail: 'not found' }, { status: 404 });
      if (new Headers(init.headers).get('If-Match') !== profile.etag) {
        return jsonResponse({ error: 'stale_revision' }, { status: 409 });
      }
      const body = JSON.parse(String(init.body)) as Record<string, unknown>;
      Object.assign(profile, body);
      profile.ready = false;
      profile.connection_status = profile.enabled ? 'configured' : 'disabled';
      profile.etag = `"profile-${profile.id}-2"`;
      return jsonResponse(profile, { headers: { ETag: profile.etag } });
    }
    const secretMatch = url.match(/^\/api\/v1\/model-profiles\/([^/]+)\/secret$/);
    if (secretMatch && method === 'PUT') {
      const profile = profiles.find((item) => item.id === decodeURIComponent(secretMatch[1]));
      if (!profile) return jsonResponse({ detail: 'not found' }, { status: 404 });
      if (new Headers(init.headers).get('If-Match') !== profile.etag) {
        return jsonResponse({ error: 'stale_revision' }, { status: 409 });
      }
      const body = JSON.parse(String(init.body)) as { api_key: string };
      profile.secret = { configured: Boolean(body.api_key), source: body.api_key ? 'keyring' : 'none' };
      profile.ready = false;
      profile.connection_status = 'configured';
      profile.etag = `"profile-${profile.id}-3"`;
      return jsonResponse({ id: profile.id, secret: profile.secret, etag: profile.etag });
    }
    if (secretMatch && method === 'DELETE') {
      const profile = profiles.find((item) => item.id === decodeURIComponent(secretMatch[1]));
      if (!profile) return jsonResponse({ detail: 'not found' }, { status: 404 });
      if (new Headers(init.headers).get('If-Match') !== profile.etag) {
        return jsonResponse({ error: 'stale_revision' }, { status: 409 });
      }
      profile.secret = { configured: false, source: 'none' };
      profile.ready = false;
      profile.connection_status = 'configured';
      profile.etag = `"profile-${profile.id}-2"`;
      return jsonResponse({ id: profile.id, secret: profile.secret, etag: profile.etag });
    }
    return jsonResponse({ detail: `${method} ${url} was not mocked` }, { status: 500 });
  });

  return { capabilityReads: () => capabilityReads };
}

function renderSettingsPage() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } }
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <SettingsPage />
    </QueryClientProvider>
  );
}

function requestCalls(path: string, method: string) {
  return mockedFetch.mock.calls.filter(([input, init]) =>
    String(input) === path && (init?.method ?? 'GET').toUpperCase() === method
  );
}

beforeEach(() => {
  mockedFetch.mockReset();
});

afterEach(cleanup);

describe('SettingsPage model profiles', () => {
  it('selects an existing local profile and saves every editable metadata field', async () => {
    const state = installSettingsApi();
    const user = userEvent.setup();
    renderSettingsPage();

    const profilePicker = await screen.findByLabelText('选择 Profile');
    await screen.findByRole('option', { name: /Ollama/ });
    await user.selectOptions(profilePicker, 'ollama');
    await waitFor(() => expect((screen.getByLabelText('名称') as HTMLInputElement).value).toBe('Ollama'));
    expect(screen.getByText(/Ollama\/LM Studio 不需要云端密钥/)).toBeTruthy();

    const name = screen.getByLabelText('名称');
    await user.clear(name);
    await user.type(name, '本地科研模型');
    const model = screen.getByLabelText('对话模型');
    await user.clear(model);
    await user.type(model, 'qwen3');
    await user.type(screen.getByLabelText('Embedding 模型'), 'nomic-embed-text');
    await user.click(screen.getByRole('checkbox', { name: '启用此 Profile' }));
    await user.click(screen.getByRole('button', { name: /保存 Profile/ }));

    await screen.findByText('配置已保存。');
    const saveCalls = requestCalls('/api/v1/model-profiles/ollama', 'PUT');
    expect(saveCalls).toHaveLength(1);
    expect(JSON.parse(String(saveCalls[0][1]?.body))).toEqual({
      name: '本地科研模型',
      provider: 'ollama',
      base_url: 'http://127.0.0.1:11434/v1',
      model: 'qwen3',
      embedding_model: 'nomic-embed-text',
      enabled: false
    });
    expect(String(saveCalls[0][1]?.body)).not.toContain('api_key');
    expect(new Headers(saveCalls[0][1]?.headers).get('If-Match')).toBe('"profile-ollama-1"');
    await waitFor(() => expect(state.capabilityReads()).toBeGreaterThan(1));
  });

  it('writes and deletes keyring secrets without echoing or retaining the submitted value', async () => {
    installSettingsApi();
    const user = userEvent.setup();
    const view = renderSettingsPage();

    expect(await screen.findByText('系统钥匙串')).toBeTruthy();
    const deleteButton = screen.getByRole('button', { name: /删除钥匙串密钥/ });
    await waitFor(() => expect((deleteButton as HTMLButtonElement).disabled).toBe(false));
    await user.click(deleteButton);
    await screen.findByText('钥匙串密钥已删除。');
    const deleteCalls = requestCalls('/api/v1/model-profiles/openai/secret', 'DELETE');
    expect(deleteCalls).toHaveLength(1);
    expect(deleteCalls[0][1]?.body).toBeUndefined();
    expect(new Headers(deleteCalls[0][1]?.headers).get('If-Match')).toBe('"profile-openai-1"');

    const secretInput = screen.getByLabelText('API Key');
    await user.type(secretInput, 'never-render-this-secret');
    await user.click(screen.getByRole('button', { name: '写入或替换密钥' }));
    await screen.findByText('密钥已安全写入。');
    const secretCalls = requestCalls('/api/v1/model-profiles/openai/secret', 'PUT');
    expect(JSON.parse(String(secretCalls[0][1]?.body))).toEqual({ api_key: 'never-render-this-secret' });
    expect(new Headers(secretCalls[0][1]?.headers).get('If-Match')).toBe('"profile-openai-2"');
    expect(screen.queryByDisplayValue('never-render-this-secret')).toBeNull();
    expect(view.container.textContent).not.toContain('never-render-this-secret');
  });
});
