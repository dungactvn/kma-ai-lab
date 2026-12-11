"""Cooperative cancellation shared by local job workers and network adapters."""
from contextvars import ContextVar

cancel_token = ContextVar("cancel_token", default=None)


class JobCancelled(Exception):
    pass


def checkpoint():
    event = cancel_token.get()
    if event is not None and event.is_set():
        raise JobCancelled
