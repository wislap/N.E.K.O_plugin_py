# Production Deploy

This guide describes the lightweight production shape for the N.E.K.O Plugin
Market. It keeps SQLite as the primary database for portability, but treats it
as production data: persistent volume, online backup, restore drill, and
explicit migrations.

## Topology

```text
Internet
  -> Caddy (:80/:443)
    -> frontend (nginx static dist)
    -> backend (FastAPI /api/* and /health)

backend
  -> /data/plugin_market.db
  -> Alembic migrations
  -> Auth restricted resources (:8443 introspection and authorization)

browser
  -> Auth public OAuth endpoints (:443)

review-worker
  -> /data/plugin_market.db (shared market_data volume)
  -> GitHub Actions API (run metadata + bounded evidence artifact)
  -> plugin_review_workers heartbeat (stable REVIEW_WORKER_ID)
```

The standard plugin workflow is an optional verification enhancement. The
worker polls a bounded number of times for the exact commit; a missing or
disabled workflow, or no run after the polling window, degrades the submission
to visibly unverified manual review. A workflow that actually fails, invalid or
stale evidence, and GitHub access failures remain blocking conditions. The
worker never checks out plugin repositories or executes their code.

## First Deploy

1. Create the production environment file:

```bash
cp .env.production.example .env.production
```

2. Edit `.env.production`:

- Set `SECRET_KEY` to a strong random value.
- Assign production administrator roles in the Auth Domain before first start;
  Market does not bootstrap local administrator credentials.
- Set `MARKET_SITE_ADDRESS` to your domain, for example `market.example.com`.
- Set `FRONTEND_BASE_URL` and `ALLOWED_HOSTS` to the public origin.
- Set `ORY_HYDRA_ADMIN_URL` and `AUTH_DOMAIN_SERVICE_URL` to the Auth
  server-only resource listener, for example `https://auth.example.com:8443`.
- Keep `ORY_HYDRA_PUBLIC_URL` and every `VITE_ORY_*` URL on the public HTTPS
  listener. The browser must never call the restricted resource listener.
- Set `ACCOUNT_SUMMARY_INTERNAL_TOKEN` to Auth's
  `market_account_summary_token`; do not reuse an Auth Domain or authorization
  token.
- Set `GITHUB_TOKEN` to avoid API rate limits and allow reading Actions metadata.
- Keep `REVIEW_WORKER_ID` stable across restarts. Assign a unique value to each
  instance before horizontally scaling the worker service.
- Set `APT_MIRROR` to a trusted Debian mirror root when the production host
  cannot reliably reach `deb.debian.org`; it affects only the review-worker
  image build and may be left empty elsewhere.
- Set `REVIEW_AUTO_ENQUEUE_ON_SUBMIT=true` to queue GitHub Actions verification
  for initial submissions. Code-bearing revisions always queue verification;
  metadata-only revisions reuse evidence for the same immutable commit. The
  administrator can still manually run or retry the current snapshot.

Example:

```env
MARKET_SITE_ADDRESS=market.example.com
MARKET_HTTP_PORT=80
MARKET_HTTPS_PORT=443
FRONTEND_BASE_URL=https://market.example.com
ALLOWED_HOSTS=["https://market.example.com"]
DATABASE_URL=sqlite+aiosqlite:////data/plugin_market.db
DEV_AUTO_CREATE_TABLES=false
GITHUB_TOKEN=github_pat_or_token
REVIEW_AUTO_ENQUEUE_ON_SUBMIT=true
REVIEW_JOB_MAX_ATTEMPTS=10
REVIEW_JOB_RETRY_DELAY_SECONDS=60
REVIEW_WORKFLOW_DISCOVERY_MAX_ATTEMPTS=3
REVIEW_WORKFLOW_DISCOVERY_RETRY_DELAY_SECONDS=20
REVIEW_KEEP_RUNS_PER_SNAPSHOT=3
REVIEW_JOB_RETENTION_DAYS=30
REVIEW_EVIDENCE_RETENTION_DAYS=90
```

### GitHub release read routes

By default, release publication and release-candidate discovery read only from
`GITHUB_API_BASE_URL`. To use additional operator-controlled read proxies, list
them explicitly:

```env
GITHUB_API_BASE_URLS=https://api.github.com,https://github-read.example.com
GITHUB_API_AUTH_BASE_URLS=https://api.github.com
```

