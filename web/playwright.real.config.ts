import { defineConfig, devices } from '@playwright/test';

const chromePath = 'C:/Program Files/Google/Chrome/Application/chrome.exe';

export default defineConfig({
  testDir: './tests/e2e',
  testMatch: 'real-http.spec.ts',
  fullyParallel: false,
  retries: 0,
  reporter: 'list',
  outputDir: 'test-results/real-http',
  use: {
    baseURL: process.env.PW_BASE_URL ?? 'http://127.0.0.1:5173',
    browserName: 'chromium',
    launchOptions: { executablePath: chromePath },
    trace: 'retain-on-failure',
  },
  projects: [
    { name: 'chrome-desktop-real-http', use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 1000 } } },
  ],
});
