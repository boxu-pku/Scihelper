import { defineConfig, devices } from '@playwright/test';
import os from 'node:os';
import path from 'node:path';

const e2ePrefix = 'researchapp-e2e-';
const dataDir = process.env.RESEARCHAPP_DATA_DIR;
const webPort = Number(process.env.RESEARCHAPP_DEV_WEB_PORT);
const apiPort = Number(process.env.RESEARCHAPP_API_PORT);

function isValidPort(port: number): boolean {
  return Number.isInteger(port) && port >= 1024 && port <= 65_535;
}

const isManagedDataDir = Boolean(
  dataDir
  && path.dirname(path.resolve(dataDir)) === path.resolve(os.tmpdir())
  && path.basename(path.resolve(dataDir)).startsWith(e2ePrefix)
);

if (
  process.env.RESEARCHAPP_E2E_MANAGED !== '1'
  || !isManagedDataDir
  || !isValidPort(webPort)
  || !isValidPort(apiPort)
  || webPort === apiPort
) {
  throw new Error(
    'E2E tests require the isolated runner. Use `npm run test:e2e`; '
    + 'direct Playwright runs are refused to protect the real ResearchApp data directory.'
  );
}

const baseURL = `http://127.0.0.1:${webPort}`;
const managedServer = process.env.RESEARCHAPP_E2E_EXTERNAL_SERVER === '1';

export default defineConfig({
  testDir: './e2e',
  outputDir: 'test-results/playwright-artifacts',
  timeout: 45_000,
  expect: { timeout: 8_000 },
  // One worker is intentional: the durable-restart scenario restarts the one
  // managed local service shared by a project. Parallel pages would turn that
  // release check into a race and could report unrelated failures.
  workers: 1,
  fullyParallel: false,
  reporter: [['list']],
  use: {
    baseURL,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'retain-on-failure'
  },
  projects: [
    {
      name: 'chromium-1440',
      use: { ...devices['Desktop Chrome'], channel: 'chromium', viewport: { width: 1440, height: 900 } }
    },
    {
      name: 'chromium-1024',
      use: { ...devices['Desktop Chrome'], channel: 'chromium', viewport: { width: 1024, height: 768 } }
    },
    {
      name: 'chromium-768',
      use: { ...devices['Desktop Chrome'], channel: 'chromium', viewport: { width: 768, height: 900 } }
    },
    {
      name: 'chromium-390',
      use: {
        ...devices['iPhone 13'],
        browserName: 'chromium',
        channel: 'chromium',
        viewport: { width: 390, height: 844 }
      }
    },
    {
      name: 'firefox-desktop',
      grep: /@cross-browser/,
      use: { ...devices['Desktop Firefox'], viewport: { width: 1440, height: 900 } }
    },
    {
      name: 'webkit-desktop',
      grep: /@cross-browser/,
      use: { ...devices['Desktop Safari'], viewport: { width: 1440, height: 900 } }
    }
  ],
  // scripts/run-e2e.mjs owns this process so a test can perform a real,
  // authenticated restart. Keep a fallback only for configuration diagnosis;
  // the guard above still refuses direct, unmanaged Playwright invocation.
  webServer: managedServer ? undefined : {
    command: 'npm run dev',
    url: baseURL,
    reuseExistingServer: false,
    timeout: 120_000
  }
});
