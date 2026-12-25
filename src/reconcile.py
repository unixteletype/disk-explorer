"""Small, recoverable updates for confirmed local Trash operations."""
from contextlib import contextmanager, closing
import fcntl
import os
from pathlib import Path
import host_identity
import sqlite3
import stat
import sys

import actions


def private(info):
    return (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
            and not info.st_mode & 0o077 and info.st_nlink == 1)


@contextmanager
def locked(database):
    path = Path(database).expanduser().absolute()
    path = path.parent.resolve(strict=True) / path.name
    lock = path.with_name(path.name + '.rescan.lock')
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        if not private(os.fstat(fd)) or not private(path.lstat()):
            raise ValueError('Expected private local index and lock.')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for suffix in ('-journal', '-wal', '-shm'):
            sidecar = Path(str(path) + suffix)
            if os.path.lexists(sidecar) and not private(sidecar.lstat()):
                raise ValueError('Unexpected index sidecar.')
        with closing(sqlite3.connect(path.as_uri() + '?mode=rw', uri=True, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('PRAGMA synchronous=FULL')
            if db.execute('PRAGMA journal_mode').fetchone()[0] != 'delete':
                raise ValueError('Unsupported index journal mode.')
            yield db
    finally:
        os.close(fd)


def pending_count(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pending_trash'").fetchone():
        return 0
    return db.execute('SELECT count(*) FROM pending_trash').fetchone()[0]


def current_scan(db):
    row = db.execute('SELECT id,host,status FROM scans ORDER BY id DESC LIMIT 1').fetchone()
    if not row or not host_identity.matches(row['host']) or row['status'] not in ('complete', 'complete_with_errors'):
        raise ValueError('Expected a completed local scan.')
    return row['id']


def record(db, ids):
    """Commit recovery intent before any file operation."""
    with db:
        db.execute('BEGIN IMMEDIATE')
        scan = current_scan(db)
        db.execute('CREATE TABLE IF NOT EXISTS pending_trash(entry_id INTEGER PRIMARY KEY REFERENCES entries(id))')
        for i in ids:
            row = db.execute('SELECT kind,nlink FROM entries WHERE id=? AND scan_id=?', (i, scan)).fetchone()
            if not row or row['kind'] != 'file' or row['nlink'] != 1:
                raise ValueError('Invalid indexed file.')
            db.execute('INSERT OR IGNORE INTO pending_trash VALUES (?)', (i,))


def same_identity(row, info):
    if str(info.st_ino) != row['inode']:
        return False
    if str(info.st_dev) == row['device']:
        return True
    if sys.platform == 'darwin' and hasattr(info, 'st_birthtime'):
        birth = getattr(info, 'st_birthtime_ns', int(info.st_birthtime * 1e9))
        return row['birthtime_ns'] == birth
    return False


def reconcile_one(db, scan, row):
    if row['scan_id'] != scan or row['kind'] != 'file' or row['nlink'] != 1:
        return False
    path = actions.personal_path(row['path'])
    if os.fsencode(row['path']) != row['path_bytes']:
        return False
    # A missing ancestor or symlink swap is not evidence that a file moved.
    parent = db.execute('SELECT * FROM entries WHERE id=? AND scan_id=?', (row['parent_id'], scan)).fetchone()
    if not parent or parent['kind'] != 'directory' or path.parent.resolve(strict=True) != path.parent:
        return False
    if not same_identity(parent, path.parent.lstat()):
        return False
    try:
        info = path.lstat()
    except FileNotFoundError:
        info = None
    if info is not None:
        # Cancelled/move failed and original unchanged: clear intent only.
        return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and same_identity(row, info)
                and (info.st_size, info.st_mtime_ns, info.st_ctime_ns) ==
                (row['logical_bytes'], row['mtime_ns'], row['ctime_ns']))
    # Verify ancestor totals before changing anything. Walk by primary key,
    # never by an unindexed filename or full-table traversal.
    ancestors = []
    seen = set()
    amount = row['accounted_bytes']
    while parent is not None:
        i = parent['id']
        if (i in seen or parent['kind'] != 'directory' or parent['tree_bytes'] is None
                or amount < 0 or parent['tree_bytes'] < amount):
            return False
        seen.add(i)
        ancestors.append(i)
        if parent['parent_id'] is None:
            break
        parent = db.execute('SELECT * FROM entries WHERE id=? AND scan_id=?', (parent['parent_id'], scan)).fetchone()
        if parent is None:
            return False
    db.execute('DELETE FROM pending_trash WHERE entry_id=?', (row['id'],))
    db.execute('DELETE FROM entries WHERE id=?', (row['id'],))
    db.executemany('UPDATE entries SET tree_bytes=tree_bytes-? WHERE id=?', [(amount, i) for i in ancestors])
    return True


def recover(db):
    """Reconcile only recorded intents; leave unknown paths explicitly pending."""
    if not pending_count(db):
        return 0
    with db:
        db.execute('BEGIN IMMEDIATE')
        scan = current_scan(db)
        rows = db.execute('SELECT entries.* FROM pending_trash JOIN entries ON entries.id=pending_trash.entry_id').fetchall()
        for row in rows:
            try:
                if reconcile_one(db, scan, row):
                    db.execute('DELETE FROM pending_trash WHERE entry_id=?', (row['id'],))
            except (OSError, ValueError, RuntimeError):
                pass
    return pending_count(db)
