"""What this machine has already done: hashed files and sent readings. SQLite, on this machine only."""

from __future__ import annotations

import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from . import tools
from .config import state_dir

# A dropped file whose read fails is tried again after these waits, then given up until ENGINE_REV changes. It used to be
# marked read on the first failure, so one full disk or one failed model download lost the file for good. A try is
# counted before the read starts, so a read that never ends (killed at watch.RUN_DEADLINE_S) is counted too.
DROP_RETRY_WAITS_S = (10 * 60, 60 * 60)
DROP_TRIES = len(DROP_RETRY_WAITS_S) + 1


class State:
    def __init__(self, path: Path | None = None):
        self.path = path or state_dir() / "state.sqlite"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path)
        self.db.executescript(
            """
            create table if not exists files (path text primary key, size integer, mtime real, sha256 text);
            create table if not exists reads (sha256 text primary key, engine_rev text, sent_at real);
            create table if not exists drop_tries (sha256 text primary key, engine_rev text, tries integer, next_at real);
            """
        )

    def sha_of(self, path: Path) -> str:
        stat = path.stat()
        row = self.db.execute("select size, mtime, sha256 from files where path = ?", (str(path),)).fetchone()
        if row and row[0] == stat.st_size and abs(row[1] - stat.st_mtime) < 1e-6:
            return row[2]
        sha = tools.sha256_file(path)
        self.db.execute("insert or replace into files values (?, ?, ?, ?)", (str(path), stat.st_size, stat.st_mtime, sha))
        self.db.commit()
        return sha

    def read_sent(self, sha: str, engine_rev: str) -> bool:
        row = self.db.execute("select engine_rev from reads where sha256 = ?", (sha,)).fetchone()
        return bool(row and row[0] == engine_rev)

    def mark_sent(self, sha: str, engine_rev: str) -> None:
        self.db.execute("insert or replace into reads values (?, ?, ?)", (sha, engine_rev, time.time()))
        self.db.commit()

    # A dropped file whose read failed is tried again later, a few times, before it is given up (watch.read_drops).
    def drop_tries(self, sha: str, engine_rev: str) -> tuple[int, float]:
        """How often this file's read was started and did not finish, and when it may next be tried."""
        row = self.db.execute("select engine_rev, tries, next_at from drop_tries where sha256 = ?", (sha,)).fetchone()
        return (row[1], row[2]) if row and row[0] == engine_rev else (0, 0.0)

    def start_drop(self, sha: str, engine_rev: str, tries: int, next_at: float) -> None:
        self.db.execute("insert or replace into drop_tries values (?, ?, ?, ?)", (sha, engine_rev, tries, next_at))
        self.db.commit()

    def drops_given_up(self, engine_rev: str, tries: int) -> int:
        row = self.db.execute("select count(*) from drop_tries where engine_rev = ? and tries >= ?", (engine_rev, tries))
        return int(row.fetchone()[0])

    def clear_drop(self, sha: str) -> None:
        self.db.execute("delete from drop_tries where sha256 = ?", (sha,))
        self.db.commit()

    def close(self) -> None:
        self.db.close()


@contextmanager
def run_lock(stale_after: float = 1800):
    """One watch run at a time on this machine; a lock older than half an hour is taken over (a run never lives
    longer: watch.RUN_DEADLINE_S ends it)."""
    target = state_dir() / "watch.lock"
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and time.time() - target.stat().st_mtime > stale_after:
        target.unlink(missing_ok=True)
    try:
        handle = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        yield False
        return
    try:
        os.write(handle, str(os.getpid()).encode())
        os.close(handle)
        yield True
    finally:
        target.unlink(missing_ok=True)
