# PostgreSQL production secrets

Create this directory on the production host with mode `0700`. Keep every file
below at mode `0600`; all files except this README are ignored by Git.

Required by `docker-compose.postgres.yml`:

- `market_pg_admin_password`: raw password used only by the PostgreSQL image.
- `market_pg_app_password`: raw password for the `market_app` role.
- `market_pg_migrator_password`: raw password for the `market_migrator` role.
- `market_pg_app_database_url`: complete URL for backend and review worker,
  using `postgresql+asyncpg://market_app:...@market-db:5432/neko_market`.
- `market_pg_migration_database_url`: complete URL for Alembic, using
  `postgresql+asyncpg://market_migrator:...@market-db:5432/neko_market`.
- `market_pg_backup_pgpass`: one libpq password line:
  `market-db:5432:neko_market:market_migrator:<password>`.
- `market_pg_rehearsal_migration_database_url`: Alembic/data-copy URL for the
  isolated rehearsal project, using
  `postgresql+asyncpg://market_migrator:...@market-db:5432/neko_market_rehearsal`.

Generate independent passwords. Percent-encode reserved URL characters in the
SQLAlchemy URLs; the raw password and `.pgpass` files keep the original
password unchanged.

Each path can be overridden for external secret storage with the matching
`MARKET_PG_*_FILE` variable shown in `docker-compose.postgres.yml`; the
production wrapper validates the resolved path.
