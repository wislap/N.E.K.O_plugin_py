from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import gzip
import hashlib
import os
from pathlib import Path
import shutil
import sqlite3
import sys

import pytest
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.core.database import get_db
from app.main import app
from tests.test_real_sqlite_end_to_end import (
    DESKTOP_TOKEN,
    RealSqliteMarket,
    assert_real_sqlite_is_healthy,
    authorization,
    create_draft,
    real_sqlite_market,
    seed_approved_plugin,
)
from tests.sqlite_process_helpers import REPOSITORY, migrate_to_head


pytestmark = pytest.mark.asyncio


async def run_script(*arguments: str) -> tuple[int, str, str]:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        *arguments,
        cwd=REPOSITORY,
        env={**os.environ, "ENVIRONMENT": "development"},
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=30)
    except TimeoutError:
        process.kill()
        await process.communicate()
        raise AssertionError(f"script did not finish within 30 seconds: {arguments}")
    return process.returncode, stdout.decode(), stderr.decode()


async def wait_until_backup_copy_starts(
    process: asyncio.subprocess.Process,
    completion: asyncio.Task[tuple[bytes, bytes]],
    backup_directory: Path,
) -> None:
    deadline = asyncio.get_running_loop().time() + 10
    while asyncio.get_running_loop().time() < deadline:
        if list(backup_directory.glob("*.db.tmp")):
            return
        if process.returncode is not None:
            stdout, stderr = await completion
            raise AssertionError(
                "backup exited before its online copy became observable: "
                f"exit={process.returncode}, stdout={stdout.decode()!r}, "
                f"stderr={stderr.decode()!r}"
            )
        await asyncio.sleep(0.01)
    raise AssertionError("backup copy did not start within 10 seconds")


def add_backup_fixture_payload(database: Path) -> None:
    """Make the online copy long enough to overlap bounded API write traffic.

    This test-only table is fixture construction, not an observation channel.
    The restored Market state is asserted exclusively through HTTP APIs.
    """
    with sqlite3.connect(database) as connection:
        connection.execute(
            "CREATE TABLE backup_live_fixture_payload (payload BLOB NOT NULL)"
        )
        connection.execute(
            "INSERT INTO backup_live_fixture_payload(payload) VALUES (zeroblob(?))",
            (256 * 1024 * 1024,),
        )
        connection.commit()
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def configure_sqlite_connection(dbapi_connection, _connection_record) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
    finally:
        cursor.close()


