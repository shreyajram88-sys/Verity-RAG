"""Measure the steps behind an answer, without the steps knowing who is asking."""

import threading
import time
from contextlib import contextmanager

_active = threading.local()


@contextmanager
def collect():
    """Gather the time spent in each `stage` on this thread, in milliseconds."""
    steps: dict[str, int] = {}
    _active.steps = steps
    try:
        yield steps
    finally:
        _active.steps = None


@contextmanager
def stage(name: str):
    start = time.perf_counter()
    try:
        yield
    finally:
        steps = getattr(_active, "steps", None)
        if steps is not None:
            steps[name] = steps.get(name, 0) + round((time.perf_counter() - start) * 1000)
