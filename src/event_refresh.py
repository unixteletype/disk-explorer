"""Bounded metadata reconciliation for an existing leaf-directory event hint.

This is the adapter-neutral first stage; no continuous filesystem watcher.
"""
from contextlib import ExitStack
import os
from pathlib import Path
import sqlite3
import stat
import subprocess

from reconcile import current_scan, pending_count
from scanner import COLUMNS, PARAMS, display, mounts

MAX_CHILDREN = 4096
ID_FLOOR = 1 << 40  # Separate event-generated IDs from historical full scans.
ID_LIMIT = (1 << 53) - 1  # Browser review keys are JS safe integers.


def stale_count(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='event_dirty'").fetchone():
        return 0
    return db.execute('SELECT count(*) FROM event_dirty').fetchone()[0]


def mark_dirty(db, folder_id):
    with db:
        db.execute('BEGIN IMMEDIATE')
        current_scan(db)
        db.execute('CREATE TABLE IF NOT EXISTS event_dirty(folder_id INTEGER PRIMARY KEY)')
        db.execute('INSERT OR IGNORE INTO event_dirty VALUES (?)', (folder_id,))


def mark_gap(db):
    """A gap is not a delete event. Only a verified replacement clears it."""
    mark_dirty(db, 0)


def row_path(row):
    path = Path(os.fsdecode(row['path_bytes']))
    if not path.is_absolute() or os.path.normpath(os.fspath(path)) != os.fspath(path):
        raise ValueError('Unexpected indexed path.')
    return path


def identity(info, row):
    return (stat.S_ISDIR(info.st_mode) and str(info.st_dev) == row['device'] and
            str(info.st_ino) == row['inode'])


def stamp(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_nlink, info.st_size,
            info.st_blocks, info.st_mtime_ns, info.st_ctime_ns)


def values(scan, parent, path, info, kind, tree=None):
    size = info.st_blocks * 512
    birth = getattr(info, 'st_birthtime_ns', None)
    if birth is None and hasattr(info, 'st_birthtime'):
        birth = int(info.st_birthtime * 1e9)
    return (scan, parent, display(path), os.fsencode(path), kind, str(info.st_dev),
            str(info.st_ino), info.st_mode, info.st_uid, info.st_gid, info.st_nlink,
            info.st_size, size, size, size if tree is None else tree,
            info.st_mtime_ns, info.st_ctime_ns, birth,
            'leaf' if kind == 'file' else 'scanned')


def chain(db, scan, folder_id):
    rows = []
    seen = set()
    while folder_id is not None:
        if folder_id in seen or len(rows) >= 128:
            raise ValueError('Invalid ancestor chain.')
        seen.add(folder_id)
        row = db.execute('SELECT * FROM entries WHERE scan_id=? AND id=?', (scan, folder_id)).fetchone()
        if (not row or row['kind'] != 'directory' or row['tree_bytes'] is None
                or row['traversal'] not in ('scanned','partial')):
            raise ValueError('Directory not verified.')
        if rows and row_path(rows[-1]).parent != row_path(row):
            raise ValueError('Inconsistent ancestor path.')
        rows.append(row)
        folder_id = row['parent_id']
    if not rows or rows[0]['traversal'] != 'scanned':
        raise ValueError('Incomplete leaf directory.')
    return rows


def snapshot(db, scan, rows, limit):
    folder = rows[0]
    path = row_path(folder)
    dbpath = Path(db.execute('PRAGMA database_list').fetchone()[2]).resolve()
    if dbpath.parent == path or dbpath.parent == path.resolve(strict=True):
        raise ValueError('Index directory is not eligible.')
    # Check both original and current mount boundaries, including same-device mounts.
    boundaries = {os.path.realpath(m[0]) for m in mounts()}
    boundaries.update(os.path.realpath(r[0]) for r in db.execute('SELECT mount FROM volumes WHERE scan_id=?', (scan,)))
    if any(Path(m).parent == path for m in boundaries):
        raise ValueError('Directory contains a mount boundary.')
    old = db.execute('SELECT * FROM entries WHERE parent_id=? LIMIT ?', (folder['id'], limit+1)).fetchall()
    if len(old) > limit or any(r['scan_id'] != scan or r['kind'] != 'file' or r['nlink'] != 1
                               or r['accounted_bytes'] != r['allocated_bytes'] for r in old):
        raise ValueError('Directory requires broader reconciliation.')
    if folder['accounted_bytes'] != folder['allocated_bytes'] or folder['tree_bytes'] != folder['accounted_bytes'] + sum(r['accounted_bytes'] for r in old):
        raise ValueError('Inconsistent leaf accounting.')
    root_to_leaf = list(reversed(rows))
    with ExitStack() as stack:
        fds = []
        for i, row in enumerate(root_to_leaf):
            name = str(row_path(row)) if i == 0 else row_path(row).name
            fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fds[-1] if fds else None)
            stack.callback(os.close, fd)
            if not identity(os.fstat(fd), row):
                raise ValueError('Directory identity changed.')
            fds.append(fd)
        leaf = fds[-1]
        before = os.fstat(leaf)
        found = {}
        with os.scandir(leaf) as children:
            for entry in children:
                if len(found) >= limit:
                    raise ValueError('Directory budget exceeded.')
                info = os.stat(entry.name, dir_fd=leaf, follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_dev != before.st_dev:
                    raise ValueError('Unsupported directory entry.')
                found[entry.name] = info
        for name, info in found.items():
            if stamp(os.stat(name, dir_fd=leaf, follow_symlinks=False)) != stamp(info):
                raise ValueError('File changed during reconciliation.')
        after = os.fstat(leaf)
        if stamp(before) != stamp(after):
            raise ValueError('Directory changed during reconciliation.')
        for i, row in enumerate(root_to_leaf):
            name = str(row_path(row)) if i == 0 else row_path(row).name
            if not identity(os.stat(name, dir_fd=fds[i-1] if i else None, follow_symlinks=False), row):
                raise ValueError('Directory moved during reconciliation.')
    current = {os.fsencode(path/name): values(scan, folder['id'], path/name, info, 'file') for name, info in found.items()}
    old_by_path = {r['path_bytes']: r for r in old}
    if len(old_by_path) != len(old):
        raise ValueError('Duplicate indexed paths.')
    tree = after.st_blocks*512 + sum(v[13] for v in current.values())
    directory = values(scan, folder['parent_id'], path, after, 'directory', tree)
    return old_by_path, current, directory, tree-folder['tree_bytes']


def refresh_leaf(db, folder_id, limit=MAX_CHILDREN):
    """Apply one bounded directory hint or leave the index marked stale."""
    if type(folder_id) is not int or folder_id <= 0 or not 1 <= limit <= MAX_CHILDREN:
        raise ValueError('Invalid directory hint or budget.')
    mark_dirty(db, folder_id)  # Commit intent before checking or mutating entries.
    try:
        with db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT 1 FROM event_dirty WHERE folder_id=0').fetchone() or pending_count(db):
                return False
            scan = current_scan(db)
            if not any(r[1] == 'entries_parent' for r in db.execute('PRAGMA index_list(entries)')):
                return False
            rows = chain(db, scan, folder_id)
            old, current, directory, delta = snapshot(db, scan, rows, limit)
            if any(r['tree_bytes'] + delta < 0 for r in rows):
                raise ValueError('Invalid ancestor total.')
            db.execute('CREATE TABLE IF NOT EXISTS event_ids(last_id INTEGER NOT NULL)')
            high = db.execute('SELECT last_id FROM event_ids').fetchone()
            high = max(ID_FLOOR, high[0] if high else 0, db.execute('SELECT max(id) FROM entries').fetchone()[0] or 0)
            for path, row in old.items():
                if path not in current or tuple(row[c] for c in COLUMNS.split(',')) != current[path]:
                    db.execute('DELETE FROM entries WHERE id=?', (row['id'],))
            for path, value in current.items():
                if path in old and tuple(old[path][c] for c in COLUMNS.split(',')) == value:
                    continue
                high += 1
                if high > ID_LIMIT:
                    raise ValueError('Review ID limit exceeded.')
                db.execute(f'INSERT INTO entries(id,{COLUMNS}) VALUES (?,{PARAMS})', (high,*value))
            db.execute('DELETE FROM event_ids')
            db.execute('INSERT INTO event_ids VALUES (?)', (high,))
            db.execute(f'UPDATE entries SET ({COLUMNS})=({PARAMS}) WHERE id=?', (*directory, folder_id))
            db.executemany('UPDATE entries SET tree_bytes=tree_bytes+? WHERE id=?', ((delta,r['id']) for r in rows[1:]))
            db.execute('DELETE FROM event_dirty WHERE folder_id=?', (folder_id,))
            return True
    except (OSError, ValueError, RuntimeError, sqlite3.Error, subprocess.SubprocessError):
        return False
