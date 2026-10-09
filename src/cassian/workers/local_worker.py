import asyncio
import contextlib
import logging

from cassian.domain.models import JobStatus
from cassian.infra.queueing import JobQueue
from cassian.services.checkpoint_store import CheckpointConflictError
from cassian.services.job_state import AppState, WorkerFencedError

logger = logging.getLogger(__name__)


class LocalWorker:
    def __init__(
        self,
        state: AppState,
        job_queue: JobQueue,
        chunk_delay_seconds: float = 0.05,
        poll_interval_seconds: float = 1.0,
    ) -> None:
        self.state = state
        self.job_queue = job_queue
        self.chunk_delay_seconds = chunk_delay_seconds
        self.poll_interval_seconds = poll_interval_seconds
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    def start(self) -> None:
        self._task = asyncio.create_task(self.run(), name="cassian-local-worker")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def process_job(
        self,
        job_id: str,
        *,
        worker_generation: int | None = None,
        shutdown_event: asyncio.Event | None = None,
    ) -> bool:
        """Process a job and report whether a termination signal stopped it."""
        try:
            self.state.mark_running(
                job_id,
                worker_generation=worker_generation,
            )

            while True:
                if shutdown_event is not None and shutdown_event.is_set():
                    logger.info(
                        "Termination requested for job %s; preserving checkpoint",
                        job_id,
                    )
                    self._record_interruption(
                        job_id,
                        worker_generation=worker_generation,
                    )
                    return True

                self.state.record_worker_heartbeat(
                    job_id,
                    worker_generation=worker_generation,
                )
                job = self.state.advance_job(
                    job_id,
                    worker_generation=worker_generation,
                )

                if job.status == JobStatus.COMPLETED:
                    return False

                if shutdown_event is not None and shutdown_event.is_set():
                    logger.info(
                        "Termination requested for job %s after checkpoint",
                        job_id,
                    )
                    self._record_interruption(
                        job_id,
                        worker_generation=worker_generation,
                    )
                    return True

                await asyncio.sleep(self.chunk_delay_seconds)
        except (CheckpointConflictError, WorkerFencedError):
            logger.info("Worker for job %s was fenced and is stopping", job_id)
            return False

    def _record_interruption(
        self,
        job_id: str,
        *,
        worker_generation: int | None,
    ) -> None:
        if worker_generation is None:
            return
        try:
            self.state.mark_worker_interruption(
                job_id,
                worker_generation=worker_generation,
                action="Worker received SIGTERM before Kubernetes eviction",
            )
        except WorkerFencedError:
            logger.info("Worker for job %s was already fenced", job_id)

    async def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                message = await asyncio.wait_for(
                    self.job_queue.receive(),
                    timeout=self.poll_interval_seconds,
                )
            except TimeoutError:
                continue

            if message is None:
                continue

            await self.process_job(message.job_id)
            await self.job_queue.ack(message)
