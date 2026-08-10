#!/usr/bin/env sh
set -eu

ROOT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
ENV_FILE="$ROOT_DIR/.env.production"
EXAMPLE_FILE="$ROOT_DIR/.env.production.example"
COMPOSE_FILE="$ROOT_DIR/docker-compose.prod.yml"
POSTGRES_COMPOSE_FILE="$ROOT_DIR/docker-compose.postgres.yml"
POSTGRES_REHEARSAL_COMPOSE_FILE="$ROOT_DIR/docker-compose.postgres-rehearsal.yml"
SECRETS_DIR="$ROOT_DIR/secrets"

usage() {
  cat <<'EOF'
Usage: scripts/prod_compose.sh <command>

Commands:
  init      Create .env.production from the example if it does not exist
  config    Render the production compose config
  build     Build production images
  up        Build and start the Caddy + frontend + backend stack
  down      Stop the production stack
  logs      Follow production stack logs
  backup    Run the SQLite online backup job
  postgres-config   Render the PostgreSQL 18 production config
  postgres-build    Build images for the PostgreSQL stack
  postgres-init     Initialize reference data in an empty migrated PostgreSQL database
  postgres-stats    Enable pg_stat_statements and show the top database queries
  postgres-up       Start the stack with the PostgreSQL 18 override
  postgres-down     Stop the PostgreSQL 18 stack
  postgres-backup   Run a verified PostgreSQL pg_dump backup
  postgres-rehearse-copy   Copy a verified SQLite backup into isolated rehearsal PG
  postgres-rehearsal-down  Stop the isolated rehearsal project (keeps its volume)
  postgres-cutover-copy --confirm-writers-stopped
             Copy a final verified SQLite backup into production PostgreSQL
EOF
}

ensure_env() {
  if [ ! -f "$ENV_FILE" ]; then
    cp "$EXAMPLE_FILE" "$ENV_FILE"
    cat >&2 <<EOF
Created $ENV_FILE from .env.production.example.
Edit it before starting production:
  - SECRET_KEY
  - MARKET_SITE_ADDRESS
  - FRONTEND_BASE_URL
  - ALLOWED_HOSTS
EOF
    exit 1
  fi
}

guard_placeholders() {
  if grep -Eq 'change-me-with-openssl-rand-hex-32' "$ENV_FILE"; then
    cat >&2 <<EOF
$ENV_FILE still contains placeholder secrets.
Please update SECRET_KEY before starting production.
EOF
    exit 1
  fi
}

compose() {
  docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" "$@"
}

compose_postgres() {
  docker compose --env-file "$ENV_FILE" \
    -f "$COMPOSE_FILE" -f "$POSTGRES_COMPOSE_FILE" "$@"
}

compose_postgres_rehearsal() {
  docker compose --project-name neko-market-pg-rehearsal \
    --env-file "$ENV_FILE" \
    -f "$COMPOSE_FILE" \
    -f "$POSTGRES_COMPOSE_FILE" \
    -f "$POSTGRES_REHEARSAL_COMPOSE_FILE" "$@"
}

ensure_postgres_secrets() {
  validate_secret_file "${MARKET_PG_ADMIN_PASSWORD_FILE:-}" \
    MARKET_PG_ADMIN_PASSWORD_FILE "$SECRETS_DIR/market_pg_admin_password"
  validate_secret_file "${MARKET_PG_APP_PASSWORD_FILE:-}" \
    MARKET_PG_APP_PASSWORD_FILE "$SECRETS_DIR/market_pg_app_password"
  validate_secret_file "${MARKET_PG_MIGRATOR_PASSWORD_FILE:-}" \
    MARKET_PG_MIGRATOR_PASSWORD_FILE "$SECRETS_DIR/market_pg_migrator_password"
  validate_secret_file "${MARKET_PG_APP_DATABASE_URL_FILE:-}" \
    MARKET_PG_APP_DATABASE_URL_FILE "$SECRETS_DIR/market_pg_app_database_url"
  validate_secret_file "${MARKET_PG_MIGRATION_DATABASE_URL_FILE:-}" \
    MARKET_PG_MIGRATION_DATABASE_URL_FILE "$SECRETS_DIR/market_pg_migration_database_url"
  validate_secret_file "${MARKET_PG_BACKUP_PGPASS_FILE:-}" \
    MARKET_PG_BACKUP_PGPASS_FILE "$SECRETS_DIR/market_pg_backup_pgpass"
}

dotenv_value() {
  key="$1"
  value=$(sed -n "s/^${key}=//p" "$ENV_FILE" | tail -n 1)
  case "$value" in
    \"*\") value=${value#\"}; value=${value%\"} ;;
    \'*\') value=${value#\'}; value=${value%\'} ;;
  esac
  printf '%s' "$value"
}

validate_secret_file() {
  secret_path=$(configured_file_path "$1" "$2" "$3")
  if [ ! -s "$secret_path" ]; then
    echo "Missing PostgreSQL secret: $secret_path" >&2
    exit 1
  fi
}