`GITHUB_API_AUTH_BASE_URLS` is a trust allowlist, not a routing list. The
backend sends `GITHUB_TOKEN` only to URLs present in both lists. Add a proxy to
the allowlist only when it is controlled by the operator and is intended to
receive that credential. Leaving `GITHUB_API_BASE_URLS` empty preserves the
single official GitHub API route.

Healthy routes are selected round-robin. A request uses at most two distinct
routes within a 15-second total deadline; health probes run once per minute and
return recovered routes to rotation. Route transitions are logged as
`github.route_health_changed`. Concurrency is bounded to 8 requests per backend
process and 4 per route, so multiply those limits by the number of backend
processes when calculating the deployment's maximum in-flight GitHub requests.
These are concurrency limits, not a QPS guarantee.

This router intentionally covers only GitHub Release publication, evidence,
Actions metadata used by that publication, and release-candidate discovery.
Submission preview and the review worker keep their existing bounded clients;
do not assume these settings route every GitHub call in Market.

For a local smoke test without binding privileged ports, keep
`MARKET_SITE_ADDRESS=:80` and override only the host ports:

```env
MARKET_HTTP_PORT=18080
MARKET_HTTPS_PORT=18443
FRONTEND_BASE_URL=http://localhost:18080
ALLOWED_HOSTS=["http://localhost:18080"]
```

3. Build and start:

```bash
scripts/prod_compose.sh up
```

The `migrate` service runs `alembic upgrade head` before the backend and review
worker start. The worker shares `market_data`, has no published port, and does
not run inside the Web process. It does not mount a checkout directory or the
Docker socket and never executes plugin code.

## PostgreSQL 18 deployment mode

PostgreSQL deployment is an explicit Compose override so preparing it cannot
silently change the existing SQLite stack. It uses the pinned
`postgres:18.4-trixie` image, an internal-only network, a versioned PG18 data
directory under `/var/lib/postgresql`, data page checksums, and separate
administrator, migrator, and application roles.

Create the six files documented in `secrets/README.md`, keep the directory at
mode `0700` and each file at mode `0600`, then validate the rendered config:

```bash
chmod 700 secrets
chmod 600 secrets/market_pg_*
scripts/prod_compose.sh postgres-config
```

The application and migration connection URLs are mounted as files rather than
stored in the Compose environment. `market-db` has no published host port.
Alembic uses `market_migrator`; backend and review-worker use the non-DDL
`market_app` role.

Starting the PostgreSQL stack is deliberately separate from migrating SQLite
business data:

```bash
scripts/prod_compose.sh postgres-build
scripts/prod_compose.sh postgres-init
scripts/prod_compose.sh postgres-up
scripts/prod_compose.sh postgres-stats
scripts/prod_compose.sh postgres-backup
```

`postgres-init` is an idempotent first-deployment command for an empty business
database. It runs after Alembic, verifies the configured database name and
migration head, refuses a database containing business rows, and creates only
the five protocol-defined zones. Do not run it as a routine deploy step.

`postgres-stats` idempotently enables `pg_stat_statements` and prints the 20
queries with the highest cumulative execution time. The PostgreSQL container
must be recreated once after adding this configuration because the module is
loaded at server startup. Running the command does not reset collected stats.

Do not run `postgres-up` as a production cutover until the SQLite-to-PostgreSQL
copy tool has completed a rehearsal and final validation. The PostgreSQL backup
job writes a custom-format dump plus SHA-256 file to `market_backups`; copy both
off-host and regularly verify a real `pg_restore` into a disposable PG18
database. From the directory containing a copied pair, first run
`sha256sum -c neko-market-*.dump.sha256`. A Docker volume alone is not a backup.

### SQLite-to-PostgreSQL rehearsal

Rehearse from a verified SQLite backup, never from the live database file. The
wrapper uses the fixed Compose project `neko-market-pg-rehearsal`, its own PG18
volume, the fixed database `neko_market_rehearsal`, and a separate migration URL
secret. Before Compose starts anything, the wrapper rejects a URL whose host is
not the internal service `market-db` or whose database is not exactly
`neko_market_rehearsal`. It does not start backend, worker, frontend or Caddy.

1. Create `secrets/market_pg_rehearsal_migration_database_url` as documented in
   `secrets/README.md`.
2. Point `MARKET_PG_REHEARSAL_SOURCE_BACKUP` at an existing `.db.gz` created by
   `backup_sqlite.py`; its adjacent `.sha256` is mandatory.
