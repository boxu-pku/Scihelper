import { mkdtemp, rm } from 'node:fs/promises';
import { randomBytes, timingSafeEqual } from 'node:crypto';
import http from 'node:http';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawn } from 'node:child_process';
import {
  assertRunningWorker,
  readBackendBootId
} from '../server/data-root-identity.mjs';

const e2ePrefix = 'researchapp-e2e-';
const projectRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const frontendDist = path.join(projectRoot, 'dist');
const python = process.env.RESEARCHAPP_PYTHON ?? path.join(
  projectRoot,
  '.venv',
  'bin',
  process.platform === 'win32' ? 'python.exe' : 'python'
);
const temporaryRoot = await mkdtemp(path.join(os.tmpdir(), e2ePrefix));
let frontendBuild = null;
let playwright = null;
let researchApp = null;
let controlServer = null;
let forwardedSignal = null;

function allocatePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once('error', reject);
    server.listen({ host: '127.0.0.1', port: 0, exclusive: true }, () => {
      const address = server.address();
      const port = typeof address === 'object' && address ? address.port : null;
      server.close((error) => {
        if (error) reject(error);
        else if (port) resolve(port);
        else reject(new Error('Could not allocate an isolated E2E port.'));
      });
    });
  });
}

async function removeManagedTemporaryRoot() {
  const resolvedRoot = path.resolve(temporaryRoot);
  const expectedParent = path.resolve(os.tmpdir());
  if (
    path.dirname(resolvedRoot) !== expectedParent
    || !path.basename(resolvedRoot).startsWith(e2ePrefix)
  ) {
    throw new Error(`Refusing to clean an unmanaged E2E path: ${resolvedRoot}`);
  }
  await rm(resolvedRoot, { recursive: true, force: true });
}

function forwardSignal(signal) {
  forwardedSignal = signal;
  if (frontendBuild && frontendBuild.exitCode === null && frontendBuild.signalCode === null) {
    frontendBuild.kill(signal);
  }
  if (playwright && playwright.exitCode === null && playwright.signalCode === null) {
    playwright.kill(signal);
  } else if (researchApp && researchApp.exitCode === null && researchApp.signalCode === null) {
    // Before Playwright starts, stop the production supervisor itself. SIGINT
    // lets it reap the API child in its normal cleanup path.
    researchApp.kill('SIGINT');
  }
}

process.once('SIGINT', () => forwardSignal('SIGINT'));
process.once('SIGTERM', () => forwardSignal('SIGTERM'));

function isLoopbackAddress(value) {
  return value === '127.0.0.1' || value === '::1' || value === '::ffff:127.0.0.1';
}

function tokensMatch(supplied, expected) {
  if (typeof supplied !== 'string') return false;
  const actualBytes = Buffer.from(supplied);
  const expectedBytes = Buffer.from(expected);
  return actualBytes.length === expectedBytes.length && timingSafeEqual(actualBytes, expectedBytes);
}

