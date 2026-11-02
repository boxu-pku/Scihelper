import createClient from 'openapi-fetch';
import type { paths } from './schema.generated';

const API_VERSION_PREFIX = '/api/v1';
const FALLBACK_ORIGIN = 'http://researchapp.local';

export interface ResearchAppOpenApiClientOptions {
  /** Existing v2 API base URL, normally `/api/v1`. */
  apiBaseUrl?: string;
  /** Injectable transport used by tests and the session-aware product fetcher. */
  fetcher?: typeof fetch;
}

function runtimeOrigin(): string {
  const origin = globalThis.location?.origin;
  return origin && origin !== 'null' ? origin : FALLBACK_ORIGIN;
}

function contractBaseUrl(apiBaseUrl: string): string {
  let normalized = apiBaseUrl.trim().replace(/\/+$/, '');
  if (normalized && !/^[a-z][a-z\d+.-]*:\/\//i.test(normalized) && !normalized.startsWith('/')) {
    normalized = `/${normalized}`;
  }

  const contractRoot = normalized.endsWith(API_VERSION_PREFIX)
    ? normalized.slice(0, -API_VERSION_PREFIX.length)
    : normalized;
  if (/^[a-z][a-z\d+.-]*:\/\//i.test(contractRoot)) return contractRoot;

  return new URL(contractRoot || '/', `${runtimeOrigin()}/`).toString().replace(/\/$/, '');
}

async function productRequestInit(request: Request): Promise<RequestInit> {
  const init: RequestInit = {
    method: request.method,
    headers: request.headers,
    signal: request.signal,
    cache: request.cache,
    credentials: request.credentials,
    integrity: request.integrity,
    keepalive: request.keepalive,
    mode: request.mode,
    redirect: request.redirect,
    referrer: request.referrer,
    referrerPolicy: request.referrerPolicy
  };
  if (request.method !== 'GET' && request.method !== 'HEAD') {
    init.body = await request.clone().arrayBuffer();
  }
  return init;
}

/**
 * Creates the generated-contract transport while retaining the product's
 * injectable, session-aware fetch boundary. The generated paths already
 * contain `/api/v1`, so the existing API base is reduced to its deployment root.
 */
export function createResearchAppOpenApiClient(
  options: ResearchAppOpenApiClientOptions = {}
) {
  const fetcher = options.fetcher ?? globalThis.fetch;
  return createClient<paths>({
    baseUrl: contractBaseUrl(options.apiBaseUrl ?? API_VERSION_PREFIX),
    fetch: async (request) => {
      const url = new URL(request.url);
      const input = url.origin === runtimeOrigin()
        ? `${url.pathname}${url.search}${url.hash}`
        : request.url;
      return fetcher(input, await productRequestInit(request));
    }
  });
}

export const openapiClient = createResearchAppOpenApiClient();
