from cassian.core.config import Settings
from cassian.infra.checkpoints import FileCheckpointStore
from cassian.infra.job_repositories import FileJobRepository
from cassian.infra.queueing import InMemoryJobQueue
from cassian.runtime import build_job_queue, build_worker_runtime


def test_build_job_queue_returns_memory_queue() -> None:
    settings = Settings(
        queue_backend="memory",
        checkpoint_backend="filesystem",
        embedded_worker_enabled=False,
    )

    queue = build_job_queue(settings)
    assert isinstance(queue, InMemoryJobQueue)


def test_build_job_queue_requires_sqs_queue_url() -> None:
    settings = Settings(
        queue_backend="sqs",
        checkpoint_backend="filesystem",
        embedded_worker_enabled=False,
        sqs_queue_url=None,
    )

    try:
        build_job_queue(settings)
    except ValueError as exc:
        assert "SQS_QUEUE_URL" in str(exc)
    else:
        raise AssertionError("Expected ValueError for missing SQS_QUEUE_URL")


def test_standalone_worker_runtime_does_not_require_job_queue(tmp_path) -> None:
    settings = Settings(
        queue_backend="sqs",
        sqs_queue_url=None,
        embedded_worker_enabled=False,
    )

    runtime = build_worker_runtime(
        settings=settings,
        job_repository=FileJobRepository(base_path=tmp_path / "jobs"),
        checkpoint_store=FileCheckpointStore(base_path=tmp_path / "checkpoints"),
    )

    assert runtime.settings.queue_backend == "sqs"
    assert isinstance(runtime.worker.job_queue, InMemoryJobQueue)
