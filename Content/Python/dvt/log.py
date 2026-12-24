"""Logging that works inside Zone Kit (unreal.log) and in a plain Python shell."""
from contextlib import contextmanager
from contextvars import ContextVar

try:
    import unreal
except ImportError:  # outside the editor
    unreal = None

PREFIX = "DVT: "
_current_report = ContextVar("dvt_report", default=None)


@contextmanager
def collect_result():
    report = {"summary": [], "errors": []}
    token = _current_report.set(report)
    try:
        yield report
    finally:
        _current_report.reset(token)


def summary(message):
    info(message)
    report = _current_report.get()
    if report is not None:
        report["summary"].append(str(message))


def info(message):
    if unreal is not None:
        unreal.log(PREFIX + str(message))
    else:
        print(PREFIX + str(message))


def warning(message):
    if unreal is not None:
        unreal.log_warning(PREFIX + str(message))
    else:
        print(PREFIX + "WARNING " + str(message))


def error(message):
    report = _current_report.get()
    if report is not None:
        report["errors"].append(str(message).split("\nTraceback (most recent call last):", 1)[0])
    if unreal is not None:
        unreal.log_error(PREFIX + str(message))
    else:
        print(PREFIX + "ERROR " + str(message))
