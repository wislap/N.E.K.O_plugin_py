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
  -> isolated host checkout directory
  -> Docker socket -> digest-pinned, network-disabled Ruff container
  -> plugin_review_workers heartbeat (stable REVIEW_WORKER_ID)
```

## First Deploy

1. Create the production environment file:

```bash
cp .env.production.example .env.production
```

2. Edit `.env.production`:

- Set `SECRET_KEY` to a strong random value.
- Set `INITIAL_ADMIN_PASSWORD` before first start.
- Set `MARKET_SITE_ADDRESS` to your domain, for example `market.example.com`.
- Set `FRONTEND_BASE_URL` and `ALLOWED_HOSTS` to the public origin.
- Set `ORY_HYDRA_ADMIN_URL` and `AUTH_DOMAIN_SERVICE_URL` to the Auth
  server-only resource listener, for example `https://auth.example.com:8443`.
- Keep `ORY_HYDRA_PUBLIC_URL` and every `VITE_ORY_*` URL on the public HTTPS
  listener. The browser must never call the restricted resource listener.
- Set `ACCOUNT_SUMMARY_INTERNAL_TOKEN` to Auth's
  `market_account_summary_token`; do not reuse an Auth Domain or authorization
  token.
- Set `MARKET_REVIEW_WORKSPACE_ROOT` to a dedicated absolute host path. Only
  the review worker mounts this path and the Docker socket; Web containers do
  not receive either mount.
- Keep `REVIEW_WORKER_ID` stable across restarts. Assign a unique value to each
  instance before horizontally scaling the worker service.
- Set `REVIEW_AUTO_ENQUEUE_ON_SUBMIT=true` and
  `REVIEW_AUTO_ENQUEUE_ON_REVISION=true` to queue deterministic checks for
  initial submissions and code-bearing revisions. These switches do not
  disable the administrator's manual run/retry action.

Example:

```env
MARKET_SITE_ADDRESS=market.example.com
MARKET_HTTP_PORT=80
MARKET_HTTPS_PORT=443
FRONTEND_BASE_URL=https://market.example.com
ALLOWED_HOSTS=["https://market.example.com"]
DATABASE_URL=sqlite+aiosqlite:////data/plugin_market.db
DEV_AUTO_CREATE_TABLES=false
MARKET_REVIEW_WORKSPACE_ROOT=/srv/neko-plugin-market/review-workspaces
REVIEW_AUTO_ENQUEUE_ON_SUBMIT=true
REVIEW_AUTO_ENQUEUE_ON_REVISION=true
REVIEW_JOB_MAX_ATTEMPTS=3
REVIEW_JOB_RETRY_DELAY_SECONDS=30
REVIEW_KEEP_RUNS_PER_SNAPSHOT=3
REVIEW_JOB_RETENTION_DAYS=30
REVIEW_EVIDENCE_RETENTION_DAYS=90
```

Create the checkout root before starting Compose:

```bash
sudo install -d -m 0700 -o "$(id -un)" -g "$(id -gn)" \
  /srv/neko-plugin-market/review-workspaces
```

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
worker start. The worker shares `market_data`, but it has no published port and
does not run inside the Web process. Docker socket access remains confined to
the worker; each Ruff child container is read-only, network-disabled,
capability-free, and resource-limited.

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

The latest configured number of runs per snapshot, every waived run, and every
run belonging to an approved current snapshot are retained. Active jobs are
never removed. The review worker also removes only its own workspaces and child
containers after they are at least 24 hours old.

Run bounded Docker build-cache collection weekly from the host. It never
removes images, volumes, or containers, keeps at least 4 GB of build cache, and
never runs `docker system prune -a`:

```bash
python3 scripts/prune_market_docker.py
python3 scripts/prune_market_docker.py --apply
```

The first command is a dry run. Install the checked-in user-level systemd unit
to apply both bounded cleanup operations weekly (the unit assumes the release
symlink is `%h/current`):

```bash
install -d -m 0700 ~/.config/systemd/user
install -m 0600 deploy/systemd/neko-market-review-maintenance.* \
  ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now neko-market-review-maintenance.timer
systemctl --user list-timers neko-market-review-maintenance.timer
```

Administrators can view record counts and cleanup eligibility in the review
workspace, but cleanup has no HTTP mutation endpoint. The Docker builder prune
is daemon-global; use a dedicated Market builder if the host later runs other
projects with valuable build caches. Image removal stays an explicit release
operation after rollback tags have been verified.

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
- Treat the review worker as a privileged operational boundary: Docker socket
  access is equivalent to host control. Never add that mount to backend,
  frontend, Caddy, or an untrusted plugin container.
- SQLite is fine for this stage because the operational goal is portability and
  recoverability, not high write concurrency.
- If the service later needs multiple backend replicas or heavier write load,
  switch `DATABASE_URL` to PostgreSQL and add `asyncpg`.
