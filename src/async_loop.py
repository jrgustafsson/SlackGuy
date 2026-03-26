import asyncio
import threading

_loop: asyncio.AbstractEventLoop | None = None
_thread: threading.Thread | None = None


def get_loop() -> asyncio.AbstractEventLoop:
    global _loop, _thread
    if _loop is None or _loop.is_closed():
        _loop = asyncio.new_event_loop()
        _thread = threading.Thread(target=_loop.run_forever, daemon=True)
        _thread.start()
    return _loop


def run_async(coro):
    loop = get_loop()
    future = asyncio.run_coroutine_threadsafe(coro, loop)
    return future.result()


def sync_bridge(async_fn):
    """Create a synchronous wrapper for an async function.

    Usage:
        answer_question_sync = sync_bridge(answer_question)
    """
    def wrapper(*args, **kwargs):
        return run_async(async_fn(*args, **kwargs))
    wrapper.__name__ = f"{async_fn.__name__}_sync"
    wrapper.__doc__ = f"Sync wrapper for {async_fn.__name__}."
    return wrapper


def shutdown_loop():
    global _loop, _thread
    if _loop is not None and _loop.is_running():
        _loop.call_soon_threadsafe(_loop.stop)
        if _thread is not None:
            _thread.join(timeout=5)
        _loop.close()
        _loop = None
        _thread = None
