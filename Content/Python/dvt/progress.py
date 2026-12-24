"""Cooperative progress for editor actions, with no UI for CLI callers."""
from contextlib import contextmanager
from contextvars import ContextVar


CANCELLED = 130
_current = ContextVar("dvt_slow_task", default=None)


class Cancelled(Exception):
    pass


@contextmanager
def scope(work, message, *, dialog=False):
    if not dialog and _current.get() is None:
        yield
        return
    import unreal

    with unreal.ScopedSlowTask(max(1, work), message) as task:
        token = _current.set(task)
        try:
            if dialog:
                task.make_dialog(True)
            yield
        finally:
            _current.reset(token)


def checkpoint():
    task = _current.get()
    if task is not None and task.should_cancel():
        raise Cancelled("Cancelled by the user.")


def step(message):
    task = _current.get()
    if task is not None:
        task.enter_progress_frame(1, message)
        checkpoint()
