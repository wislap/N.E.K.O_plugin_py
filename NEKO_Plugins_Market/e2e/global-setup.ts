import { execFileSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";
import type { FullConfig } from "@playwright/test";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const frontendRoot = path.resolve(__dirname, "..");
const marketRoot = path.resolve(frontendRoot, "..");

const KRATOS_ADMIN_URL = process.env.KRATOS_ADMIN_URL ?? "http://127.0.0.1:4434";
const HYDRA_ADMIN_URL = process.env.HYDRA_ADMIN_URL ?? "http://127.0.0.1:4445";
const AUTH_WEB_URL = process.env.E2E_AUTH_WEB_URL ?? "http://127.0.0.1:4455";
const MARKET_WEB_URL = process.env.E2E_MARKET_WEB_URL ?? "http://127.0.0.1:5173";
const CLIENT_ID = process.env.VITE_OAUTH_CLIENT_ID ?? "neko-plugin-market-web-dev";

const testIdentities = [
  {
    email: "alice@neko-demo.com",
    displayName: "Alice Demo",
    password: "password123",
    emailVerified: true,
  },
  {
    email: "pending@neko-demo.com",
    displayName: "Pending Demo",
    password: "password123",
    emailVerified: false,
  },
  {
    email: "reviewer@neko-demo.com",
    displayName: "Reviewer Demo",
    password: "password123",
    emailVerified: true,
  },
  {
    email: "root@example.com",
    displayName: "Root",
    password: "password",
    emailVerified: true,
  },
];

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  const text = await response.text();
  if (!response.ok) {
    throw new Error(`${init?.method ?? "GET"} ${url} failed: ${response.status} ${text}`);
  }
  return text ? JSON.parse(text) as T : {} as T;
}

async function waitForJson(url: string, label: string) {
  const deadline = Date.now() + 20_000;
  let lastError: unknown;

  while (Date.now() < deadline) {
    try {
      await fetchJson<unknown>(url);
      return;
    } catch (error) {
      lastError = error;
      await new Promise((resolve) => setTimeout(resolve, 500));
    }
  }

  throw new Error(`${label} is not ready at ${url}: ${String(lastError)}`);
}

async function waitForStatus(url: string, label: string, okStatuses: number[]) {
  const deadline = Date.now() + 20_000;
  let lastStatus = 0;
  let lastError: unknown;

  while (Date.now() < deadline) {
    try {
      const response = await fetch(url);
      lastStatus = response.status;
      if (okStatuses.includes(response.status)) {
        return;
      }
    } catch (error) {
      lastError = error;
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }

  throw new Error(
    `${label} is not ready at ${url}: status=${lastStatus} error=${String(lastError)}`,
  );
}

async function ensureHydraClient() {
  const payload = {
    client_id: CLIENT_ID,
    client_name: "N.E.K.O Plugin Market Web E2E",
    redirect_uris: [
      `${MARKET_WEB_URL}/oauth/callback`,
      "http://localhost:5173/oauth/callback",
    ],
    grant_types: ["authorization_code", "refresh_token"],
    response_types: ["code"],
    scope: "openid email profile offline",
    token_endpoint_auth_method: "none",
    skip_consent: false,
  };

  const existing = await fetch(`${HYDRA_ADMIN_URL}/admin/clients/${CLIENT_ID}`);
  const method = existing.ok ? "PUT" : "POST";
  const url = existing.ok
    ? `${HYDRA_ADMIN_URL}/admin/clients/${CLIENT_ID}`
    : `${HYDRA_ADMIN_URL}/admin/clients`;

  await fetchJson(url, {
    method,
    headers: { "content-type": "application/json" },
    body: JSON.stringify(payload),
  });
}

type KratosIdentity = {
  id: string;
};

async function deleteIdentitiesForEmail(email: string) {
  const identities = await fetchJson<KratosIdentity[]>(
    `${KRATOS_ADMIN_URL}/admin/identities?credentials_identifier=${encodeURIComponent(email)}`,
  );

  await Promise.all(
    identities.map(async (identity) => {
      const response = await fetch(`${KRATOS_ADMIN_URL}/admin/identities/${identity.id}`, {
        method: "DELETE",
      });
      if (!response.ok && response.status !== 404) {
        throw new Error(`DELETE identity ${identity.id} failed: ${response.status} ${await response.text()}`);
      }
    }),
  );
}

async function createIdentity(identity: (typeof testIdentities)[number]) {
  await deleteIdentitiesForEmail(identity.email);
  await fetchJson(`${KRATOS_ADMIN_URL}/admin/identities`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      schema_id: "default",
      traits: {
        email: identity.email,
        display_name: identity.displayName,
      },
      credentials: {
        password: {
          config: {
            password: identity.password,
          },
        },
      },
      verifiable_addresses: [
        {
          value: identity.email,
          verified: identity.emailVerified,
          via: "email",
          status: identity.emailVerified ? "completed" : "pending",
        },
      ],
      state: "active",
    }),
  });
}

async function globalSetup(_config: FullConfig) {
  execFileSync("uv", ["run", "python", "scripts/dev_reset.py"], {
    cwd: marketRoot,
    env: {
      ...process.env,
      DEMO_SEED_ENABLED: "true",
      ENVIRONMENT: "development",
      UV_CACHE_DIR: ".uv-cache",
    },
    stdio: "inherit",
  });

  await waitForJson(`${KRATOS_ADMIN_URL}/health/ready`, "Kratos admin");
  await waitForJson(`${HYDRA_ADMIN_URL}/health/ready`, "Hydra admin");
  await waitForStatus(`${AUTH_WEB_URL}/api/account/session`, "Auth web", [200, 401]);
  await ensureHydraClient();
  for (const identity of testIdentities) {
    await createIdentity(identity);
  }
}

export default globalSetup;
