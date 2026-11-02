let sessionPromise: Promise<void> | undefined;

function sessionUrlFor(input: RequestInfo | URL): string {
  const raw = input instanceof Request ? input.url : String(input);
  try {
    const url = new URL(raw, window.location.origin);
    return `${url.origin}/api/v1/session`;
  } catch {
    return '/api/v1/session';
  }
}

async function bootstrapSession(input: RequestInfo | URL): Promise<void> {
  const response = await fetch(sessionUrlFor(input), {
    method: 'GET',
    credentials: 'same-origin',
    cache: 'no-store',
    headers: { accept: 'application/json' }
  });
  const payload = await response.json().catch(() => ({})) as { status?: unknown; message?: unknown };
  if (!response.ok || payload.status !== 'ready') {
    throw new Error(typeof payload.message === 'string' ? payload.message : '无法建立本机 API 安全会话');
  }
}

/** Fetch the local API after a same-origin, loopback-validated session bootstrap. */
export async function researchAppFetch(input: RequestInfo | URL, init: RequestInit = {}): Promise<Response> {
  sessionPromise ??= bootstrapSession(input).catch((error) => {
    sessionPromise = undefined;
    throw error;
  });
  await sessionPromise;
  const response = await fetch(input, { ...init, credentials: 'same-origin' });
  if (response.status !== 401) return response;

  sessionPromise = undefined;
  await bootstrapSession(input);
  sessionPromise = Promise.resolve();
  return fetch(input, { ...init, credentials: 'same-origin' });
}

export function resetResearchAppSessionForTests() {
  sessionPromise = undefined;
}
