import asyncio
import signal


def install_termination_handlers(shutdown_event: asyncio.Event) -> None:
    """Translate process termination signals into cooperative worker shutdown."""

    loop = asyncio.get_running_loop()

    for received_signal in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(received_signal, shutdown_event.set)
        except NotImplementedError:
            signal.signal(
                received_signal,
                lambda *_: loop.call_soon_threadsafe(shutdown_event.set),
            )
