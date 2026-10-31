"""Heavy work in a process of its own, with a time and a memory limit.

Analysing a model of twenty megabytes took nineteen minutes and 1.45 GB in
the web process, and nothing could stop it: a thread cannot be killed, and
the memory was the web's. A feature that computes something whose cost
depends on what a visitor uploaded runs it here::

    from splent_framework.tasks.isolated import IsolatedFailed, run_isolated

    label = run_isolated(characterize, path, timeout=120, memory_mb=1024)

The function runs in a fresh child process (spawn, never a fork of a
threaded web process) that may use at most ``memory_mb`` megabytes, and is
killed after ``timeout`` seconds. It must be importable at the top level of
its module, take and return plain values (they cross the process boundary
pickled) and need no app context: a path in, a result out.

- ``IsolatedTimeout`` when it took longer than ``timeout``;
- ``IsolatedMemoryError`` when it went past ``memory_mb``, or the child died
  without a word (the kernel ends a process over its limit);
- ``IsolatedFailed`` for any other error, with the child's message.

All three are ``IsolatedFailed``, so a caller that only needs to know it
failed catches that one.

With ``ISOLATED_INLINE`` in the app's config (the testing configuration
sets it) the function runs in the caller, with no limit: a child process
costs seconds of imports, and a suite that makes hundreds of models spent
an hour starting them. Its errors still come as the three above. A test of
the isolation itself sets it to False, or runs without an app.
"""

from __future__ import annotations

import multiprocessing
import traceback


class IsolatedFailed(RuntimeError):
    """The isolated work did not end with a result."""


class IsolatedTimeout(IsolatedFailed):
    """It took longer than its time limit."""


class IsolatedMemoryError(IsolatedFailed):
    """It needed more memory than its limit."""


def _limit_memory(memory_bytes: int | None) -> None:
    if not memory_bytes:
        return
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (memory_bytes, memory_bytes))
    except (ImportError, ValueError, OSError):
        pass  # a platform without the limit runs unbounded, the time still holds


def _child(conn, memory_bytes, func, args, kwargs):
    _limit_memory(memory_bytes)
    try:
        conn.send(("ok", func(*args, **kwargs)))
    except MemoryError:
        conn.send(("memory", ""))
    except BaseException as error:  # noqa: BLE001 - reported to the parent
        conn.send(("error", "".join(traceback.format_exception_only(error)).strip()))
    finally:
        conn.close()


def _inline() -> bool:
    """Whether the app being served runs isolated work in the caller."""
    from flask import current_app, has_app_context

    return has_app_context() and bool(current_app.config.get("ISOLATED_INLINE"))


def _run_inline(func, args, kwargs):
    try:
        return func(*args, **kwargs)
    except MemoryError as exc:
        raise IsolatedMemoryError(f"{func.__qualname__} ran out of memory") from exc
    except Exception as exc:
        raise IsolatedFailed(f"{type(exc).__name__}: {exc}") from exc


def run_isolated(func, *args, timeout: float, memory_mb: int | None = None, **kwargs):
    """``func(*args, **kwargs)`` in a child process (see the module doc)."""
    if _inline():
        return _run_inline(func, args, kwargs)
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    memory_bytes = int(memory_mb * 1024 * 1024) if memory_mb else None
    process = context.Process(
        target=_child, args=(sender, memory_bytes, func, args, kwargs), daemon=True
    )
    process.start()
    sender.close()
    try:
        if not receiver.poll(timeout):
            raise IsolatedTimeout(f"{func.__qualname__} took longer than {timeout} s")
        try:
            kind, value = receiver.recv()
        except EOFError:
            raise IsolatedMemoryError(
                f"{func.__qualname__} ended without a result, past its memory limit "
                "or killed"
            ) from None
    finally:
        if process.is_alive():
            process.kill()
        process.join(5)
        receiver.close()
    if kind == "ok":
        return value
    if kind == "memory":
        raise IsolatedMemoryError(
            f"{func.__qualname__} needed more than {memory_mb} MB"
        )
    raise IsolatedFailed(value)
