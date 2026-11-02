import { createHash } from 'node:crypto';
import { realpath } from 'node:fs/promises';
import path from 'node:path';

export const DATA_ROOT_IDENTITY_VERSION = 'data-root-sha256-v1';
const DATA_ROOT_IDENTITY_NAMESPACE = 'researchapp-data-root-v1\0';
const BACKEND_SCHEMA_VERSION_SCRIPT =
  'from backend.researchapp.database import SCHEMA_VERSION; print(SCHEMA_VERSION)';

export function defaultResearchAppDataDir(homeDirectory) {
  if (typeof homeDirectory !== 'string' || !path.isAbsolute(homeDirectory)) {
    throw new Error('ResearchApp home directory must be an absolute path');
  }
  return path.join(homeDirectory, '.researchapp');
}

export async function readBackendSchemaVersion(runPython) {
  const output = String(await runPython(['-c', BACKEND_SCHEMA_VERSION_SCRIPT])).trim();
  if (!/^\d+$/.test(output) || Number(output) < 1) {
    throw new Error(`Unable to determine ResearchApp backend schema version: ${output || 'empty output'}`);
  }
  return Number(output);
}

export async function dataRootFingerprint(dataDir) {
  const canonicalRoot = await realpath(path.resolve(dataDir));
  return createHash('sha256')
    .update(DATA_ROOT_IDENTITY_NAMESPACE, 'utf8')
    .update(canonicalRoot, 'utf8')
    .digest('hex');
}

export function assertMatchingDataRoot(health, expectedFingerprint, options = {}) {
  const actualFingerprint = health?.instance?.data_root_fingerprint;
  const identityVersion = health?.instance?.identity_version;
  if (identityVersion === DATA_ROOT_IDENTITY_VERSION && actualFingerprint === expectedFingerprint) {
    return;
  }

  const apiUrl = options.apiUrl || 'the configured API port';
  const dataDir = options.dataDir ? ` Expected data directory: ${options.dataDir}.` : '';
  const reason = actualFingerprint
    ? 'it belongs to a different authoritative data root'
    : 'it does not expose a verifiable ResearchApp data-root identity';
  throw new Error(
    `Refusing to reuse ResearchApp API at ${apiUrl}: ${reason}.${dataDir} ` +
    'Stop the existing API or choose another RESEARCHAPP_API_PORT.'
  );
}

export function assertCompatibleSchema(health, expectedSchemaVersion, options = {}) {
  const actual = Number(health?.schema_version);
  const expected = Number(expectedSchemaVersion);
  if (Number.isInteger(actual) && Number.isInteger(expected) && actual === expected) return;

  const apiUrl = options.apiUrl || 'the configured API port';
  throw new Error(
    `Refusing to reuse ResearchApp API at ${apiUrl}: it reports schema v${Number.isInteger(actual) ? actual : 'unknown'}, ` +
    `but this checkout expects v${Number.isInteger(expected) ? expected : 'unknown'}. ` +
    'Stop the stale API and run the development command again.'
  );
}

export function assertRunningWorker(health, options = {}) {
  if (health?.worker?.enabled === true && health?.worker?.running === true) return;

  const apiUrl = options.apiUrl || 'the configured API port';
  const lastError = typeof health?.worker?.last_error === 'string'
    ? ` Last worker error: ${health.worker.last_error}.`
    : '';
  throw new Error(
    `ResearchApp API at ${apiUrl} does not have a running background worker.${lastError}`
  );
}

export function readBackendBootId(health, options = {}) {
  const bootId = health?.instance?.boot_id;
  const apiUrl = options.apiUrl || 'the configured API port';
  if (typeof bootId !== 'string' || !/^[0-9a-f]{32}$/.test(bootId)) {
    throw new Error(
      `ResearchApp API at ${apiUrl} does not expose a valid backend boot identity.`
    );
  }
  if (options.previousBootId && bootId === options.previousBootId) {
    throw new Error(
      `ResearchApp API at ${apiUrl} is still serving the previous backend boot.`
    );
  }
  return bootId;
}
