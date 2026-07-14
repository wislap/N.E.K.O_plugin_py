import { defineConfig, devices } from '@playwright/test';

const authDomainUrl = process.env.E2E_AUTH_DOMAIN_URL ?? 'http://127.0.0.1:4470';
const authorizationToken = process.env.AUTHORIZATION_INTERNAL_TOKEN ?? 'local-e2e-authorization-token';

export default defineConfig({
  testDir: './e2e',
  globalSetup: './e2e/global-setup.ts',
  timeout: 30_000,
  expect: {
    timeout: 8_000
  },
  fullyParallel: false,
  reporter: [['list']],
  use: {
    baseURL: 'http://127.0.0.1:5173',
    trace: 'on-first-retry'
  },
  webServer: [
    {
      command: 'cd .. && UV_CACHE_DIR=.uv-cache uv run uvicorn app.main:app --host 127.0.0.1 --port 8000',
      url: 'http://127.0.0.1:8000/health',
      reuseExistingServer: true,
      timeout: 30_000,
      env: {
        ENVIRONMENT: 'development',
        SECRET_KEY: 'local-e2e-market-secret',
        AUTH_DOMAIN_SERVICE_URL: authDomainUrl,
        AUTHORIZATION_INTERNAL_TOKEN: authorizationToken
      }
    },
    {
      command: 'npm run dev -- --host 127.0.0.1 --port 5173',
      url: 'http://127.0.0.1:5173',
      reuseExistingServer: true,
      timeout: 30_000,
      env: {
        VITE_API_BASE_URL: 'http://localhost:8000/api/v1',
        VITE_ORY_HYDRA_PUBLIC_URL: 'http://127.0.0.1:4444',
        VITE_ORY_AUTH_WEB_URL: 'http://127.0.0.1:4455',
        VITE_OAUTH_CLIENT_ID: 'neko-plugin-market-web-dev',
        VITE_OAUTH_SCOPES: 'openid email profile offline',
        VITE_OAUTH_REDIRECT_URI: 'http://127.0.0.1:5173/oauth/callback'
      }
    }
  ],
  projects: [
    {
      name: 'chromium',
      use: {
        ...devices['Desktop Chrome'],
        launchOptions: {
          executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH ?? '/usr/bin/google-chrome-stable'
        }
      }
    }
  ]
});