async def test_online_backup_restores_a_consistent_and_writable_market_snapshot(
    real_sqlite_market: RealSqliteMarket,
    tmp_path: Path,
):
    source = real_sqlite_market
    source_database = Path(str(source.engine.url.database))
    backup_directory = tmp_path / "backups"
    restored_database = tmp_path / "restored-market.sqlite3"

    baseline_submission = await create_draft(source, "backup_baseline_submission")
    baseline_submit = await source.client.post(
        f"/api/v1/review/submissions/{baseline_submission['id']}/submit",
        headers=authorization(),
        json={"note": "Committed before the online backup starts."},
    )
    assert baseline_submit.status_code == 200, baseline_submit.text

    racing_submission = await create_draft(source, "backup_racing_submission")
    plugin_id = await seed_approved_plugin(source, slug="backup_live_plugin")
    baseline_download = await source.client.post(f"/api/v1/plugins/{plugin_id}/download")
    baseline_install = await source.client.post(
        "/api/v1/me/installs",
        headers=authorization(DESKTOP_TOKEN),
        json={
            "plugin_id": plugin_id,
            "version": "1.0.0",
            "channel": "stable",
            "package_sha256": "1" * 64,
        },
    )
    assert baseline_download.status_code == 200
    assert baseline_install.status_code == 201, baseline_install.text

    # The payload only stretches the real sqlite3 backup operation. It is
    # checkpointed before the race so every API write below goes through the
    # production WAL path while the production backup CLI is running.
    add_backup_fixture_payload(source_database)

    stop_downloads = asyncio.Event()
    download_results: list[tuple[Response, bool]] = []

    async def pump_downloads() -> None:
        for _ in range(200):
            if stop_downloads.is_set():
                return
            response = await source.client.post(
                f"/api/v1/plugins/{plugin_id}/download"
            )
            download_results.append(
                (response, bool(list(backup_directory.glob("*.db.tmp"))))
            )

    download_tasks = [asyncio.create_task(pump_downloads()) for _ in range(4)]
    backup_process: asyncio.subprocess.Process | None = None
    backup_task: asyncio.Task[tuple[bytes, bytes]] | None = None
    state_tasks: list[asyncio.Task[Response]] = []
    try:
        prewarm_deadline = asyncio.get_running_loop().time() + 5
        while len(download_results) < 4:
            assert asyncio.get_running_loop().time() < prewarm_deadline, (
                "continuous Market writers did not start within 5 seconds"
            )
            await asyncio.sleep(0.01)
        downloads_committed_before_backup = len(download_results)

        backup_process = await asyncio.create_subprocess_exec(
            sys.executable,
            "scripts/backup_sqlite.py",
            "--database",
            str(source_database),
            "--output-dir",
            str(backup_directory),
            cwd=REPOSITORY,
            env={**os.environ, "ENVIRONMENT": "development"},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        assert backup_process.returncode is None
        backup_task = asyncio.create_task(backup_process.communicate())
        await wait_until_backup_copy_starts(
            backup_process,
            backup_task,
            backup_directory,
        )

        state_tasks = [
            asyncio.create_task(
                source.client.post(
                    f"/api/v1/review/submissions/{racing_submission['id']}/submit",
                    headers=authorization(),
                    json={"note": "Committed while the online backup is running."},
                )
            ),
            asyncio.create_task(
                source.client.post(
                    "/api/v1/me/installs",
                    headers=authorization(DESKTOP_TOKEN),
                    json={
                        "plugin_id": plugin_id,
                        "version": "2.0.0",
                        "channel": "stable",
                        "package_sha256": "2" * 64,
                    },
                )
            ),
        ]
        copy_deadline = asyncio.get_running_loop().time() + 30
        while list(backup_directory.glob("*.db.tmp")):
            assert asyncio.get_running_loop().time() < copy_deadline, (
                "SQLite online-copy phase did not finish within 30 seconds"
            )
            await asyncio.sleep(0.005)
        stop_downloads.set()
        state_responses = await asyncio.gather(*state_tasks)
        await asyncio.gather(*download_tasks)
        backup_output = await asyncio.wait_for(backup_task, timeout=30)
    except BaseException:
        stop_downloads.set()
        for task in [*download_tasks, *state_tasks]:
            task.cancel()
        if backup_process is not None and backup_process.returncode is None:
            backup_process.kill()
        cleanup_tasks: list[asyncio.Future[object]] = [
            *download_tasks,
            *state_tasks,
        ]
        if backup_task is not None:
            cleanup_tasks.append(backup_task)
        await asyncio.gather(
            *cleanup_tasks,
            return_exceptions=True,
        )
        raise
    assert backup_process is not None
    backup_stdout, backup_stderr = backup_output
    assert backup_process.returncode == 0, backup_stderr.decode()
    assert any(during_copy for _, during_copy in download_results), (
        "no successful Market write completed during the SQLite online-copy phase"
    )
    assert all(response.status_code == 200 for response, _ in download_results), [
        (response.status_code, response.text) for response, _ in download_results
    ]
    assert [response.status_code for response in state_responses] == [200, 201], [
        (response.status_code, response.text) for response in state_responses
    ]

    backups = list(backup_directory.glob("*.db.gz"))
    assert len(backups) == 1, backup_stdout.decode()
    backup = backups[0]
    checksum_file = backup.with_suffix(backup.suffix + ".sha256")
    expected_checksum = checksum_file.read_text(encoding="utf-8").split()[0]
    assert hashlib.sha256(backup.read_bytes()).hexdigest() == expected_checksum

    restore_code, restore_stdout, restore_stderr = await run_script(
        "scripts/restore_sqlite.py",
        str(backup),
        "--database",
        str(restored_database),
    )
    assert restore_code == 0, restore_stderr
    assert "restored" in restore_stdout

    restored_engine = create_async_engine(
        f"sqlite+aiosqlite:///{restored_database}",
        poolclass=NullPool,
    )
    event.listen(restored_engine.sync_engine, "connect", configure_sqlite_connection)
    restored_sessions = async_sessionmaker(
        restored_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autocommit=False,
        autoflush=False,
    )

    async def restored_get_db() -> AsyncIterator[AsyncSession]:
        async with restored_sessions() as database_session:
            yield database_session

    previous_get_db_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = restored_get_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://restored-market.test",
        ) as restored_client:
            restored = RealSqliteMarket(
                client=restored_client,
                engine=restored_engine,
                sessions=restored_sessions,
            )

            plugin = await restored_client.get(f"/api/v1/plugins/{plugin_id}")
            assert plugin.status_code == 200, plugin.text
            snapshot_downloads = plugin.json()["download_count"]
            assert (
                1 + downloads_committed_before_backup
                <= snapshot_downloads
                <= 1 + len(download_results)
            )

            committed_before_backup = await restored_client.get(
                f"/api/v1/review/submissions/{baseline_submission['id']}",
                headers=authorization(),
            )
            assert committed_before_backup.status_code == 200
            assert committed_before_backup.json()["status"] == "submitted"
            assert [
                item["event_type"]
                for item in committed_before_backup.json()["events"]
            ] == ["draft_created", "submitted"]

            raced_submission = await restored_client.get(
                f"/api/v1/review/submissions/{racing_submission['id']}",
                headers=authorization(),
            )
            assert raced_submission.status_code == 200
            raced_status = raced_submission.json()["status"]
            assert raced_status in {"draft", "submitted"}
            expected_events = (
                ["draft_created", "submitted"]
                if raced_status == "submitted"
                else ["draft_created"]
            )
            assert [
                item["event_type"] for item in raced_submission.json()["events"]
            ] == expected_events

            installs = await restored_client.get(
                "/api/v1/me/installs",
                headers=authorization(),
            )
            assert installs.status_code == 200
            assert len(installs.json()) == 1
            assert installs.json()[0]["version"] in {"1.0.0", "2.0.0"}

            # The restored snapshot is not merely readable: normal Market
            # writes continue and are immediately observable through HTTP.
            post_restore_download = await restored_client.post(
                f"/api/v1/plugins/{plugin_id}/download"
            )
            after_write = await restored_client.get(f"/api/v1/plugins/{plugin_id}")
            assert post_restore_download.status_code == 200
            assert after_write.json()["download_count"] == snapshot_downloads + 1

            post_restore_install = await restored_client.post(
                "/api/v1/me/installs",
                headers=authorization(DESKTOP_TOKEN),
                json={
                    "plugin_id": plugin_id,
                    "version": "3.0.0",
                    "channel": "stable",
                    "package_sha256": "3" * 64,
                },
            )
            current_installs = await restored_client.get(
                "/api/v1/me/installs",
                headers=authorization(),
            )
            assert post_restore_install.status_code == 201
            assert current_installs.json()[0]["version"] == "3.0.0"
            await assert_real_sqlite_is_healthy(restored)
    finally:
        if previous_get_db_override is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous_get_db_override
        await restored_engine.dispose()