3. Run the copy and inspect the machine-readable report:

```bash
scripts/prod_compose.sh postgres-rehearse-copy
jq . migration-reports/sqlite-to-postgresql-rehearsal.json
scripts/prod_compose.sh postgres-rehearsal-down
```

The copy refuses schema drift, an outdated migration head, a checksum mismatch,
or a non-empty target that differs from the source. It takes a stable SQLite
snapshot, copies all currently modeled tables (34 at this revision) in one
PostgreSQL transaction, restores
circular foreign keys, compares
ordered full-row SHA-256 digests, and advances PostgreSQL sequences. A failed
copy leaves no business rows in PostgreSQL. If database commit succeeds but
report publication is interrupted, rerunning the same source performs a full
comparison and safely republishes the report with `claim: reused`; a non-empty
target that differs in any table is rejected. A different rehearsal source
requires explicitly removing only the isolated `neko-market-pg-rehearsal`
project volume; never point that cleanup at the production Compose project.
The uncompressed working copy lives only under the mode-`0700`
`migration-reports/.work` directory and is removed after a normal run; inspect
and clear that isolated directory after a host or container crash.

This is not authorization to cut over. Final cutover still requires a stopped-
writer backup, a second successful report, application smoke tests, and an
explicit rollback decision window.

### SQLite-to-PostgreSQL cutover

After a successful rehearsal, stop the SQLite backend and review worker, create
and copy out one final verified SQLite backup, then point
`MARKET_PG_CUTOVER_SOURCE_BACKUP` at that host-side `.db.gz` file. Do not run
`postgres-init` on this migration path. Copy into the production database with:

```bash
scripts/prod_compose.sh postgres-cutover-copy --confirm-writers-stopped
jq . migration-reports/sqlite-to-postgresql-cutover.json
scripts/prod_compose.sh postgres-up
scripts/prod_compose.sh postgres-backup
```

The wrapper refuses to run while the Compose backend or review worker is still
running, and accepts only the internal `market-db/neko_market` target. Keep the
stopped SQLite volume and its final off-host backup until PostgreSQL has been
observed and restored successfully.

## Upgrade that removes retired schema

Revision `20260805_0001` removes two objects that have no remaining runtime
owner: `ai_sandbox_logs` and `users.is_admin`. The Auth Domain is the only
administrator authority; the legacy Market column must not be used to recover
or grant permissions.

Before deploying this revision, inspect the retired log table and take a
verified online backup:

```bash
docker compose --env-file .env.production -f docker-compose.prod.yml run --rm --no-deps \
  backend python -c \
  'import sqlite3; c=sqlite3.connect("file:/data/plugin_market.db?mode=ro", uri=True); print(c.execute("select count(*), min(created_at), max(created_at) from ai_sandbox_logs").fetchone())'
scripts/prod_compose.sh backup
```

If the count is non-zero and the historical audit records are still required,
copy the verified backup outside the Docker host before continuing. The
migration removes the rows with the retired table. A downgrade recreates the
old schema only; it cannot reconstruct those rows. After deployment, CI and
release checks must report `No new upgrade operations detected` from
`alembic check`.

## Review maintenance

Review history cleanup is deliberately separate from request handling. Preview
the exact number of terminal jobs and unprotected evidence runs first, then
apply it during a quiet maintenance window:

```bash
docker compose --env-file .env.production -f docker-compose.prod.yml run --rm \
  backend python scripts/cleanup_review_history.py
docker compose --env-file .env.production -f docker-compose.prod.yml run --rm \
  backend python scripts/cleanup_review_history.py --apply
```

The latest configured number of runs per snapshot, every waived historical run,
and every run belonging to an approved current snapshot are retained. Active
jobs are never removed. Administrators can view record counts and cleanup
eligibility in the review workspace; cleanup has no HTTP mutation endpoint.

## Backup

Run an online SQLite backup without stopping the backend:

```bash
scripts/prod_compose.sh backup
```

The backup is written to the `market_backups` volume as:

```text
plugin_market-YYYYMMDD-HHMMSS.db.gz
plugin_market-YYYYMMDD-HHMMSS.db.gz.sha256
```

To copy backups out of Docker:

```bash
docker run --rm \
  -v neko_plugin_py_market_backups:/backups:ro \
  -v "$PWD/backups:/out" \
  alpine sh -c 'cp -a /backups/. /out/'
```

