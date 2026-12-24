"""Experimental, finite watch session for an explicitly selected leaf folder."""
import os
import fcntl
from contextlib import contextmanager
import time
from pathlib import Path

from event_refresh import chain, row_path, mark_dirty, mark_gap, refresh_leaf
from native_events import watcher
from reconcile import current_scan, locked, private


@contextmanager
def session_lock(database):
    path=Path(database).expanduser().absolute()
    path=path.parent.resolve(strict=True)/path.name
    lock=path.with_name(path.name+'.watch.lock')
    fd=os.open(lock,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        if not private(os.fstat(fd)):
            raise ValueError('Invalid watcher lock.')
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def watch_session(database, folder_id, seconds=30, on_ready=lambda: None):
    with session_lock(database):
        return _watch_session(database,folder_id,seconds,on_ready)


def _watch_session(database, folder_id, seconds, on_ready):
    """Reconcile initial state and native hints; mark scope stale on exit.

    There is no replay across sessions and no implicit whole-volume coverage.
    A gap is retained until a verified rescan. Never touch file contents.
    """
    if type(folder_id) is not int or folder_id <= 0:
        raise ValueError('Invalid folder ID.')
    if not 0 < seconds <= 300:
        raise ValueError('Watch session must be between 0 and 300 seconds.')
    path = Path(database).expanduser().absolute()
    with locked(database) as db:
        scan = current_scan(db)
        rows = chain(db, scan, folder_id)
        folder = row_path(rows[0])
        original = path.stat()
        mark_dirty(db, -folder_id)  # Durable session marker survives a crash.

    def same_db(db):
        if not os.path.samestat(original, path.stat()) or current_scan(db) != scan:
            raise ValueError('Index replaced during watch session.')

    try:
        with watcher(folder) as watch:
            with locked(database) as db:
                same_db(db)
                if not refresh_leaf(db, folder_id):
                    return False
            on_ready()
            deadline = time.monotonic()+seconds
            while time.monotonic() < deadline:
                result = watch.wait(min(.25, max(.001, deadline-time.monotonic())))
                if result == 'timeout':
                    continue
                with locked(database) as db:
                    same_db(db)
                    if result == 'gap':
                        mark_gap(db)
                        return False
                    if not refresh_leaf(db, folder_id):
                        return False
            return True
    finally:
        # No offline event replay is claimed for either platform in this stage.
        with locked(database) as db:
            same_db(db)
            with db:
                db.execute('BEGIN IMMEDIATE')
                db.execute('INSERT OR IGNORE INTO event_dirty VALUES (?)',(folder_id,))
                db.execute('DELETE FROM event_dirty WHERE folder_id=?',(-folder_id,))
