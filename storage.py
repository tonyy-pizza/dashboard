"""Atomic file writes shared by the dashboard-owned stores.

Same tmp-file + os.replace dance collector.py uses for cache.json: a reader
(or a crash mid-write) never sees a half-written file. The stores below are
written by the widget itself rather than the collector, so nothing watches
them — but a truncated todo.json would still lose the list.
"""

import json
import os
import stat
import tempfile
import time
from pathlib import Path

# os.replace() onto an existing file is atomic on POSIX and never contends.
# On Windows it is MoveFileEx, which fails with PermissionError (WinError 5,
# "Access is denied") in two quite different situations:
#
#   - another process holds the destination open: an antivirus scanner that
#     grabbed the file mid-write, the search indexer, a text editor left on
#     cache.json. This clears by itself in milliseconds, so it is worth
#     simply waiting out.
#   - the destination carries the read-only attribute, which a restore from
#     backup or an extract from a .zip can set. This never clears on its own,
#     and the dashboard owns these files, so drop the attribute and retry.
#
# Without this the whole app is affected, not just the cache: todo.json,
# habits.json, journal.org and rough_notes.txt all come through here.
REPLACE_ATTEMPTS = 6
REPLACE_BACKOFF = 0.05          # seconds, doubled each attempt, capped below
REPLACE_BACKOFF_MAX = 0.8


def _replace_with_retry(tmp_path, path: Path) -> None:
    delay = REPLACE_BACKOFF
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            os.replace(tmp_path, path)
            return
        except PermissionError:
            if attempt == REPLACE_ATTEMPTS - 1:
                raise
            # Cheap, and a no-op unless the file really is read-only.
            try:
                os.chmod(path, stat.S_IWRITE)
            except OSError:
                pass            # missing, or not ours to change
            time.sleep(delay)
            delay = min(delay * 2, REPLACE_BACKOFF_MAX)


def atomic_write_text(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        _replace_with_retry(tmp_path, path)
    except PermissionError as e:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        # The bare WinError 5 names the two paths and nothing else, which
        # reads like a bug in the dashboard rather than something holding
        # the file.
        raise PermissionError(
            f"could not replace {path} — something is holding it open "
            f"(antivirus mid-scan, the search indexer, or an editor with the "
            f"file open), or it is marked read-only. Original error: {e}"
        ) from e
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def load_json(path: Path, default):
    """Parse `path`, falling back to `default` for a missing or corrupt file.

    A corrupt file is left on disk untouched — the caller carries on with the
    default, and the next save overwrites it.
    """
    path = Path(path)
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def save_json(path: Path, data) -> None:
    atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
