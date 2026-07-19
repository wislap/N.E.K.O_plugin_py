from __future__ import annotations

import argparse
import asyncio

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

    async def run_once(self, _database: object, *, worker_id: str) -> None:
        assert worker_id == "worker-under-test"
        self.calls += 1
        self.started.set()
        await self.release.wait()


def worker_args() -> argparse.Namespace:
    return argparse.Namespace(
        worker_id="worker-under-test",
        poll_seconds=60.0,
        lease_seconds=900,
        workspace_root=None,
        docker_workspace_root=None,
        once=False,
    )


async def test_shutdown_waits_for_the_in_flight_job_and_claims_no_new_work():
    worker = BlockingWorker()
    stop_event = asyncio.Event()
    task = asyncio.create_task(
        run(
            worker_args(),
            worker=worker,  # type: ignore[arg-type]
            session_factory=FakeSessionContext,
            stop_event=stop_event,
        )
    )

    await worker.started.wait()
    stop_event.set()
    await asyncio.sleep(0)
    assert not task.done()

    worker.release.set()
    assert await task == 0
    assert worker.calls == 1


async def test_shutdown_interrupts_an_idle_poll_without_claiming_work_again():
    class IdleWorker:
        def __init__(self) -> None:
            self.calls = 0

        async def run_once(self, _database: object, *, worker_id: str) -> None:
            assert worker_id == "worker-under-test"
            self.calls += 1

    worker = IdleWorker()
    stop_event = asyncio.Event()
    task = asyncio.create_task(
        run(
            worker_args(),
            worker=worker,  # type: ignore[arg-type]
            session_factory=FakeSessionContext,
            stop_event=stop_event,
        )
    )
    while worker.calls == 0:
        await asyncio.sleep(0)

    stop_event.set()
    assert await asyncio.wait_for(task, timeout=1) == 0
    assert worker.calls == 1