Adjust the volume name if your Compose project name differs.

## Pre-launch database rotation

When all existing Market content is pre-launch test data, rotate to a new
database file instead of deleting the relational graph table by table. Auth
accounts and roles remain in the separate Auth Domain; users recreate their
Market projection on their next login.

1. Freeze all public traffic and stop both database writers:

```bash
docker compose --env-file .env.production -f docker-compose.prod.yml \
  stop caddy backend review-worker
```

2. Create a verified final backup of the old database and copy the `.db.gz`
   and `.sha256` files off-host. Keep `/data/plugin_market.db` untouched.

3. Change only `DATABASE_URL` to a new, explicit path, for example:

```env
DATABASE_URL=sqlite+aiosqlite:////data/plugin_market-production-202608.db
```

4. Migrate and initialize the new database. The reference-data command is
   idempotent: it requires explicit and different new/archived paths, refuses a
   non-empty or outdated target, checks SQLite integrity and foreign keys,
   inserts the five protocol-defined zones, preserves operator edits for
   existing slugs, and fails on ambiguous name conflicts. Categories remain an
   explicit business decision and are not created by this command.

```bash
docker compose --env-file .env.production -f docker-compose.prod.yml run --rm \
  migrate
docker compose --env-file .env.production -f docker-compose.prod.yml run --rm \
  backend python scripts/bootstrap_reference_data.py \
    --expected-database /data/plugin_market-production-202608.db \
    --archived-database /data/plugin_market.db
```

5. While Caddy remains stopped, verify the Alembic head, `integrity_check`,
   `foreign_key_check`, empty business tables, five zones and zero categories.
   Start `backend`, `review-worker` and the already healthy frontend, verify the
   backend `/ready` endpoint from inside the Compose network, and only then
   start Caddy:

```bash
docker compose --env-file .env.production -f docker-compose.prod.yml \
  up -d backend review-worker frontend
docker compose --env-file .env.production -f docker-compose.prod.yml exec -T \
  backend python -c \
  'import urllib.request; print(urllib.request.urlopen("http://127.0.0.1:8000/ready").read().decode())'
docker compose --env-file .env.production -f docker-compose.prod.yml up -d caddy
curl -fsS https://market.example.com/health
curl -fsS https://market.example.com/api/v1/zones
curl -fsS https://market.example.com/api/v1/plugins
```

Complete an authenticated login, draft, submission and review smoke test after
the public read-only checks pass.

Rollback is a configuration switch, not a restore: stop `backend` and
`review-worker`, restore the old `DATABASE_URL`, and run Compose again. Retain
the old database file read-only for the agreed archival period.

## Restore

Restore requires stopping the backend so no process writes the database while it
is replaced:

```bash
docker compose --env-file .env.production -f docker-compose.prod.yml stop backend
docker compose --env-file .env.production -f docker-compose.prod.yml run --rm \
  -v "$PWD/backups:/restore:ro" \
  backend python scripts/restore_sqlite.py \
    /restore/plugin_market-YYYYMMDD-HHMMSS.db.gz --force
docker compose --env-file .env.production -f docker-compose.prod.yml up -d
```

After restore, verify:

```bash
curl -fsS https://market.example.com/health
```

## Moving Servers

Bring these items to the new server:

- `.env.production`
- `docker-compose.prod.yml`
- the current backup file from `market_backups`
- optional Caddy data if you want to preserve existing certificates

On the new server:

```bash
docker compose --env-file .env.production -f docker-compose.prod.yml build
docker compose --env-file .env.production -f docker-compose.prod.yml run --rm \
  -v "$PWD/backups:/restore:ro" \
  backend python scripts/restore_sqlite.py \
    /restore/plugin_market-YYYYMMDD-HHMMSS.db.gz --force
docker compose --env-file .env.production -f docker-compose.prod.yml up -d
```

## Notes

- Keep `ENVIRONMENT=production`; development auto-create is intentionally off.
- Do not use `docker-compose.yml` for production. It runs dev servers and mounts
  source code into containers.
- Keep the review worker token scoped to the GitHub metadata it needs. Do not
  add repository checkout or Docker-socket mounts to Market services.
- SQLite is fine for this stage because the operational goal is portability and
  recoverability, not high write concurrency.
- If the service later needs multiple backend replicas or heavier write load,
  switch `DATABASE_URL` to PostgreSQL and add `asyncpg`.