@pytest.mark.xfail(
    strict=True,
    reason=(
        "Project-N-E-K-O/N.E.K.O-PluginMarket#44: restore_sqlite.py does not "
        "verify the checksum emitted by backup_sqlite.py"
    ),
)
async def test_restore_rejects_valid_sqlite_gzip_when_sha256_does_not_match(
    tmp_path: Path,
):
    source_database = tmp_path / "checksum-source.sqlite3"
    backup_directory = tmp_path / "checksum-backups"
    restored_database = tmp_path / "checksum-restored.sqlite3"
    tampered_plain = tmp_path / "tampered-valid.sqlite3"
    migrate_to_head(source_database)

    backup_code, _, backup_stderr = await run_script(
        "scripts/backup_sqlite.py",
        "--database",
        str(source_database),
        "--output-dir",
        str(backup_directory),
    )
    assert backup_code == 0, backup_stderr
    backup = next(backup_directory.glob("*.db.gz"))
    checksum_file = backup.with_suffix(backup.suffix + ".sha256")
    expected_checksum = checksum_file.read_text(encoding="utf-8").split()[0]

    with gzip.open(backup, "rb") as compressed, tampered_plain.open("wb") as plain:
        shutil.copyfileobj(compressed, plain)
    with sqlite3.connect(tampered_plain) as connection:
        connection.execute("PRAGMA user_version=947")
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    with tampered_plain.open("rb") as plain, gzip.open(backup, "wb") as compressed:
        shutil.copyfileobj(plain, compressed)

    actual_checksum = hashlib.sha256(backup.read_bytes()).hexdigest()
    assert actual_checksum != expected_checksum

    restore_code, _, restore_stderr = await run_script(
        "scripts/restore_sqlite.py",
        str(backup),
        "--database",
        str(restored_database),
    )
    assert restore_code != 0, (
        "restore accepted a valid SQLite gzip whose SHA-256 disagrees with "
        f"{checksum_file.name}; stderr={restore_stderr!r}"
    )
    assert not restored_database.exists()
