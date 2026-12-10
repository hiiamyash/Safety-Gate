"""Run a long-lived asyncio service and stop it cleanly on Ctrl+C or SIGTERM."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import signal
from collections.abc import Coroutine
from typing import Any


def run_service(main: Coroutine[Any, Any, None], name: str) -> None:
    """Run `main` until it ends or the process gets SIGINT/SIGTERM.

    A signal cancels the main task instead of raising KeyboardInterrupt inside whichever task
    happens to run, so every server closes its sockets and nothing logs a traceback.
    """
    async def runner() -> None:
        task = asyncio.ensure_future(main)
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(NotImplementedError):   # Windows has no add_signal_handler
                loop.add_signal_handler(sig, task.cancel)
        with contextlib.suppress(asyncio.CancelledError):
            await task

    try:
        asyncio.run(runner())
    except KeyboardInterrupt:
        pass
    logging.getLogger(name).info("stopped")
