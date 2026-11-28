"""Progress lines for the operator's terminal (docs/plans/general_done_operator-progress.md).

The target writes ``progress: {"message": ..., "detail": ...}`` lines to its
stderr, which the controller already keeps in the private ``.ssh.log``; the
controller also shows them, with a timestamp, while the operation runs.
Progress is informational only: it never travels in the deployment channel and
never decides success, so a lost or malformed line changes nothing.
"""

import json
import re
import sys
import time
from typing import Callable, TextIO

PREFIX = "progress: "
MAX_MESSAGE = 200
MAX_DETAIL = 300
_UNPRINTABLE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_enabled = False


def enable() -> None:
    """Called by the target's ``serve`` only, so tests and other callers stay quiet."""
    global _enabled
    _enabled = True


def report(message: str, detail: str | None = None) -> None:
    """Best effort: a closed or full stderr never affects the operation."""
    if not _enabled:
        return
    value = {"message": message, **({"detail": detail} if detail else {})}
    try:
        sys.stderr.write(PREFIX + json.dumps(value) + "\n")
        sys.stderr.flush()
    except (OSError, ValueError):
        pass


def _clean(value: object, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    text = _UNPRINTABLE.sub(" ", value).strip()[:limit]
    return text or None


def parse(line: bytes) -> tuple[str, str | None] | None:
    """A target progress line as (message, detail), terminal control characters removed."""
    text = line.decode("utf-8", "replace").rstrip("\r\n")
    if not text.startswith(PREFIX):
        return None
    try:
        value = json.loads(text[len(PREFIX):])
    except ValueError:
        return None
    if not isinstance(value, dict):
        return None
    message = _clean(value.get("message"), MAX_MESSAGE)
    return (message, _clean(value.get("detail"), MAX_DETAIL)) if message else None


def size_text(count: int) -> str:
    for unit, factor in (("GB", 1024**3), ("MB", 1024**2), ("kB", 1024)):
        if count >= factor:
            return f"{count / factor:.1f} {unit}"
    return f"{count} bytes"


class Printer:
    """One line per step: ``[21:33:40] message``; verbose adds the time since the last line and details."""

    def __init__(self, stream: TextIO | None = None, *, verbose: bool = False,
                 clock: Callable[[], float] = time.time) -> None:
        self.stream = stream
        self.verbose = verbose
        self.clock = clock
        self.last: float | None = None

    def __call__(self, message: str, detail: str | None = None) -> None:
        now = self.clock()
        line = f"[{time.strftime('%H:%M:%S', time.localtime(now))}] {message}"
        if self.verbose:
            if self.last is not None:
                line += f" (+{round(now - self.last)} s)"
            if detail:
                line += f": {detail}"
        self.last = now
        stream = self.stream or sys.stderr
        try:
            stream.write(line + "\n")
            stream.flush()
        except (OSError, ValueError):
            pass
