#!/usr/bin/env sh
set -eu

ROOT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
FRONTEND_DIR="$ROOT_DIR/NEKO_Plugins_Market"
AUTH_ENV_FILE="${MARKET_E2E_AUTH_ENV_FILE:-$ROOT_DIR/../auth-platform/.env}"
AUTH_DOMAIN_CONTAINER="${MARKET_E2E_AUTH_DOMAIN_CONTAINER:-neko-ory-auth-domain-service-1}"
E2E_LOCK_FILE="${MARKET_E2E_LOCK_FILE:-/tmp/neko-market-e2e.lock}"
E2E_RUN_DIR="$(mktemp -d)"
E2E_DATABASE_PATH="$E2E_RUN_DIR/plugin_market.db"
FAULT_E2E="false"

cleanup() {
  rm -rf "$E2E_RUN_DIR"
}
trap cleanup EXIT INT TERM

for argument in "$@"; do
  case "$argument" in
    *github-failure-recovery.spec.ts*) FAULT_E2E="true" ;;
  esac
done

if [ "$FAULT_E2E" = "true" ]; then
  for argument in "$@"; do
    case "$argument" in
      *.spec.ts|*.spec.ts:*)
        case "$argument" in
          *github-failure-recovery.spec.ts*) ;;
          *)
            echo "GitHub fault-injection E2E cannot share one Market backend with real-GitHub specs." >&2
            exit 2
            ;;
        esac
        ;;
    esac
  done
fi

container_env_value() {
  key="$1"
  docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$AUTH_DOMAIN_CONTAINER" 2>/dev/null \
    | sed -n "s/^$key=//p"
}

if [ -f "$AUTH_ENV_FILE" ]; then
  set -a
  # shellcheck disable=SC1090
  . "$AUTH_ENV_FILE"
  set +a
fi

if [ -z "${E2E_AUTH_DOMAIN_TOKEN:-}" ]; then
  E2E_AUTH_DOMAIN_TOKEN="${AUTH_DOMAIN_ORY_BRIDGE_TOKEN:-}"
  export E2E_AUTH_DOMAIN_TOKEN
fi

if [ -z "${E2E_AUTH_DOMAIN_TOKEN:-}" ] && command -v docker >/dev/null 2>&1; then
  E2E_AUTH_DOMAIN_TOKEN="$(container_env_value AUTH_DOMAIN_ORY_BRIDGE_TOKEN)"
  export E2E_AUTH_DOMAIN_TOKEN
fi

if [ -z "${AUTHORIZATION_INTERNAL_TOKEN:-}" ] && command -v docker >/dev/null 2>&1; then
  AUTHORIZATION_INTERNAL_TOKEN="$(container_env_value AUTHORIZATION_INTERNAL_TOKEN)"
  export AUTHORIZATION_INTERNAL_TOKEN
fi

if [ -z "${AUTH_DOMAIN_MARKET_TOKEN:-}" ] && command -v docker >/dev/null 2>&1; then
  AUTH_DOMAIN_MARKET_TOKEN="$(container_env_value AUTH_DOMAIN_MARKET_TOKEN)"
  export AUTH_DOMAIN_MARKET_TOKEN
fi

if [ "$FAULT_E2E" != "true" ] \
  && [ -z "${GITHUB_TOKEN:-}" ] \
  && command -v gh >/dev/null 2>&1; then
  GITHUB_TOKEN="$(gh auth token 2>/dev/null || true)"
  export GITHUB_TOKEN
fi

if [ -z "${E2E_AUTH_DOMAIN_TOKEN:-}" ] \
  || [ -z "${AUTHORIZATION_INTERNAL_TOKEN:-}" ] \
  || [ -z "${AUTH_DOMAIN_MARKET_TOKEN:-}" ]; then
  cat >&2 <<EOF
Auth integration tokens are unavailable. Set E2E_AUTH_DOMAIN_TOKEN and
AUTHORIZATION_INTERNAL_TOKEN plus AUTH_DOMAIN_MARKET_TOKEN, or start
$AUTH_DOMAIN_CONTAINER before retrying.
EOF
  exit 1
fi

if [ "$FAULT_E2E" != "true" ] && [ -z "${GITHUB_TOKEN:-}" ]; then
  echo "GITHUB_TOKEN is required for repeatable real GitHub E2E requests." >&2
  exit 1
fi

if ! command -v flock >/dev/null 2>&1; then
  echo "flock is required to serialize E2E access to shared Auth services and ports." >&2
  exit 1
fi

DATABASE_URL="sqlite+aiosqlite:///$E2E_DATABASE_PATH"
E2E_MARKET_DATABASE_PATH="$E2E_DATABASE_PATH"
E2E_SKIP_GLOBAL_MARKET_RESET="true"
E2E_ISOLATE_MARKET_SERVERS="true"
export DATABASE_URL E2E_MARKET_DATABASE_PATH E2E_SKIP_GLOBAL_MARKET_RESET E2E_ISOLATE_MARKET_SERVERS

cd "$ROOT_DIR"
ENVIRONMENT=development UV_CACHE_DIR="$ROOT_DIR/.uv-cache" uv run alembic upgrade head
DEMO_SEED_ENABLED=true ENVIRONMENT=development UV_CACHE_DIR="$ROOT_DIR/.uv-cache" \
  uv run python scripts/dev_seed.py

# Kratos/Hydra/Auth Domain and the Market ports are shared by local E2E runs.
# Keep the lock through global setup, browser execution, and web-server teardown.
exec 9>"$E2E_LOCK_FILE"
echo "Waiting for the shared E2E lock: $E2E_LOCK_FILE"
flock 9

cd "$FRONTEND_DIR"
if [ "$#" -gt 0 ]; then
  if [ "$FAULT_E2E" = "true" ]; then
    GITHUB_API_BASE_URL="http://127.0.0.1:4399" \
    GITHUB_API_TIMEOUT_SECONDS="0.2" \
      npm run test:e2e -- "$@"
  else
    E2E_EXCLUDE_GITHUB_FAILURE_SPECS="true" npm run test:e2e -- "$@"
  fi
  exit 0
fi

# The normal suite uses real GitHub. Fault-injection specs need a separate
# backend process whose GitHub boundary points at their local HTTP fixture.
E2E_EXCLUDE_GITHUB_FAILURE_SPECS="true" npm run test:e2e
GITHUB_API_BASE_URL="http://127.0.0.1:4399" \
GITHUB_API_TIMEOUT_SECONDS="0.2" \
  npm run test:e2e -- e2e/github-failure-recovery.spec.ts
