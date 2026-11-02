import { access, mkdir } from 'node:fs/promises';
import { execFile, spawn } from 'node:child_process';
import { promisify } from 'node:util';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  assertCompatibleSchema,
  assertMatchingDataRoot,
  assertRunningWorker,
  dataRootFingerprint,
  defaultResearchAppDataDir,
  readBackendBootId,
  readBackendSchemaVersion
} from './data-root-identity.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const apiPort = Number(process.env.RESEARCHAPP_API_PORT ?? 8001);
const frontendPort = Number(process.env.RESEARCHAPP_DEV_WEB_PORT ?? 5173);
const dataDir = path.resolve(
  process.env.RESEARCHAPP_DATA_DIR ?? defaultResearchAppDataDir(os.homedir())
);
const apiUrl = `http://127.0.0.1:${apiPort}`;
const managedE2E = process.env.RESEARCHAPP_E2E_MANAGED === '1';
await mkdir(dataDir, { recursive: true });
const expectedDataRootFingerprint = await dataRootFingerprint(dataDir);

async function exists(filePath) {
  try {
    await access(filePath);
    return true;
  } catch {
    return false;
  }
}

const venvPython = path.join(projectRoot, '.venv', 'bin', process.platform === 'win32' ? 'python.exe' : 'python');
const python = process.env.RESEARCHAPP_PYTHON ?? ((await exists(venvPython)) ? venvPython : (process.platform === 'win32' ? 'python' : 'python3'));
const execFileAsync = promisify(execFile);
const expectedSchemaVersion = await readBackendSchemaVersion(async (args) => {
  const result = await execFileAsync(python, args, {
    cwd: projectRoot,
    env: { ...process.env, RESEARCHAPP_DATA_DIR: dataDir }
  });
  return result.stdout;
});

async function readHealthyApi() {
  try {
    const response = await fetch(`${apiUrl}/api/v1/health`, { signal: AbortSignal.timeout(1200) });
    const health = await response.json();
    return response.ok && health.service === 'researchapp-v2' && health.status === 'ok' ? health : null;
  } catch {
    return null;
  }
}

async function hasHealthyFrontend() {
  try {
    const response = await fetch(`http://127.0.0.1:${frontendPort}/`, { signal: AbortSignal.timeout(1200) });
    const html = await response.text();
    return response.ok && html.includes('<div id="root"></div>') && html.includes('ResearchApp · 本机科研工作台');
  } catch {
    return false;
  }
}

async function waitForApi(child, timeoutMs = 20_000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (child.exitCode !== null) throw new Error(`ResearchApp API exited with code ${child.exitCode}`);
    const health = await readHealthyApi();
    if (health) {
      assertMatchingDataRoot(health, expectedDataRootFingerprint, { apiUrl, dataDir });
      assertCompatibleSchema(health, expectedSchemaVersion, { apiUrl });
      if (managedE2E) {
        assertRunningWorker(health, { apiUrl });
        readBackendBootId(health, { apiUrl });
      }
      return health;
    }
    await new Promise((resolve) => setTimeout(resolve, 300));
  }
  throw new Error(`ResearchApp API did not become ready at ${apiUrl}`);
}

let api = null;
const existingApiHealth = await readHealthyApi();
if (existingApiHealth) {
  if (managedE2E) {
    throw new Error(`Managed E2E refuses to reuse an existing API at ${apiUrl}`);
  }
  assertMatchingDataRoot(existingApiHealth, expectedDataRootFingerprint, { apiUrl, dataDir });
  assertCompatibleSchema(existingApiHealth, expectedSchemaVersion, { apiUrl });
  console.log(`Reusing ResearchApp v2 API at ${apiUrl}`);
} else {
  const initialization = await execFileAsync(
    python,
    ['-m', 'backend.researchapp.cli', '--data-dir', dataDir, 'init'],
    {
      cwd: projectRoot,
      env: { ...process.env, RESEARCHAPP_DATA_DIR: dataDir }
    }
  );
  if (initialization.stdout.trim()) console.log(initialization.stdout.trim());
  api = spawn(
    python,
    [
      '-m',
      'uvicorn',
      'backend.researchapp.app:create_app',
      '--factory',
      '--host',
      '127.0.0.1',
      '--port',
      String(apiPort)
    ],
    {
      cwd: projectRoot,
      stdio: 'inherit',
      env: { ...process.env, RESEARCHAPP_DATA_DIR: dataDir }
    }
  );
  await waitForApi(api).catch((error) => {
    api?.kill('SIGTERM');
    throw error;
  });
  console.log(`ResearchApp v2 API ready at ${apiUrl}`);
  console.log(`Authoritative data directory: ${dataDir}`);
}

const viteBin = path.join(projectRoot, 'node_modules', '.bin', process.platform === 'win32' ? 'vite.cmd' : 'vite');
let vite = null;
if (await hasHealthyFrontend()) {
  if (managedE2E) {
    await terminateChild(api);
    api = null;
    throw new Error(
      `Managed E2E refuses to reuse an existing frontend at http://127.0.0.1:${frontendPort}`
    );
  }
  console.log(`Reusing ResearchApp frontend at http://127.0.0.1:${frontendPort}`);
} else {
  vite = spawn(viteBin, ['--host', '127.0.0.1', '--port', String(frontendPort), '--strictPort', '--force'], {
    cwd: projectRoot,
    stdio: 'inherit',
    env: {
      ...process.env,
      RESEARCHAPP_API_URL: apiUrl,
      RESEARCHAPP_API_PORT: String(apiPort)
    }
  });
}

function waitForChildExit(child, timeoutMs = 8_000) {
  if (!child || child.exitCode !== null || child.signalCode !== null) return Promise.resolve();
  return Promise.race([
    new Promise((resolve) => child.once('exit', resolve)),
    new Promise((_, reject) => {
      const timer = setTimeout(
        () => reject(new Error(`child process ${child.pid ?? 'unknown'} did not exit`)),
        timeoutMs
      );
      timer.unref();
    })
  ]);
}

async function terminateChild(child) {
  if (!child || child.exitCode !== null || child.signalCode !== null) return;
  child.kill('SIGTERM');
  try {
    await waitForChildExit(child);
  } catch {
    // Both children were started by this exact development-service process.
    // A bounded forced stop prevents a half-closed API from being reused by
    // the durable-restart acceptance test.
    child.kill('SIGKILL');
    await waitForChildExit(child, 2_000).catch(() => undefined);
  }
}

let shutdownPromise = null;
function shutdown(code = 0) {
  if (shutdownPromise) return shutdownPromise;
  const exitingVite = vite;
  const exitingApi = api;
  vite = null;
  api = null;
  shutdownPromise = Promise.allSettled([
    terminateChild(exitingVite),
    terminateChild(exitingApi)
  ]).then(() => {
    process.exit(code);
  });
  return shutdownPromise;
}

vite?.on('exit', (code) => void shutdown(code ?? 0));
api?.on('exit', (code) => void shutdown(code ?? 0));
process.on('SIGINT', () => void shutdown(0));
process.on('SIGTERM', () => void shutdown(0));