async function waitForManagedService(
  baseURL,
  child,
  { previousBootId = null, timeoutMs = 45_000 } = {}
) {
  const deadline = Date.now() + timeoutMs;
  let lastError = 'service not ready';
  while (Date.now() < deadline) {
    if (child.exitCode !== null || child.signalCode !== null) {
      throw new Error(`Managed ResearchApp exited before readiness (code=${child.exitCode}, signal=${child.signalCode}).`);
    }
    try {
      const [healthResponse, frontendResponse] = await Promise.all([
        fetch(`${baseURL}/api/v1/health`, { signal: AbortSignal.timeout(1200) }),
        fetch(`${baseURL}/`, { signal: AbortSignal.timeout(1200) })
      ]);
      const health = await healthResponse.json();
      const html = await frontendResponse.text();
      if (
        healthResponse.ok
        && health.status === 'ok'
        && health.service === 'researchapp-v2'
        && frontendResponse.ok
        && html.includes('<div id="root"></div>')
      ) {
        try {
          assertRunningWorker(health, { apiUrl: `${baseURL}/api/v1/health` });
          readBackendBootId(health, {
            apiUrl: `${baseURL}/api/v1/health`,
            previousBootId
          });
          return health;
        } catch (error) {
          lastError = error instanceof Error ? error.message : String(error);
        }
      } else {
        lastError = `health=${healthResponse.status}, frontend=${frontendResponse.status}`;
      }
    } catch (error) {
      lastError = error instanceof Error ? error.message : String(error);
    }
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  throw new Error(`Managed ResearchApp did not become ready: ${lastError}`);
}

async function waitForExit(child, timeoutMs = 8_000) {
  if (!child || child.exitCode !== null || child.signalCode !== null) return;
  await Promise.race([
    new Promise((resolve) => child.once('exit', resolve)),
    new Promise((_, reject) => setTimeout(() => reject(new Error('managed child shutdown timed out')), timeoutMs))
  ]);
}

async function buildFrontend() {
  const viteCli = path.join(projectRoot, 'node_modules', 'vite', 'bin', 'vite.js');
  const child = spawn(process.execPath, [viteCli, 'build'], {
    cwd: projectRoot,
    stdio: 'inherit',
    env: process.env
  });
  frontendBuild = child;
  const result = await new Promise((resolve, reject) => {
    child.once('error', reject);
    child.once('exit', (code, signal) => resolve({ code, signal }));
  });
  frontendBuild = null;
  if (result.code !== 0) {
    throw new Error(
      `Frontend build failed before E2E (code=${result.code}, signal=${result.signal}).`
    );
  }
}

async function stopManagedService() {
  const child = researchApp;
  researchApp = null;
  if (!child || child.exitCode !== null || child.signalCode !== null) return;
  // The production CLI owns a Uvicorn child. SIGINT follows the supervisor's
  // graceful KeyboardInterrupt path so restart tests cannot orphan the API.
  child.kill('SIGINT');
  try {
    await waitForExit(child);
  } catch {
    // This process and all of its data are created by this runner. Escalating
    // to SIGKILL is bounded to that exact child and prevents stale ports.
    child.kill('SIGKILL');
    await waitForExit(child).catch(() => undefined);
  }
}

function spawnManagedService(environment, baseURL, options = {}) {
  const child = spawn(
    python,
    [
      '-m',
      'backend.researchapp.cli',
      '--data-dir',
      temporaryRoot,
      'start',
      '--host',
      '127.0.0.1',
      '--web-port',
      environment.RESEARCHAPP_DEV_WEB_PORT,
      '--api-port',
      environment.RESEARCHAPP_API_PORT,
      '--dist-dir',
      frontendDist
    ],
    {
      cwd: projectRoot,
      stdio: 'inherit',
      env: environment
    }
  );
  researchApp = child;
  return waitForManagedService(baseURL, child, options);
}

async function closeControlServer() {
  if (!controlServer) return;
  const server = controlServer;
  controlServer = null;
  await new Promise((resolve) => server.close(resolve));
}

let exitCode = 1;
try {
  await buildFrontend();
  const apiPort = await allocatePort();
  let webPort = await allocatePort();
  while (webPort === apiPort) webPort = await allocatePort();
  let controlPort = await allocatePort();
  while (controlPort === apiPort || controlPort === webPort) controlPort = await allocatePort();
  const baseURL = `http://127.0.0.1:${webPort}`;
  const controlToken = randomBytes(32).toString('hex');
  const isolatedProcessEnvironment = Object.fromEntries(
    Object.entries(process.env).filter(([name]) => (
      !/^RESEARCHAPP_[A-Z0-9_]+_API_KEY(?:_SCOPE)?$/.test(name)
    ))
  );
  const managedEnvironment = {
    ...isolatedProcessEnvironment,
    // Managed E2E must never inspect or mutate the user's real system
    // keychain. Provider-capability reads use this deterministic empty
    // backend while write paths still exercise the same SecretStore boundary.
    PYTHON_KEYRING_BACKEND: 'keyring.backends.null.Keyring',
    RESEARCHAPP_E2E_MANAGED: '1',
    RESEARCHAPP_E2E_EXTERNAL_SERVER: '1',
    RESEARCHAPP_DATA_DIR: temporaryRoot,
    RESEARCHAPP_API_PORT: String(apiPort),
    RESEARCHAPP_DEV_WEB_PORT: String(webPort),
    RESEARCHAPP_ADDITIONAL_BROWSER_ORIGIN: baseURL,
    RESEARCHAPP_E2E_BOOK_COMPILE_HOLD_MS: '1500',
    RESEARCHAPP_SUPPRESS_ACCESS_LOG: '1'
  };

  let managedHealth = await spawnManagedService(managedEnvironment, baseURL);

  let restartChain = Promise.resolve();
  controlServer = http.createServer((request, response) => {
    const supplied = request.headers['x-researchapp-e2e-token'];
    if (
      request.method !== 'POST'
      || request.url !== '/restart'
      || !isLoopbackAddress(request.socket.remoteAddress)
      || !tokensMatch(Array.isArray(supplied) ? supplied[0] : supplied, controlToken)
    ) {
      response.writeHead(403, { 'content-type': 'application/json' });
      response.end(JSON.stringify({ error: 'forbidden' }));
      return;
    }
    restartChain = restartChain.then(async () => {
      const previousPid = researchApp?.pid ?? null;
      const previousBootId = readBackendBootId(managedHealth);
      await stopManagedService();
      managedHealth = await spawnManagedService(
        managedEnvironment,
        baseURL,
        { previousBootId }
      );
      const currentBootId = readBackendBootId(managedHealth, { previousBootId });
      return {
        previousPid,
        currentPid: researchApp?.pid ?? null,
        previousBootId,
        currentBootId
      };
    });
    void restartChain.then((processes) => {
      response.writeHead(200, { 'content-type': 'application/json', 'cache-control': 'no-store' });
      response.end(JSON.stringify({ status: 'ready', ...processes }));
    }).catch((error) => {
      response.writeHead(500, { 'content-type': 'application/json', 'cache-control': 'no-store' });
      response.end(JSON.stringify({ error: error instanceof Error ? error.message : String(error) }));
    });
  });
  await new Promise((resolve, reject) => {
    controlServer.once('error', reject);
    controlServer.listen({ host: '127.0.0.1', port: controlPort, exclusive: true }, resolve);
  });

  const playwrightCli = path.join(projectRoot, 'node_modules', '@playwright', 'test', 'cli.js');
  playwright = spawn(
    process.execPath,
    [playwrightCli, 'test', ...process.argv.slice(2)],
    {
      cwd: projectRoot,
      stdio: 'inherit',
      env: {
        ...managedEnvironment,
        RESEARCHAPP_E2E_CONTROL_URL: `http://127.0.0.1:${controlPort}/restart`,
        RESEARCHAPP_E2E_CONTROL_TOKEN: controlToken
      }
    }
  );

  exitCode = await new Promise((resolve, reject) => {
    playwright.once('error', reject);
    playwright.once('exit', (code, signal) => {
      if (typeof code === 'number') resolve(code);
      else if (signal === 'SIGINT') resolve(130);
      else if (signal === 'SIGTERM') resolve(143);
      else resolve(1);
    });
  });
} finally {
  await closeControlServer();
  await stopManagedService();
  await removeManagedTemporaryRoot();
}

if (forwardedSignal === 'SIGINT' && exitCode === 0) exitCode = 130;
if (forwardedSignal === 'SIGTERM' && exitCode === 0) exitCode = 143;
process.exitCode = exitCode;
