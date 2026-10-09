import asyncio
import contextlib
import logging
from time import monotonic

from cassian.domain.models import JobStatus
from cassian.infra.queueing import JobQueue
from cassian.services.checkpoint_store import CheckpointConflictError
from cassian.services.job_state import AppState, WorkerFencedError
from cassian.workers.interruption import InterruptionMonitor

logger = logging.getLogger(__name__)


class LocalWorker:
    def __init__(
        self,
        state: AppState,
        job_queue: JobQueue,
        chunk_delay_seconds: float = 0.05,
        poll_interval_seconds: float = 1.0,
        interruption_monitor: InterruptionMonitor | None = None,
        interruption_poll_seconds: float = 5.0,
    ) -> None:
        self.state = state
        self.job_queue = job_queue
        self.chunk_delay_seconds = chunk_delay_seconds
        self.poll_interval_seconds = poll_interval_seconds
        self.interruption_monitor = interruption_monitor
        self.interruption_poll_seconds = interruption_poll_seconds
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
    ) -> None:
        next_interruption_check = 0.0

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
                    return

                if (
                    worker_generation is not None
                    and self.interruption_monitor is not None
                    and monotonic() >= next_interruption_check
                ):
                    next_interruption_check = (
                        monotonic() + self.interruption_poll_seconds
                    )
                    notice = await asyncio.to_thread(self.interruption_monitor.check)

                    if notice is not None:
                        self.state.mark_spot_interruption(
                            job_id,
                            worker_generation=worker_generation,
                            action=notice.action,
                        )
                        logger.warning(
                            "Spot interruption received for job %s: %s",
                            job_id,
                            notice.action,
                        )
                        return

                self.state.record_worker_heartbeat(
                    job_id,
                    worker_generation=worker_generation,
                )
                job = self.state.advance_job(
                    job_id,
                    worker_generation=worker_generation,
                )

                if job.status == JobStatus.COMPLETED:
                    return

                if shutdown_event is not None and shutdown_event.is_set():
                    logger.info(
                        "Termination requested for job %s after checkpoint",
                        job_id,
                    )
                    return

                await asyncio.sleep(self.chunk_delay_seconds)
        except (CheckpointConflictError, WorkerFencedError):
            logger.info("Worker for job %s was fenced and is stopping", job_id)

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
