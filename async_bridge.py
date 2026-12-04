"""Shared background event loop bridge: async SDK → sync callers.

Exposes a single function ``run_sync(coro)`` that submits a coroutine to a
process-global daemon event loop and blocks until the result is ready.

The loop is started lazily on first call. The start sequence is race-free:
the loop reference is only published *after* ``is_running()`` confirms the
daemon thread has entered ``run_forever()``.
"""

from __future__ import annotations

import asyncio
import threading
from typing import Any, Coroutine, TypeVar

_T = TypeVar("_T")

_loop: asyncio.AbstractEventLoop | None = None
_loop_lock = threading.Lock()
_loop_ready = threading.Event()


def _start_loop() -> asyncio.AbstractEventLoop:
    """Create a new event loop, start it on a daemon thread, and return it.

    Blocks the caller until ``loop.is_running()`` is confirmed, so the
    reference published to ``_loop`` is always a live loop.
    """
    loop = asyncio.new_event_loop()
    ready = threading.Event()

    def _run() -> None:
        loop.call_soon(ready.set)  # signal from inside the loop — is_running() is True
        loop.run_forever()

    thread = threading.Thread(target=_run, daemon=True, name="hermex-event-loop")
    thread.start()
    ready.wait()  # block until the loop has started and confirmed is_running()
    return loop


def _get_loop() -> asyncio.AbstractEventLoop:
    global _loop
    if _loop is not None and _loop.is_running():
        return _loop
    with _loop_lock:
        if _loop is not None and _loop.is_running():
            return _loop
        _loop = _start_loop()
        return _loop


def run_sync(coro: Coroutine[Any, Any, _T]) -> _T:
    """Run *coro* on the shared background event loop and block until done."""
    future = asyncio.run_coroutine_threadsafe(coro, _get_loop())
    return future.result()
