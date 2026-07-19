from __future__ import annotations

import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.services.review_runtime_cleanup import ReviewRuntimeCleaner
from scripts.prune_market_docker import commands


NOW = datetime(2026, 7, 19, 12, tzinfo=UTC)


def test_runtime_cleanup_only_removes_old_review_owned_resources(tmp_path: Path):
    old = tmp_path / "neko-plugin-review-old"
    recent = tmp_path / "neko-plugin-review-recent"
    unrelated = tmp_path / "user-content"
    for directory in (old, recent, unrelated):
        directory.mkdir()
    old_timestamp = (NOW - timedelta(days=2)).timestamp()
    os.utime(old, (old_timestamp, old_timestamp))
    calls: list[list[str]] = []

    def fake_run(args, **_kwargs):
        calls.append(args)
        if args[:3] == ["docker", "container", "ls"]:
            stdout = "\n".join(
                [
                    json.dumps({
                        "Names": "neko-plugin-review-old-container",
                        "CreatedAt": "2026-07-17 10:00:00 +0000 UTC",
                        "State": "exited",
                    }),
                    json.dumps({
                        "Names": "neko-plugin-review-current-container",
                        "CreatedAt": "2026-07-19 11:00:00 +0000 UTC",
                        "State": "running",
                    }),
                ]
            )
            return subprocess.CompletedProcess(args, 0, stdout, "")
        if args[:2] == ["docker", "inspect"]:
            return subprocess.CompletedProcess(args, 0, "[]", "")
        return subprocess.CompletedProcess(args, 0, "", "")

    result = ReviewRuntimeCleaner(run_command=fake_run).cleanup(tmp_path, now=NOW)

    assert result.removed_workspace_count == 1
    assert result.removed_container_count == 1
    assert not old.exists()
    assert recent.exists()
    assert unrelated.exists()
    assert ["docker", "container", "rm", "--force", "neko-plugin-review-old-container"] in calls


@pytest.mark.parametrize("container_state", ["running", "paused", "restarting"])
@pytest.mark.parametrize("mount_relation", ["child", "parent"])
def test_runtime_cleanup_keeps_old_workspace_mounted_by_an_active_container(
    tmp_path: Path,
    container_state: str,
    mount_relation: str,
):
    workspace = tmp_path / "neko-plugin-review-active"
    workspace.mkdir()
    old_timestamp = (NOW - timedelta(days=2)).timestamp()
    os.utime(workspace, (old_timestamp, old_timestamp))

    def fake_run(args, **_kwargs):
        if args[:3] == ["docker", "container", "ls"]:
            return subprocess.CompletedProcess(
                args,
                0,
                json.dumps({
                    "Names": "unrelated-active-tool",
                    "CreatedAt": "2026-07-17 10:00:00 +0000 UTC",
                    "State": container_state,
                }),
                "",
            )
        mount_source = workspace / "workspace" if mount_relation == "child" else tmp_path
        return subprocess.CompletedProcess(
            args,
            0,
            json.dumps([{"Type": "bind", "Source": str(mount_source)}]),
            "",
        )

    result = ReviewRuntimeCleaner(run_command=fake_run).cleanup(tmp_path, now=NOW)
    assert result.removed_workspace_count == 0
    assert result.removed_container_count == 0
    assert workspace.exists()


def test_bounded_docker_gc_never_uses_system_prune_or_all_images():
    planned = commands(retention_hours=168, keep_storage="4GB")
    flattened = [item for command in planned for item in command]
    assert planned[0][:3] == ["docker", "builder", "prune"]
    assert len(planned) == 1
    assert "system" not in flattened
    assert "--all" not in flattened
    assert "--keep-storage" in flattened


def test_runtime_cleanup_accepts_fractional_docker_timestamps(tmp_path: Path):
    def fake_run(args, **_kwargs):
        if args[:3] == ["docker", "container", "ls"]:
            return subprocess.CompletedProcess(
                args,
                0,
                json.dumps({
                    "Names": "neko-plugin-review-old-container",
                    "CreatedAt": "2026-07-17 10:00:00.63238018 +0000 UTC",
                    "State": "exited",
                }),
                "",
            )
        return subprocess.CompletedProcess(args, 0, "", "")

    result = ReviewRuntimeCleaner(run_command=fake_run).cleanup(tmp_path, now=NOW)
    assert result.removed_container_count == 1


def test_inspect_race_skips_workspace_deletion_without_crashing(tmp_path: Path):
    workspace = tmp_path / "neko-plugin-review-old"
    workspace.mkdir()
    old_timestamp = (NOW - timedelta(days=2)).timestamp()
    os.utime(workspace, (old_timestamp, old_timestamp))

    def fake_run(args, **_kwargs):
        if args[:3] == ["docker", "container", "ls"]:
            return subprocess.CompletedProcess(
                args,
                0,
                json.dumps({
                    "Names": "container-that-just-exited",
                    "CreatedAt": "2026-07-19 11:00:00 +0000 UTC",
                    "State": "running",
                }),
                "",
            )
        raise subprocess.CalledProcessError(1, args)

    result = ReviewRuntimeCleaner(run_command=fake_run).cleanup(tmp_path, now=NOW)
    assert result.removed_workspace_count == 0
    assert workspace.exists()
