#!/bin/sh
set -eu

: "${POSTGRES_USER:?POSTGRES_USER is required}"
: "${POSTGRES_DB:?POSTGRES_DB is required}"
: "${MARKET_DB_APP_USER:?MARKET_DB_APP_USER is required}"
: "${MARKET_DB_MIGRATOR_USER:?MARKET_DB_MIGRATOR_USER is required}"
: "${MARKET_DB_APP_PASSWORD_FILE:?MARKET_DB_APP_PASSWORD_FILE is required}"
: "${MARKET_DB_MIGRATOR_PASSWORD_FILE:?MARKET_DB_MIGRATOR_PASSWORD_FILE is required}"

case "$MARKET_DB_APP_USER:$MARKET_DB_MIGRATOR_USER:$POSTGRES_DB" in
  *[!a-z0-9_:]*)
    echo "database and role names must contain only lowercase letters, digits, and underscores" >&2
    exit 1
    ;;
esac

app_password=$(tr -d '\r\n' < "$MARKET_DB_APP_PASSWORD_FILE")
migrator_password=$(tr -d '\r\n' < "$MARKET_DB_MIGRATOR_PASSWORD_FILE")
if [ -z "$app_password" ] || [ -z "$migrator_password" ]; then
  echo "PostgreSQL role password files must not be empty" >&2
  exit 1
fi

psql \
  --set=ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" \
  --dbname "$POSTGRES_DB" \
  --set=database_name="$POSTGRES_DB" \
  --set=app_user="$MARKET_DB_APP_USER" \
  --set=app_password="$app_password" \
  --set=migrator_user="$MARKET_DB_MIGRATOR_USER" \
  --set=migrator_password="$migrator_password" <<'SQL'
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;

CREATE ROLE :"migrator_user"
  LOGIN PASSWORD :'migrator_password'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
CREATE ROLE :"app_user"
  LOGIN PASSWORD :'app_password'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;

GRANT CONNECT, TEMPORARY ON DATABASE :"database_name" TO :"migrator_user";
GRANT CONNECT ON DATABASE :"database_name" TO :"app_user";
GRANT USAGE, CREATE ON SCHEMA public TO :"migrator_user";
GRANT USAGE ON SCHEMA public TO :"app_user";

ALTER DEFAULT PRIVILEGES FOR ROLE :"migrator_user" IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO :"app_user";
ALTER DEFAULT PRIVILEGES FOR ROLE :"migrator_user" IN SCHEMA public
  GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO :"app_user";
SQL
