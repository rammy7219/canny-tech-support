"""Runs device work on one background thread and reports back on the window's thread."""

import asyncio
import logging
import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, Signal

from ..device import friendly_error

log = logging.getLogger(__name__)


class Job:
    def __init__(self, loop):
        self._loop = loop
        self.task: asyncio.Task | None = None

    def cancel(self):
        self._loop.call_soon_threadsafe(lambda: self.task and self.task.cancel())


class Jobs(QObject):
    _call = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._call.connect(lambda function: function(), Qt.ConnectionType.QueuedConnection)
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="device", daemon=True)
        self._thread.start()

    def on_window(self, function: Callable[[], None]) -> None:
        self._call.emit(function)

    def start(self, coroutine, done: Callable, failed: Callable[[BaseException, str], None],
              cancelled: Callable[[], None] = lambda: None) -> Job:
        job = Job(self._loop)

        async def run():
            try:
                result = await coroutine
            except asyncio.CancelledError:
                self.on_window(cancelled)
            except Exception as error:
                log.info("Job failed", exc_info=error)
                text = friendly_error(error)
                self.on_window(lambda error=error: failed(error, text))
            else:
                self.on_window(lambda: done(result))

        def begin():
            job.task = self._loop.create_task(run())

        self._loop.call_soon_threadsafe(begin)
        return job

    def stop(self):
        def cancel_all():
            async def finish():
                tasks = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
                for task in tasks:
                    task.cancel()
                await asyncio.wait(tasks, timeout=3) if tasks else None
                self._loop.stop()
            self._loop.create_task(finish())
        if self._thread.is_alive():
            self._loop.call_soon_threadsafe(cancel_all)
            self._thread.join(5)
