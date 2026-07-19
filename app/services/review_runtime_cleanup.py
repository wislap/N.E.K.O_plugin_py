from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Callable


@dataclass(frozen=True)
class RuntimeCleanupResult:
    removed_workspace_count: int
    removed_container_count: int


class ReviewRuntimeCleaner:
    def __init__(
        self,
        *,
        orphan_after: timedelta = timedelta(hours=24),
        run_command: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    ) -> None:
        self.orphan_after = orphan_after
        self.run_command = run_command

    def cleanup(
        self,
        workspace_root: Path,
        *,
        docker_workspace_root: Path | None = None,
        now: datetime | None = None,
    ) -> RuntimeCleanupResult:
        if not workspace_root.is_absolute() or workspace_root.is_symlink():
            raise ValueError("review workspace root must be a real absolute directory")
        if not workspace_root.is_dir():
            raise ValueError("review workspace root does not exist")
        current = now or datetime.now(UTC)
        cutoff = current.timestamp() - self.orphan_after.total_seconds()
        result = self.run_command(
            [
                "docker", "container", "ls", "--all",
                "--format", "{{json .}}",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        removed_containers = 0
        mounted_sources: set[Path] = set()
        mount_inventory_complete = True
        for line in result.stdout.splitlines():
            if not line.strip():
                continue
            container = json.loads(line)
            container_name = container["Names"]
            state = container.get("State", "").lower()
            created_text = container["CreatedAt"].rsplit(" ", 1)[0]
            created = datetime.fromisoformat(created_text)
            if state not in {"created", "exited", "dead"}:
                try:
                    inspect = self.run_command(
                        [
                            "docker", "inspect", container_name,
                            "--format", "{{json .Mounts}}",
                        ],
                        check=True,
                        capture_output=True,
                        text=True,
                    )
                except subprocess.CalledProcessError:
                    mount_inventory_complete = False
                    continue
                for mount in json.loads(inspect.stdout or "[]"):
                    if mount.get("Type") == "bind" and mount.get("Source"):
                        mounted_sources.add(Path(mount["Source"]))
                continue
            if (
                not container_name.startswith("neko-plugin-review-")
                or created.timestamp() >= cutoff
            ):
                continue
            self.run_command(
                ["docker", "container", "rm", "--force", container_name],
                check=True,
                capture_output=True,
                text=True,
            )
            removed_containers += 1
        docker_root = docker_workspace_root or workspace_root
        removed_workspaces = 0
        if not mount_inventory_complete:
            return RuntimeCleanupResult(removed_workspaces, removed_containers)
        for candidate in workspace_root.glob("neko-plugin-review-*"):
            if candidate.is_symlink() or not candidate.is_dir():
                continue
            if candidate.stat().st_mtime >= cutoff:
                continue
            daemon_candidate = docker_root / candidate.relative_to(workspace_root)
            if any(
                source == daemon_candidate
                or daemon_candidate in source.parents
                or source in daemon_candidate.parents
                for source in mounted_sources
            ):
                continue
            shutil.rmtree(candidate)
            removed_workspaces += 1
        return RuntimeCleanupResult(removed_workspaces, removed_containers)
