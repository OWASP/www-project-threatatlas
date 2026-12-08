"""Push server-side events (agent proposals, reviews, merges) to the diagram's
collaboration WebSocket room, from sync code running in the threadpool.

ponytail: in-process only. With several uvicorn workers/replicas, clients on
another process miss the push (they still see changes on refresh); move to
Redis pub/sub if the backend is ever scaled out.
"""

import asyncio
import logging

logger = logging.getLogger(__name__)
_loop: asyncio.AbstractEventLoop | None = None


def bind_loop(loop: asyncio.AbstractEventLoop) -> None:
    global _loop
    _loop = loop


def publish(diagram_id: int, message: dict) -> None:
    """Best-effort broadcast; never raises."""
    if _loop is None or _loop.is_closed():
        return
    try:
        from app.routers.collaboration import manager

        coro = manager.broadcast(diagram_id, message)
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is _loop:
            _loop.create_task(coro)
        else:
            asyncio.run_coroutine_threadsafe(coro, _loop)
    except Exception as exc:  # pragma: no cover
        logger.debug("collab publish failed: %s", exc)
