"""Heavy work in a process of its own (splent_framework.tasks.isolated)."""

import time

import pytest

from splent_framework.tasks.isolated import (
    IsolatedFailed,
    IsolatedMemoryError,
    IsolatedTimeout,
    run_isolated,
)
from tests import isolated_work


def test_it_answers_the_result():
    assert run_isolated(isolated_work.add, 2, b=3, timeout=30) == 5


def test_past_its_time_it_is_killed():
    start = time.monotonic()
    with pytest.raises(IsolatedTimeout):
        run_isolated(isolated_work.sleep_for, 60, timeout=3)
    assert time.monotonic() - start < 15


def test_past_its_memory_it_stops_without_taking_the_caller():
    with pytest.raises(IsolatedMemoryError):
        run_isolated(isolated_work.eat_memory, 2000, timeout=60, memory_mb=300)
    # The caller goes on, with its own memory.
    assert run_isolated(isolated_work.add, 1, 1, timeout=30) == 2


def test_an_error_says_what_it_was():
    with pytest.raises(IsolatedFailed, match="no such model"):
        run_isolated(isolated_work.fail, timeout=30)
