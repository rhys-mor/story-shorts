"""Spend log (append-only JSONL) and cost estimates."""
import contextlib
import errno
import json
import os
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from story_shorts.project import Config, ProjectError

_LOCK = threading.Lock()
LOCK_TIMEOUT_S = 60
LOCK_FILE = Path(".story-shorts") / "spend.lock"


@contextlib.contextmanager
def _file_lock(path: Path):
    """Exclusive cross-process lock on a sidecar file, held only inside the with block."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o666)
    try:
        if sys.platform == "win32":
            import msvcrt

            deadline = time.monotonic() + LOCK_TIMEOUT_S
            while True:  # LK_LOCK gives up after ~10 s with EDEADLOCK; keep waiting up to the deadline
                try:
                    msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
                    break
                except OSError as e:
                    if e.errno != errno.EDEADLOCK:
                        raise
                    if time.monotonic() >= deadline:
                        raise ProjectError(
                            "could not lock .story-shorts/spend.lock for 60 s; "
                            "is another story-shorts command stuck?"
                        ) from None
            try:
                yield
            finally:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)

LOG = Path(".story-shorts") / "spend.jsonl"


def record(root: Path, command: str, item: str, usd: float, detail: str = "") -> None:
    path = Path(root) / LOG
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "command": command,
        "item": item,
        "usd": usd,
        "detail": detail,
    }
    line = json.dumps(entry) + "\n"
    # Thread lock for in-process writers (Windows emulates O_APPEND as seek+write), file lock across processes.
    with _LOCK, _file_lock(Path(root) / LOCK_FILE):
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o666)
        try:
            os.write(fd, line.encode("utf-8"))
        finally:
            os.close(fd)


def total(root: Path) -> float:
    path = Path(root) / LOG
    if not path.exists():
        return 0.0
    s = 0.0
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            s += json.loads(line)["usd"]
        except (json.JSONDecodeError, KeyError, TypeError):
            raise ProjectError(
                f".story-shorts/spend.jsonl line {n} is not valid JSON; fix or remove that line"
            ) from None
    return s


def _check_res(res: str) -> None:
    if res not in ("360p", "720p"):
        raise ProjectError(f"Unsupported resolution {res!r}. Omni's top resolution is 720p; use 360p or 720p.")


def estimate_video(cfg: Config, seconds: float, res: str) -> float:
    """A generation (a Frames shot): seconds at [prices] video_<res>_per_s."""
    _check_res(res)
    return seconds * cfg.prices[f"video_{res}_per_s"]


def estimate_edit(cfg: Config, seconds: float, res: str) -> float:
    """An Omni edit (a blender take's clay restyle, or `story-shorts edit`): seconds at [prices] edit_<res>_per_s."""
    _check_res(res)
    return seconds * cfg.prices[f"edit_{res}_per_s"]


def estimate_images(cfg: Config, n: int) -> float:
    return n * cfg.prices["image"]


def format_estimate(lines: list[tuple[str, float]]) -> str:
    out = ["Estimate (not a quote):"]
    out += [f"  {label}: US${usd:.2f}" for label, usd in lines]
    out.append(f"Total US${sum(usd for _, usd in lines):.2f}")
    return "\n".join(out)
