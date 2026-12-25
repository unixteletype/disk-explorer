#!/usr/bin/env python3
"""Replace a stopped full-disk index with a verified fresh snapshot."""
import argparse
from contextlib import closing
import fcntl
import os
from pathlib import Path
import host_identity
import sqlite3
import stat
import subprocess
import sys
import tempfile

from scanner import REFRESH_ID


def private_file(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError('Expected a private, user-owned regular index file.')
    for suffix in ('-journal', '-wal', '-shm'):
        if os.path.lexists(str(path) + suffix):
            raise ValueError('SQLite sidecar exists. Stop readers/writers and resolve it before rescanning.')
    return info


def signature(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def connect(path):
    return sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)


def snapshot(path):
    with closing(connect(path)) as db:
        if db.execute('PRAGMA application_id').fetchone()[0] == REFRESH_ID:
            raise ValueError('Use the existing incremental scan command for this index.')
        scan = db.execute('SELECT id,host,status,started_at,finished_at FROM scans ORDER BY id DESC LIMIT 1').fetchone()
        if not scan or not host_identity.matches(scan[1]) or scan[2] not in ('complete', 'complete_with_errors'):
            raise ValueError('Expected a completed local full scan.')
        roots = db.execute('SELECT path_bytes FROM entries WHERE scan_id=? AND parent_id IS NULL ORDER BY id', (scan[0],)).fetchall()
        if not roots:
            raise ValueError('The existing index has no scan roots.')
        return scan, [os.fsdecode(r[0]) for r in roots]


def validate_candidate(path, roots, allow_skipped):
    scan, found = snapshot(path)
    if set(roots) != set(found) or len(found) != len(roots):
        raise ValueError('The new scan did not cover the existing root set.')
    if scan[2] == 'complete_with_errors' and not allow_skipped:
        raise ValueError('Scan has skipped/error entries. Check permissions or retry with --allow-skipped.')
    with closing(connect(path)) as db:
        if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
            raise ValueError('New index integrity check failed.')
        if db.execute('PRAGMA foreign_key_check').fetchone() is not None:
            raise ValueError('New index foreign key check failed.')
        if db.execute('SELECT count(*) FROM scans').fetchone()[0] != 1 or not scan[4]:
            raise ValueError('New index is not a finalized single snapshot.')
        if db.execute("SELECT 1 FROM entries WHERE traversal='pending' OR (parent_id IS NULL AND traversal IN ('unreadable','leaf')) LIMIT 1").fetchone():
            raise ValueError('New index has incomplete or unreadable roots.')
        errors = db.execute('SELECT count(*) FROM errors').fetchone()[0]
    return scan[2], errors


def fsync_file(path):
    with open(path, 'rb') as f:
        os.fsync(f.fileno())


def replace_index(path, max_db_mib=4096, allow_skipped=False, rotate_backup=False):
    path = Path(path).expanduser().absolute()
    # Resolve only the parent. Never resolve a symlink in the target itself.
    path = path.parent.resolve(strict=True) / path.name
    previous = path.with_name(path.name + '.previous')
    lock = path.with_name(path.name + '.rescan.lock')
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        lock_info = os.fstat(fd)
        if (not stat.S_ISREG(lock_info.st_mode) or lock_info.st_uid != os.getuid()
                or lock_info.st_mode & 0o077 or lock_info.st_nlink != 1):
            raise ValueError('Unexpected rescan lock file.')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        original = private_file(path)
        old_scan, roots = snapshot(path)
        prior_backup = None
        if os.path.lexists(previous):
            if not rotate_backup:
                raise ValueError('Rollback index already exists. Use --rotate-backup to replace that one backup.')
            prior_backup = private_file(previous)
            previous_scan, previous_roots = snapshot(previous)
            if set(roots) != set(previous_roots) or previous_scan[0] != old_scan[0] - 1:
                raise ValueError('Existing rollback index is not the previous snapshot.')
        free = os.statvfs(path.parent)
        if free.f_bavail * free.f_frsize < (max_db_mib + 2048) * 1024**2:
            raise ValueError('Not enough free space for a bounded replacement and safety reserve.')
        with tempfile.TemporaryDirectory(prefix='.disk-rescan-', dir=path.parent) as work:
            work = Path(work)
            candidate = work / 'index'
            cmd = [sys.executable, str(Path(__file__).with_name('scanner.py')),
                   '--db', str(candidate), '--max-db-mib', str(max_db_mib),
                   '--scan-id', str(old_scan[0] + 1)]
            for root in roots:
                cmd.extend(['--root', root])
            for excluded in (path, previous, lock, work):
                cmd.extend(['--exclude-index', str(excluded)])
            # Avoid printing file paths from scanner failure messages.
            subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            status, errors = validate_candidate(candidate, roots, allow_skipped)
            private_file(candidate)
            fsync_file(candidate)
            current = private_file(path)
            if signature(current) != signature(original):
                raise ValueError('Original index changed during rescan. Nothing promoted.')
            backup = work / 'rollback'
            os.link(path, backup, follow_symlinks=False)
            if os.path.lexists(previous):
                if prior_backup is None or signature(private_file(previous)) != signature(prior_backup):
                    raise ValueError('Rollback file changed during scanning.')
                os.replace(backup, previous)
            else:
                if prior_backup is not None:
                    raise ValueError('Rollback file disappeared during scanning.')
                # Link without overwriting an unexpected new file.
                os.link(backup, previous, follow_symlinks=False)
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
                os.replace(candidate, path)
                try:
                    os.fsync(directory)
                except OSError as exc:
                    raise ValueError('Index was replaced and rollback retained, but filesystem sync failed. Verify before reopening.') from exc
            finally:
                os.close(directory)
            return status, errors
    finally:
        os.close(fd)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--db', required=True, help='Existing private full-scan index.')
    p.add_argument('--max-db-mib', type=int, default=4096)
    p.add_argument('--replace', action='store_true', required=True,
                   help='Explicitly authorize replacing the index after validation.')
    p.add_argument('--allow-skipped', action='store_true',
                   help='Allow a completed scan with skipped paths, but not missing/unreadable roots.')
    p.add_argument('--rotate-backup', action='store_true',
                   help='Replace the previous rollback index with the current index.')
    args = p.parse_args()
    if args.max_db_mib < 1:
        p.error('--max-db-mib must be positive')
    try:
        status, errors = replace_index(args.db, args.max_db_mib, args.allow_skipped, args.rotate_backup)
    except subprocess.CalledProcessError:
        p.exit(1, 'Scan failed or was interrupted; original index preserved. Check permissions and space.\n')
    except (OSError, sqlite3.Error, ValueError) as e:
        p.exit(1, f'Rescan could not complete: {e}\n')
    except KeyboardInterrupt:
        p.exit(130, 'Rescan interrupted; check the index and rollback before retrying.\n')
    print(f'Rescan promoted: {status}; {errors} recorded errors. One rollback index retained.')
    print('New snapshot: review decisions from the old snapshot will not be reused.')


if __name__ == '__main__':
    main()
