import { execFileSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const frontendRoot = path.resolve(__dirname, "..");
const marketRoot = path.resolve(frontendRoot, "..");
const workspaceRoot = path.resolve(marketRoot, "..");
const authRoot = path.join(workspaceRoot, "auth-platform");
const authDomainRoot = path.join(authRoot, "auth-domain-service");

const KRATOS_ADMIN_URL = process.env.KRATOS_ADMIN_URL ?? "http://127.0.0.1:4434";
const HYDRA_ADMIN_URL = process.env.HYDRA_ADMIN_URL ?? "http://127.0.0.1:4445";
const AUTH_WEB_URL = process.env.E2E_AUTH_WEB_URL ?? "http://127.0.0.1:4455";
const AUTH_DOMAIN_URL = process.env.E2E_AUTH_DOMAIN_URL ?? "http://127.0.0.1:4470";
const AUTH_DOMAIN_E2E_TOKEN = process.env.E2E_AUTH_DOMAIN_TOKEN
  ?? process.env.AUTH_DOMAIN_ORY_BRIDGE_TOKEN;
const AUTH_DOMAIN_DATABASE_PATH = process.env.E2E_AUTH_DOMAIN_DATABASE_PATH;
const AUTH_DOMAIN_CONTAINER = process.env.E2E_AUTH_DOMAIN_CONTAINER ?? "neko-ory-auth-domain-service-1";
const MARKET_WEB_URL = process.env.E2E_MARKET_WEB_URL ?? "http://127.0.0.1:5173";
const CLIENT_ID = process.env.VITE_OAUTH_CLIENT_ID ?? "neko-plugin-market-web-dev";

const testIdentities = [
  {
    username: "alice",
    email: "alice@neko-demo.com",
    displayName: "Alice Demo",
    password: "password123",
    emailVerified: true,
  },
  {
    username: "bob",
    email: "bob@neko-demo.com",
    displayName: "Bob Demo",
    password: "password123",
    emailVerified: true,
  },
  {
    username: "pending",
    email: "pending@neko-demo.com",
    displayName: "Pending Demo",
    password: "password123",
    emailVerified: false,
  },
  {
    username: "reviewer",
    email: "reviewer@neko-demo.com",
    displayName: "Reviewer Demo",
    password: "password123",
    emailVerified: true,
  },
  {
    username: "root",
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
  if (existing.ok) {
    const current = await existing.json() as {
      redirect_uris?: string[];
      grant_types?: string[];
      response_types?: string[];
      scope?: string;
      token_endpoint_auth_method?: string;
    };
    const supportsE2E = payload.redirect_uris.every((uri) => current.redirect_uris?.includes(uri))
      && payload.grant_types.every((grant) => current.grant_types?.includes(grant))
      && payload.response_types.every((type) => current.response_types?.includes(type))
      && payload.scope.split(" ").every((scope) => current.scope?.split(" ").includes(scope))
      && current.token_endpoint_auth_method === payload.token_endpoint_auth_method;
    if (supportsE2E) return;
  }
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
  return fetchJson<KratosIdentity>(`${KRATOS_ADMIN_URL}/admin/identities`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      schema_id: "default",
      traits: {
        username: identity.username,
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

async function resolveAuthUser(identity: (typeof testIdentities)[number], kratosIdentityId: string) {
  if (!AUTH_DOMAIN_E2E_TOKEN) {
    throw new Error("E2E_AUTH_DOMAIN_TOKEN is required to prepare Auth Domain identities.");
  }
  return fetchJson<{ authUser: { id: string } }>(`${AUTH_DOMAIN_URL}/internal/session/resolve`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-auth-domain-token": AUTH_DOMAIN_E2E_TOKEN,
    },
    body: JSON.stringify({
      kratosIdentityId,
      emailVerified: identity.emailVerified,
      traits: {
        username: identity.username,
        email: identity.email,
        display_name: identity.displayName,
      },
    }),
  });
}

function bootstrapAuthOwner(authUserId: string) {
  if (!AUTH_DOMAIN_DATABASE_PATH) {
    execFileSync(
      "docker",
      [
        "exec",
        AUTH_DOMAIN_CONTAINER,
        "node",
        "--experimental-sqlite",
        "dist/bootstrap-admin.js",
        authUserId,
      ],
      { stdio: "inherit" },
    );
    return;
  }
  execFileSync("npm", ["run", "build"], {
    cwd: authDomainRoot,
    stdio: "inherit",
  });
  execFileSync(
    "node",
    ["--experimental-sqlite", path.join(authDomainRoot, "dist", "bootstrap-admin.js"), authUserId],
    {
      cwd: authDomainRoot,
      env: {
        ...process.env,
        AUTH_DOMAIN_DATABASE_PATH,
      },
      stdio: "inherit",
    },
  );
}

async function globalSetup() {
  if (process.env.E2E_SKIP_GLOBAL_MARKET_RESET !== "true") {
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
  }

  await waitForJson(`${KRATOS_ADMIN_URL}/health/ready`, "Kratos admin");
  await waitForJson(`${HYDRA_ADMIN_URL}/health/ready`, "Hydra admin");
  await waitForStatus(`${AUTH_WEB_URL}/api/account/session`, "Auth web", [200, 401]);
  await waitForJson(`${AUTH_DOMAIN_URL}/health`, "Auth Domain");
  await ensureHydraClient();
  let rootAuthUserId = "";
  for (const identity of testIdentities) {
    const kratosIdentity = await createIdentity(identity);
    if (!identity.emailVerified) continue;
    const resolved = await resolveAuthUser(identity, kratosIdentity.id);
    if (identity.email === "root@example.com") rootAuthUserId = resolved.authUser.id;
  }
  if (!rootAuthUserId) throw new Error("Root Auth User was not resolved");
  bootstrapAuthOwner(rootAuthUserId);
}

export default globalSetup;