configured_file_path() {
  secret_path="$1"
  env_key="$2"
  default_path="$3"
  if [ -z "$secret_path" ]; then
    secret_path=$(dotenv_value "$env_key")
  fi
  if [ -z "$secret_path" ]; then
    secret_path="$default_path"
  fi
  case "$secret_path" in
    /*) ;;
    *) secret_path="$ROOT_DIR/$secret_path" ;;
  esac
  printf '%s\n' "$secret_path"
}

ensure_postgres_rehearsal_inputs() {
  rehearsal_url_file="${MARKET_PG_REHEARSAL_MIGRATION_DATABASE_URL_FILE:-}"
  if [ -z "$rehearsal_url_file" ]; then
    rehearsal_url_file=$(dotenv_value MARKET_PG_REHEARSAL_MIGRATION_DATABASE_URL_FILE)
  fi
  if [ -z "$rehearsal_url_file" ]; then
    rehearsal_url_file="$SECRETS_DIR/market_pg_rehearsal_migration_database_url"
  fi
  case "$rehearsal_url_file" in
    /*) ;;
    *) rehearsal_url_file="$ROOT_DIR/$rehearsal_url_file" ;;
  esac
  validate_secret_file "$rehearsal_url_file" \
    MARKET_PG_REHEARSAL_MIGRATION_DATABASE_URL_FILE \
    "$SECRETS_DIR/market_pg_rehearsal_migration_database_url"
  python3 "$ROOT_DIR/scripts/validate_postgresql_target.py" \
    --url-file "$rehearsal_url_file" \
    --expected-host market-db \
    --expected-database neko_market_rehearsal

  source_backup="${MARKET_PG_REHEARSAL_SOURCE_BACKUP:-}"
  if [ -z "$source_backup" ]; then
    source_backup=$(dotenv_value MARKET_PG_REHEARSAL_SOURCE_BACKUP)
  fi
  if [ -z "$source_backup" ]; then
    echo "MARKET_PG_REHEARSAL_SOURCE_BACKUP is required" >&2
    exit 1
  fi
  case "$source_backup" in
    /*) ;;
    *) source_backup="$ROOT_DIR/$source_backup" ;;
  esac
  if [ ! -s "$source_backup" ] || [ ! -s "${source_backup}.sha256" ]; then
    echo "SQLite backup or checksum is missing: $source_backup" >&2
    exit 1
  fi

  report_dir="${MARKET_PG_REHEARSAL_REPORT_DIR:-}"
  if [ -z "$report_dir" ]; then
    report_dir=$(dotenv_value MARKET_PG_REHEARSAL_REPORT_DIR)
  fi
  if [ -z "$report_dir" ]; then
    report_dir="$ROOT_DIR/migration-reports"
  fi
  case "$report_dir" in
    /*) ;;
    *) report_dir="$ROOT_DIR/$report_dir" ;;
  esac
  mkdir -p "$report_dir"
  work_dir="$report_dir/.work"
  mkdir -p "$work_dir"
  chmod 700 "$work_dir"
  export MARKET_PG_REHEARSAL_SOURCE_BACKUP="$source_backup"
  export MARKET_PG_REHEARSAL_SOURCE_DIR="$(dirname "$source_backup")"
  export MARKET_PG_REHEARSAL_SOURCE_NAME="$(basename "$source_backup")"
  export MARKET_PG_REHEARSAL_REPORT_DIR="$report_dir"
  export MARKET_PG_REHEARSAL_WORK_DIR="$work_dir"
  export MARKET_PG_REHEARSAL_MIGRATION_DATABASE_URL_FILE="$rehearsal_url_file"
  export MARKET_PG_REHEARSAL_RUN_UID="$(id -u)"
  export MARKET_PG_REHEARSAL_RUN_GID="$(id -g)"
}

ensure_market_writers_stopped() {
  running_writers=$(compose ps --status running -q backend review-worker)
  if [ -n "$running_writers" ]; then
    echo "backend or review-worker is still running; stop writers first" >&2
    exit 1
  fi
}

ensure_postgres_cutover_inputs() {
  database_name="${MARKET_POSTGRES_DB:-}"
  if [ -z "$database_name" ]; then
    database_name=$(dotenv_value MARKET_POSTGRES_DB)
  fi
  if [ -z "$database_name" ]; then
    database_name=neko_market
  fi
  if [ "$database_name" != neko_market ]; then
    echo "PostgreSQL cutover database must be neko_market" >&2
    exit 1
  fi

  migration_url_file=$(configured_file_path \
    "${MARKET_PG_MIGRATION_DATABASE_URL_FILE:-}" \
    MARKET_PG_MIGRATION_DATABASE_URL_FILE \
    "$SECRETS_DIR/market_pg_migration_database_url")
  python3 "$ROOT_DIR/scripts/validate_postgresql_target.py" \
    --url-file "$migration_url_file" \
    --expected-host market-db \
    --expected-database neko_market

  source_backup="${MARKET_PG_CUTOVER_SOURCE_BACKUP:-}"
  if [ -z "$source_backup" ]; then
    source_backup=$(dotenv_value MARKET_PG_CUTOVER_SOURCE_BACKUP)
  fi
  if [ -z "$source_backup" ]; then
    echo "MARKET_PG_CUTOVER_SOURCE_BACKUP is required" >&2
    exit 1
  fi
  case "$source_backup" in
    /*) ;;
    *) source_backup="$ROOT_DIR/$source_backup" ;;
  esac
  if [ ! -s "$source_backup" ] || [ ! -s "${source_backup}.sha256" ]; then
    echo "SQLite backup or checksum is missing: $source_backup" >&2
    exit 1
  fi

  report_dir="${MARKET_PG_CUTOVER_REPORT_DIR:-}"
  if [ -z "$report_dir" ]; then
    report_dir=$(dotenv_value MARKET_PG_CUTOVER_REPORT_DIR)
  fi
  if [ -z "$report_dir" ]; then
    report_dir="$ROOT_DIR/migration-reports"
  fi
  case "$report_dir" in
    /*) ;;
    *) report_dir="$ROOT_DIR/$report_dir" ;;
  esac
  mkdir -p "$report_dir"
  work_dir="$report_dir/.work"
  mkdir -p "$work_dir"
  chmod 700 "$work_dir"

  export MARKET_PG_CUTOVER_SOURCE_BACKUP="$source_backup"
  export MARKET_PG_CUTOVER_SOURCE_DIR="$(dirname "$source_backup")"
  export MARKET_PG_CUTOVER_SOURCE_NAME="$(basename "$source_backup")"
  export MARKET_PG_CUTOVER_REPORT_DIR="$report_dir"
  export MARKET_PG_CUTOVER_WORK_DIR="$work_dir"
  export MARKET_PG_CUTOVER_RUN_UID="$(id -u)"
  export MARKET_PG_CUTOVER_RUN_GID="$(id -g)"
}

command="${1:-}"
case "$command" in
  init)
    if [ -f "$ENV_FILE" ]; then
      echo "$ENV_FILE already exists."
    else
      cp "$EXAMPLE_FILE" "$ENV_FILE"
      echo "Created $ENV_FILE. Edit it before running up."
    fi
    ;;
  config)
    ensure_env
    compose config
    ;;
  build)
    ensure_env
    guard_placeholders
    compose build
    ;;
  up)
    ensure_env
    guard_placeholders
    compose up -d --build
    ;;
  down)
    ensure_env
    compose down
    ;;
  logs)
    ensure_env
    compose logs -f
    ;;
  backup)
    ensure_env
    compose run --rm backup
    ;;
  postgres-config)
    ensure_env
    ensure_postgres_secrets
    compose_postgres config
    ;;
  postgres-build)
    ensure_env
    guard_placeholders
    ensure_postgres_secrets
    compose_postgres build
    ;;
  postgres-init)
    ensure_env
    guard_placeholders
    ensure_postgres_secrets
    compose_postgres --profile postgres-init run --rm postgres-bootstrap
    ;;
  postgres-stats)
    ensure_env
    ensure_postgres_secrets
    compose_postgres exec -T market-db sh -eu -c '
      psql --set=ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
        --command "CREATE EXTENSION IF NOT EXISTS pg_stat_statements"
      psql --set=ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
        --pset=pager=off --command "SELECT queryid, calls, round(total_exec_time::numeric, 2) AS total_ms, round(mean_exec_time::numeric, 2) AS mean_ms, rows, left(query, 160) AS query FROM pg_stat_statements WHERE dbid = (SELECT oid FROM pg_database WHERE datname = current_database()) ORDER BY total_exec_time DESC LIMIT 20"
    '
    ;;
  postgres-up)
    ensure_env
    guard_placeholders
    ensure_postgres_secrets
    compose_postgres up -d --build
    ;;
  postgres-down)
    ensure_env
    compose_postgres down
    ;;
  postgres-backup)
    ensure_env
    ensure_postgres_secrets
    compose_postgres --profile postgres-backup run --rm postgres-backup
    ;;
  postgres-rehearse-copy)
    ensure_env
    guard_placeholders
    ensure_postgres_secrets
    ensure_postgres_rehearsal_inputs
    compose_postgres_rehearsal --profile postgres-rehearsal run --rm --build postgres-copy
    ;;
  postgres-rehearsal-down)
    ensure_env
    compose_postgres_rehearsal down
    ;;
  postgres-cutover-copy)
    if [ "${2:-}" != "--confirm-writers-stopped" ]; then
      echo "postgres-cutover-copy requires --confirm-writers-stopped" >&2
      exit 1
    fi
    ensure_env
    guard_placeholders
    ensure_postgres_secrets
    ensure_market_writers_stopped
    ensure_postgres_cutover_inputs
    compose_postgres --profile postgres-cutover run --rm postgres-cutover-copy
    ;;
  *)
    usage
    exit 2
    ;;
esac
