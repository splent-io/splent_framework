"""The tasks a product can run, and how each one runs.

A task is a function at the top level of a module, marked with
:func:`task`. Its name is its dotted path, which is all a queued job
carries, so a worker that never imported the module still finds it.
"""

import importlib
from dataclasses import dataclass
from typing import Callable

#: More attempts than this hide a task that will never succeed.
MAX_RETRIES = 10
#: The longest wait between two attempts, whatever the backoff grows to.
MAX_BACKOFF = 3600
DEFAULT_BACKOFF = 10


@dataclass(frozen=True)
class TaskSpec:
    name: str
    func: Callable
    #: Seconds one attempt may take. None takes TASKS_DEFAULT_TIMEOUT.
    timeout: int | None = None
    #: Attempts after the first one fails. 0 tries once.
    retries: int = 0
    #: Seconds before the first retry, doubled for each one after.
    backoff: int = DEFAULT_BACKOFF

    @property
    def attempts(self) -> int:
        return self.retries + 1

    def delay(self, attempt: int) -> int:
        """Seconds to wait before attempt number ``attempt`` (2 is the
        first retry)."""
        return min(self.backoff * 2 ** max(attempt - 2, 0), MAX_BACKOFF)

    def delays(self) -> list[int]:
        """The wait before each retry, in order."""
        return [self.delay(attempt) for attempt in range(2, self.attempts + 1)]


_registry: dict[str, TaskSpec] = {}


def _positive(value, what: str):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{what} must be a whole number of seconds above 0")
    return value


def task(func=None, *, timeout=None, retries=0, backoff=DEFAULT_BACKOFF):
    """Mark a function as a task.

    ::

        @task(timeout=60, retries=2)
        def transform_uvl(hubfile_id): ...

    The function stays a plain function, still callable directly, and
    carries its :class:`TaskSpec` as ``splent_task``. Write it so that
    running it twice does no harm: it takes ids, reads what it needs and
    writes the result whole, because a retry or a second enqueue runs it
    again.
    """
    if (
        isinstance(retries, bool)
        or not isinstance(retries, int)
        or not 0 <= retries <= MAX_RETRIES
    ):
        raise ValueError(f"retries must be between 0 and {MAX_RETRIES}")

    def decorate(fn):
        if "<locals>" in fn.__qualname__ or "." in fn.__qualname__:
            raise ValueError(
                f"{fn.__qualname__} is not at the top level of its module, so "
                "a worker cannot import it by name. Move it there."
            )
        spec = TaskSpec(
            name=f"{fn.__module__}.{fn.__qualname__}",
            func=fn,
            timeout=_positive(timeout, "timeout"),
            retries=retries,
            backoff=_positive(backoff, "backoff") or DEFAULT_BACKOFF,
        )
        _registry[spec.name] = spec
        fn.splent_task = spec
        return fn

    return decorate(func) if func is not None else decorate


def resolve(target) -> TaskSpec:
    """The task named ``target``, or the one a decorated function carries.

    A dotted name that nobody registered is imported, which registers it
    when the module marks it with :func:`task`. A plain function found
    that way runs with the defaults, which is what lets code that names
    its tasks by path, as RQ did, move over before it marks them.
    """
    if callable(target):
        spec = getattr(target, "splent_task", None)
        if spec is None:
            raise TypeError(
                f"{getattr(target, '__qualname__', target)!r} is not a task. "
                "Mark it with @task, or pass its dotted name."
            )
        return spec
    name = str(target)
    spec = _registry.get(name)
    if spec is not None:
        return spec
    module_name, _, attr = name.rpartition(".")
    if not module_name:
        raise LookupError(f"{name!r} is not a dotted path to a task")
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        raise LookupError(f"No task {name!r}: {exc}") from exc
    func = getattr(module, attr, None)
    if not callable(func):
        raise LookupError(f"No task {name!r}: {module_name} has no {attr}")
    return getattr(func, "splent_task", None) or TaskSpec(name=name, func=func)
