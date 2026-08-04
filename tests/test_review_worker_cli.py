from __future__ import annotations

import argparse
import asyncio
from types import SimpleNamespace

import pytest

from scripts.run_review_worker import run


pytestmark = pytest.mark.asyncio


class FakeSessionContext:
    async def __aenter__(self) -> object:
        return object()

    async def __aexit__(self, *_args: object) -> None:
        return None


class BlockingWorker:
    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.calls = 0
        self.current_job_id: int | None = None

    async def run_once(self, _database: object, *, worker_id: str) -> None:
        assert worker_id == "worker-under-test"
        self.calls += 1
        self.current_job_id = 42
        self.started.set()
        await self.release.wait()
        self.current_job_id = None


class FakePresenceService:
    def __init__(self) -> None:
        self.registered: list[str] = []
        self.heartbeats: list[tuple[str, int | None]] = []
        self.offline: list[str] = []

    async def register(
        self,
        _database: object,
        *,
        worker_id: str,
        now: object,
    ) -> SimpleNamespace:
        assert now is not None
        self.registered.append(worker_id)
        return SimpleNamespace(incarnation_id="incarnation-under-test")

    async def heartbeat(
        self,
        _database: object,
        *,
        worker_id: str,
        incarnation_id: str,
        current_job_id: int | None,
        now: object,
    ) -> None:
        assert now is not None
        assert incarnation_id == "incarnation-under-test"
        self.heartbeats.append((worker_id, current_job_id))

    async def mark_offline(
        self,
        _database: object,
        *,
        worker_id: str,
        incarnation_id: str,
        now: object,
    ) -> None:
        assert now is not None
        assert incarnation_id == "incarnation-under-test"
        self.offline.append(worker_id)


def worker_args() -> argparse.Namespace:
    return argparse.Namespace(
        worker_id="worker-under-test",
        poll_seconds=60.0,
        lease_seconds=900,
        heartbeat_seconds=0.01,
        workspace_root=None,
        docker_workspace_root=None,
        once=False,
    )


async def test_shutdown_waits_for_the_in_flight_job_and_claims_no_new_work():
    worker = BlockingWorker()
    presence = FakePresenceService()
    stop_event = asyncio.Event()
    task = asyncio.create_task(
        run(
            worker_args(),
            worker=worker,  # type: ignore[arg-type]
            session_factory=FakeSessionContext,
            stop_event=stop_event,
            presence_service=presence,  # type: ignore[arg-type]
        )
    )

    await worker.started.wait()
    while ("worker-under-test", 42) not in presence.heartbeats:
        await asyncio.sleep(0)
    stop_event.set()
    await asyncio.sleep(0)
    assert not task.done()

    worker.release.set()
    assert await task == 0
    assert worker.calls == 1
    assert presence.registered == ["worker-under-test"]
    assert ("worker-under-test", 42) in presence.heartbeats
    assert presence.offline == ["worker-under-test"]


async def test_shutdown_interrupts_an_idle_poll_without_claiming_work_again():
    class IdleWorker:
        def __init__(self) -> None:
            self.calls = 0

        async def run_once(self, _database: object, *, worker_id: str) -> None:
            assert worker_id == "worker-under-test"
            self.calls += 1

    worker = IdleWorker()
    worker.current_job_id = None  # type: ignore[attr-defined]
    presence = FakePresenceService()
    stop_event = asyncio.Event()
    task = asyncio.create_task(
        run(
            worker_args(),
            worker=worker,  # type: ignore[arg-type]
            session_factory=FakeSessionContext,
            stop_event=stop_event,
            presence_service=presence,  # type: ignore[arg-type]
        )
    )
    while worker.calls == 0:
        await asyncio.sleep(0)

    stop_event.set()
    assert await asyncio.wait_for(task, timeout=1) == 0
    assert worker.calls == 1
    assert presence.offline == ["worker-under-test"]


async def test_daemon_continues_after_one_unexpected_job_error():
    stop_event = asyncio.Event()

    class FailingOnceWorker:
        def __init__(self) -> None:
            self.calls = 0
            self.current_job_id: int | None = None

        async def run_once(self, _database: object, *, worker_id: str) -> None:
            assert worker_id == "worker-under-test"
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("unexpected completion failure")
            stop_event.set()

    args = worker_args()
    args.poll_seconds = 0.01
    worker = FailingOnceWorker()
    presence = FakePresenceService()

    result = await asyncio.wait_for(
        run(
            args,
            worker=worker,  # type: ignore[arg-type]
            session_factory=FakeSessionContext,
            stop_event=stop_event,
            presence_service=presence,  # type: ignore[arg-type]
        ),
        timeout=1,
    )

    assert result == 0
    assert worker.calls == 2
    assert presence.offline == ["worker-under-test"]
