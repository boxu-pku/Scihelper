import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdtemp, readFile, realpath } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';

import {
  DATA_ROOT_IDENTITY_VERSION,
  assertCompatibleSchema,
  assertMatchingDataRoot,
  assertRunningWorker,
  dataRootFingerprint,
  defaultResearchAppDataDir,
  readBackendBootId,
  readBackendSchemaVersion
} from '../server/data-root-identity.mjs';

test('normal source and packaged launches share the ~/.researchapp authority root', () => {
  assert.equal(
    defaultResearchAppDataDir('/Users/researcher'),
    '/Users/researcher/.researchapp'
  );
  assert.throws(
    () => defaultResearchAppDataDir('relative/home'),
    /absolute path/
  );
});

test('normal npm operations no longer point at the archived checkout data root', async () => {
  const packageJson = JSON.parse(
    await readFile(new URL('../package.json', import.meta.url), 'utf8')
  );
  for (const name of [
    'start',
    'server',
    'researchapp:init',
    'researchapp:doctor',
    'researchapp:backup'
  ]) {
    assert.doesNotMatch(packageJson.scripts[name], /data\/user/);
  }
  assert.match(
    packageJson.scripts['researchapp:import-legacy-writing'],
    /--data-dir ~\/\.researchapp/
  );
});

test('development API reuse requires the exact canonical data-root fingerprint', async (t) => {
  const root = await mkdtemp(path.join(os.tmpdir(), 'researchapp-data-root-'));
  t.after(async () => {
    const { rm } = await import('node:fs/promises');
    await rm(root, { recursive: true, force: true });
  });

  const canonicalRoot = await realpath(root);
  const expected = createHash('sha256')
    .update('researchapp-data-root-v1\0', 'utf8')
    .update(canonicalRoot, 'utf8')
    .digest('hex');
  assert.equal(await dataRootFingerprint(root), expected);

  assert.doesNotThrow(() => assertMatchingDataRoot({
    instance: {
      identity_version: DATA_ROOT_IDENTITY_VERSION,
      data_root_fingerprint: expected
    }
  }, expected));
  assert.throws(
    () => assertMatchingDataRoot({ instance: {
      identity_version: DATA_ROOT_IDENTITY_VERSION,
      data_root_fingerprint: '0'.repeat(64)
    } }, expected, { apiUrl: 'http://127.0.0.1:8001', dataDir: root }),
    /different authoritative data root/
  );
  assert.throws(
    () => assertMatchingDataRoot({ status: 'ok' }, expected),
    /does not expose a verifiable/
  );
});

test('development API reuse rejects a stale schema even for the same data root', () => {
  assert.doesNotThrow(() => assertCompatibleSchema({ schema_version: 5 }, 5));
  assert.throws(
    () => assertCompatibleSchema({ schema_version: 4 }, 5, { apiUrl: 'http://127.0.0.1:8001' }),
    /reports schema v4.*expects v5/
  );
  assert.throws(
    () => assertCompatibleSchema({ status: 'ok' }, 5),
    /schema vunknown/
  );
});

test('managed readiness requires a live worker and a fresh backend boot identity', () => {
  const health = {
    instance: { boot_id: 'a'.repeat(32) },
    worker: { enabled: true, running: true, last_error: null }
  };
  assert.doesNotThrow(() => assertRunningWorker(health));
  assert.equal(readBackendBootId(health), 'a'.repeat(32));
  assert.throws(
    () => readBackendBootId(health, { previousBootId: 'a'.repeat(32) }),
    /previous backend boot/
  );
  assert.throws(
    () => readBackendBootId({ instance: { boot_id: 'not-a-boot-id' } }),
    /valid backend boot identity/
  );
  assert.throws(
    () => assertRunningWorker({
      worker: {
        enabled: true,
        running: false,
        last_error: 'SQLITE_BUSY'
      }
    }),
    /does not have a running background worker.*SQLITE_BUSY/
  );
  assert.throws(
    () => assertRunningWorker({ worker: { enabled: false, running: false } }),
    /does not have a running background worker/
  );
});

test('development startup reads the current schema version from the backend authority', async () => {
  let received;
  const version = await readBackendSchemaVersion(async (args) => {
    received = args;
    return '7\n';
  });
  assert.equal(version, 7);
  assert.deepEqual(received?.slice(0, 1), ['-c']);
  assert.match(received?.[1] ?? '', /backend\.researchapp\.database import SCHEMA_VERSION/);
  await assert.rejects(() => readBackendSchemaVersion(async () => 'unknown\n'), /Unable to determine/);
});
