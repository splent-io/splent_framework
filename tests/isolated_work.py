"""Functions for test_isolated: importable at the top level of a module, as
a spawned child needs them."""

import time


def add(a, b):
    return a + b


def sleep_for(seconds):
    time.sleep(seconds)
    return "woke"


def eat_memory(megabytes):
    blocks = [bytearray(1024 * 1024) for _ in range(megabytes)]
    return len(blocks)


def fail():
    raise ValueError("no such model")
