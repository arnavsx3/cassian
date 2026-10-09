import asyncio
from dataclasses import dataclass
from typing import Protocol


@dataclass(slots=True)
class QueueMessage:
    job_id: str
    receipt_handle: str | None = None


class JobQueue(Protocol):
    async def enqueue(self, job_id: str) -> None: ...
    async def receive(self) -> QueueMessage | None: ...
    async def ack(self, message: QueueMessage) -> None: ...


class InMemoryJobQueue:
    def __init__(self) -> None:
        self._queue: asyncio.Queue[QueueMessage] = asyncio.Queue()

    async def enqueue(self, job_id: str) -> None:
        await self._queue.put(QueueMessage(job_id=job_id))

    async def receive(self) -> QueueMessage | None:
        return await self._queue.get()

    async def ack(self, message: QueueMessage) -> None:
        return None
