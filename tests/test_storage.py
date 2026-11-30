"""Atomic writes, and the Windows case where the replace is refused.

os.replace() never contends on POSIX, so every one of these drives the
failure through a stubbed os.replace rather than trying to reproduce a
Windows file lock on a machine that cannot have one.
"""

import os
import stat

import pytest

import storage


def failing_replace(times, exc=PermissionError(5, "Access is denied")):
    """An os.replace that refuses `times` times, then works."""
    state = {"calls": 0}
    real = os.replace

    def replace(src, dst):
        state["calls"] += 1
        if state["calls"] <= times:
            raise exc
        return real(src, dst)

    replace.state = state
    return replace


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    """The backoff is real seconds; the tests only care that it is applied."""
    slept = []
    monkeypatch.setattr(storage.time, "sleep", slept.append)
    return slept


def test_a_plain_write_round_trips(tmp_path):
    target = tmp_path / "cache.json"

    storage.atomic_write_text(target, "hello")

    assert target.read_text(encoding="utf-8") == "hello"
    assert list(tmp_path.glob("*.tmp")) == []          # no scratch left behind


def test_a_transient_refusal_is_waited_out(tmp_path, monkeypatch, no_waiting):
    """An antivirus scanner holding the destination open for a moment is the
    common case, and it clears by itself."""
    target = tmp_path / "cache.json"
    target.write_text("old", encoding="utf-8")
    monkeypatch.setattr(storage.os, "replace", failing_replace(3))

    storage.atomic_write_text(target, "new")

    assert target.read_text(encoding="utf-8") == "new"
    assert len(no_waiting) == 3                        # backed off each time
    assert no_waiting == sorted(no_waiting)            # ...and lengthened


def test_the_backoff_is_capped(tmp_path, monkeypatch, no_waiting):
    target = tmp_path / "cache.json"
    monkeypatch.setattr(storage.os, "replace",
                        failing_replace(storage.REPLACE_ATTEMPTS - 1))

    storage.atomic_write_text(target, "new")

    assert max(no_waiting) <= storage.REPLACE_BACKOFF_MAX


def test_a_read_only_destination_has_the_attribute_dropped(tmp_path, monkeypatch):
    """A read-only file never clears by waiting, so waiting alone would burn
    every attempt and still fail."""
    target = tmp_path / "cache.json"
    target.write_text("old", encoding="utf-8")
    target.chmod(stat.S_IREAD)
    cleared = []
    real_chmod = os.chmod
    monkeypatch.setattr(storage.os, "chmod",
                        lambda p, mode, **kw: cleared.append((str(p), mode)))
    monkeypatch.setattr(storage.os, "replace", failing_replace(1))

    storage.atomic_write_text(target, "new")

    assert cleared and cleared[0][1] == stat.S_IWRITE
    assert target.read_text(encoding="utf-8") == "new"
    real_chmod(target, stat.S_IWRITE | stat.S_IREAD)   # so tmp_path tears down


def test_giving_up_explains_itself_and_leaves_no_scratch(tmp_path, monkeypatch):
    """The bare WinError 5 names two paths and nothing else, which reads like
    a bug in the dashboard rather than something holding the file."""
    target = tmp_path / "cache.json"
    target.write_text("old", encoding="utf-8")
    monkeypatch.setattr(storage.os, "replace", failing_replace(99))

    with pytest.raises(PermissionError, match="something is holding it open"):
        storage.atomic_write_text(target, "new")

    assert target.read_text(encoding="utf-8") == "old"  # the old file survives
    assert list(tmp_path.glob("*.tmp")) == []           # and no scratch is left


def test_an_unrelated_error_is_not_retried(tmp_path, monkeypatch, no_waiting):
    target = tmp_path / "cache.json"
    monkeypatch.setattr(storage.os, "replace",
                        failing_replace(99, exc=OSError("disk is full")))

    with pytest.raises(OSError, match="disk is full"):
        storage.atomic_write_text(target, "new")

    assert no_waiting == []                             # straight out, no backoff
    assert list(tmp_path.glob("*.tmp")) == []
