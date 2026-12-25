#!/usr/bin/env python3
"""Read-only filesystem metadata index for macOS and Linux (stdlib only)."""
import argparse
import os
import platform
import sqlite3
import stat
import subprocess
import sys
import time
import host_identity

SCHEMA = '''
CREATE TABLE IF NOT EXISTS scans (
 id INTEGER PRIMARY KEY, started_at INTEGER NOT NULL, finished_at INTEGER,
 host TEXT NOT NULL, status TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS volumes (
 scan_id INTEGER NOT NULL REFERENCES scans(id), mount TEXT NOT NULL,
 source TEXT NOT NULL, total_bytes INTEGER, used_bytes INTEGER, free_bytes INTEGER,
 PRIMARY KEY (scan_id, mount)
);
CREATE TABLE IF NOT EXISTS entries (
 id INTEGER PRIMARY KEY {sequence}, scan_id INTEGER NOT NULL REFERENCES scans(id),
 parent_id INTEGER REFERENCES entries(id), path TEXT NOT NULL,
 path_bytes BLOB NOT NULL, kind TEXT NOT NULL, device TEXT NOT NULL,
 inode TEXT NOT NULL, mode INTEGER NOT NULL, uid INTEGER NOT NULL, gid INTEGER NOT NULL,
 nlink INTEGER NOT NULL, logical_bytes INTEGER NOT NULL,
 allocated_bytes INTEGER NOT NULL, accounted_bytes INTEGER NOT NULL,
 tree_bytes INTEGER, mtime_ns INTEGER NOT NULL, ctime_ns INTEGER NOT NULL,
 birthtime_ns INTEGER, traversal TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS entries_scan_kind_size ON entries(scan_id, kind, accounted_bytes DESC);
CREATE INDEX IF NOT EXISTS entries_scan_tree ON entries(scan_id, tree_bytes DESC);
CREATE INDEX IF NOT EXISTS entries_parent ON entries(parent_id);
CREATE TABLE IF NOT EXISTS errors (
 scan_id INTEGER NOT NULL REFERENCES scans(id), path TEXT NOT NULL, message TEXT NOT NULL
);
'''


def display(path):
    return os.fsencode(path).decode('utf-8', 'backslashreplace')


def mounts():
    p = subprocess.run(['df', '-kP', '-a'], capture_output=True, text=True,
                       errors='surrogateescape', check=True)
    result = []
    for line in p.stdout.splitlines()[1:]:
        fields = line.split(None, 5)
        if len(fields) != 6:
            continue
        source, total, used, free, _, mount = fields
        try:
            result.append((os.path.normpath(mount), source, int(total)*1024,
                           int(used)*1024, int(free)*1024))
        except ValueError:
            continue
    return result


def kind_of(mode):
    for test, name in [(stat.S_ISDIR, 'directory'), (stat.S_ISREG, 'file'),
                       (stat.S_ISLNK, 'symlink'), (stat.S_ISSOCK, 'socket'),
                       (stat.S_ISFIFO, 'fifo'), (stat.S_ISCHR, 'char'),
                       (stat.S_ISBLK, 'block')]:
        if test(mode):
            return name
    return 'other'


REFRESH_ID = 0x44584531  # DXE1, dedicated incremental index.
COLUMNS = ('scan_id,parent_id,path,path_bytes,kind,device,inode,mode,uid,gid,nlink,'
           'logical_bytes,allocated_bytes,accounted_bytes,tree_bytes,mtime_ns,ctime_ns,birthtime_ns,traversal')
PARAMS = ','.join('?' for _ in COLUMNS.split(','))
INSERT = f'INSERT INTO entries ({COLUMNS}) VALUES ({PARAMS})'


def begin_refresh(db, root):
    # Dedicated inventories have one stable scan and never recycle review IDs.
    db.execute('BEGIN IMMEDIATE')
    db.execute('CREATE TEMP TABLE visited(id INTEGER PRIMARY KEY)')
    previous = db.execute('SELECT id,host FROM scans').fetchone()
    if previous:
        scan, host = previous
        if db.execute('SELECT count(*) FROM scans').fetchone()[0] != 1:
            raise OSError('Expected one incremental scan.')
        saved = db.execute('SELECT path_bytes,device,inode FROM entries WHERE parent_id IS NULL').fetchone()
        info = os.stat(root)
        if not host_identity.matches(host) or saved != (os.fsencode(root), str(info.st_dev), str(info.st_ino)):
            raise OSError('Root identity changed. Use a separate incremental index.')
        db.execute('DELETE FROM volumes WHERE scan_id=?', (scan,))
        return scan
    return db.execute('INSERT INTO scans(started_at,host,status) VALUES (?,?,?)',
                      (int(time.time()), host_identity.recorded_name(), 'running')).lastrowid


def refresh_entry(db, values):
    old = db.execute(f'SELECT id,{COLUMNS} FROM entries WHERE path_bytes=?',
                     (values[3],)).fetchone()
    if old:
        row, prior = old[0], old[1:]
        if values[-1] == 'pending' and prior[-1] == 'scanned':
            # Keep the previous total until the directory is finalized.
            values = values[:14] + (prior[14],) + values[15:-1] + ('scanned',)
        if values != prior:
            # Changed files must never inherit an earlier review decision.
            if prior[4] == 'file':
                db.execute('DELETE FROM entries WHERE id=?', (row,))
                row = db.execute(INSERT, values).lastrowid
            else:
                db.execute(f'UPDATE entries SET ({COLUMNS})=({PARAMS}) WHERE id=?',
                           (*values, row))
    else:
        row = db.execute(INSERT, values).lastrowid
    db.execute('INSERT INTO visited VALUES (?)', (row,))
    return row


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--db', help='Index file (default ~/disk-index.sqlite3)')
    p.add_argument('--incremental', action='store_true',
                   help='Atomically refresh a dedicated index for one explicit root')
    p.add_argument('--root', action='append', help='Scan only this tree; repeatable.')
    p.add_argument('--exclude-index', action='append', default=[], help=argparse.SUPPRESS)
    p.add_argument('--scan-id', type=int, help=argparse.SUPPRESS)
    p.add_argument('--max-db-mib', type=int, default=4096,
                   help='Maximum SQLite main database size in MiB (default 4096).')
    p.add_argument('--all-mounts', action='store_true',
                   help='Also scan mounted device filesystems including disk images.')
    args = p.parse_args()
    if args.scan_id is not None and (args.scan_id <= 0 or args.incremental):
        p.error('Scan ID requires a positive integer and full mode.')
    if args.max_db_mib < 1:
        p.error('--max-db-mib must be positive')
    if args.incremental and (not args.db or len(args.root or []) != 1 or args.all_mounts):
        p.error('--incremental requires --db and exactly one --root without --all-mounts')
    dbpath = os.path.realpath(os.path.expanduser(args.db or '~/disk-index.sqlite3'))
    if args.incremental:
        root = os.path.realpath(os.path.expanduser(args.root[0]))
        if not os.path.isdir(root) or os.path.commonpath([root, dbpath]) == root:
            p.error('Choose an existing directory and an index outside that tree')
        args.root = [root]
        root_info = os.stat(root)
    os.makedirs(os.path.dirname(dbpath), exist_ok=True)
    # Create a private file without changing permissions of an existing database.
    fd = os.open(dbpath, os.O_CREAT | os.O_RDWR, 0o600)
    os.close(fd)
    db = sqlite3.connect(dbpath, timeout=30)
    free = os.statvfs(os.path.dirname(dbpath))
    available = free.f_bavail * free.f_frsize
    if available < 2 * 1024**3:
        db.close()
        sys.exit('Less than 2 GiB available on database filesystem; refusing to scan.')
    db.execute('PRAGMA foreign_keys=ON')
    initialized = db.execute('SELECT 1 FROM sqlite_master LIMIT 1').fetchone()
    incremental = db.execute("PRAGMA application_id").fetchone()[0] == REFRESH_ID
    if initialized and incremental != args.incremental:
        db.close()
        p.error('Index mode mismatch. Choose a separate database for incremental scans.')
    db.execute('PRAGMA journal_mode=DELETE')
    page_size = db.execute('PRAGMA page_size').fetchone()[0]
    limit = args.max_db_mib * 1024 * 1024 // page_size
    if db.execute('PRAGMA page_count').fetchone()[0] > limit:
        sys.exit('Existing database exceeds --max-db-mib; increase limit or choose a new database.')
    db.execute(f'PRAGMA max_page_count={limit}')
    if args.incremental:
        if not initialized:
            db.executescript(f'BEGIN IMMEDIATE; PRAGMA application_id={REFRESH_ID};' + SCHEMA.format(sequence='AUTOINCREMENT') +
                             'CREATE UNIQUE INDEX refresh_path ON entries(path_bytes); COMMIT;')
        try:
            scan = begin_refresh(db, root)
        except (OSError, sqlite3.Error) as exc:
            db.close()
            p.error(str(exc))
    else:
        if args.scan_id is not None and initialized:
            db.close()
            p.error('Explicit scan ID requires an empty database.')
        db.executescript(SCHEMA.format(sequence=""))
        scan = db.execute('INSERT INTO scans(id, started_at, host, status) VALUES (?, ?, ?, ?)',
                          (args.scan_id, int(time.time()), host_identity.recorded_name(), 'running')).lastrowid
        db.commit()
    count = errors = 0
    seen_dirs = set()
    seen_links = set()
    excluded = {dbpath, *(dbpath + s for s in ('-journal', '-wal', '-shm'))}
    excluded.update(os.path.realpath(os.path.expanduser(p)) for p in args.exclude_index)
    excluded_inodes = set()
    for path in excluded:
        try:
            s = os.lstat(path)
            excluded_inodes.add((s.st_dev, s.st_ino))
        except OSError:
            pass

    def log_error(path, exc):
        nonlocal errors
        if args.incremental:
            raise OSError('Incomplete traversal. Previous inventory retained.') from exc
        errors += 1
        db.execute('INSERT INTO errors VALUES (?, ?, ?)', (scan, display(path), str(exc).encode('utf-8', 'backslashreplace').decode('utf-8')))

    def progress():
        if count % 2000 == 0:
            if not args.incremental:
                db.commit()
            fs = os.statvfs(os.path.dirname(dbpath))
            if fs.f_bavail * fs.f_frsize < 2 * 1024**3:
                raise OSError('Less than 2 GiB available on database filesystem; stopping scan.')
        if count % 50000 == 0:
            print(f'{count:,} entries indexed; {errors:,} errors', file=sys.stderr)

    status = 'complete'
    failure = None
    stack = []
    try:
        try:
            vols = mounts()
        except (OSError, subprocess.CalledProcessError) as exc:
            log_error('/', exc)
            vols = []
        for mount, source, total, used, free in vols:
            db.execute('INSERT OR REPLACE INTO volumes VALUES (?, ?, ?, ?, ?, ?)',
                       (scan, display(mount), display(source), total, used, free))
        boundaries = {m[0] for m in vols}
        device_mounts = [m[0] for m in vols if m[1].startswith('/dev/')]
        if args.root:
            selected = args.root
        elif platform.system() == 'Darwin' and os.path.isdir('/System/Volumes/Data'):
            # Scan the writable volume first, not simulator/OS disk images.
            selected = ['/System/Volumes/Data']
            if '/nix' in device_mounts:
                selected.append('/nix')
            selected.append('/')
            if args.all_mounts:
                selected.extend(device_mounts)
        else:
            selected = ['/', *device_mounts]
        # Keep user-specified and default priority rather than sorting by depth.
        roots = list(dict.fromkeys(os.path.realpath(os.path.expanduser(r)) for r in selected))
        print('Scan roots: ' + ', '.join(map(display, roots)), file=sys.stderr)
        skipped = sorted(set(device_mounts) - set(selected))
        if skipped:
            print('Other device mounts not scanned separately: ' + ', '.join(map(display, skipped)), file=sys.stderr)
        rootset = set(roots)
        skip_mounts = boundaries | {os.path.realpath(m) for m in boundaries} | rootset
        if not args.incremental:
            db.commit()

        def enter(path, parent, root, root_dev):
            nonlocal count
            if path in excluded or (path != root and path in skip_mounts):
                return 0
            try:
                s = os.lstat(path)
            except OSError as exc:
                log_error(path, exc)
                return 0
            key = (s.st_dev, s.st_ino)
            if s.st_dev != root_dev or key in excluded_inodes:
                return 0
            kind = kind_of(s.st_mode)
            allocated = getattr(s, 'st_blocks', 0) * 512
            accounted = allocated
            traversal = 'leaf'
            if kind == 'directory':
                if key in seen_dirs:
                    traversal = 'alias'
                    accounted = 0
                else:
                    seen_dirs.add(key)
                    traversal = 'pending'
            elif s.st_nlink > 1:
                if key in seen_links:
                    accounted = 0
                else:
                    seen_links.add(key)
            birth = getattr(s, 'st_birthtime_ns', None)
            if birth is None and hasattr(s, 'st_birthtime'):
                birth = int(s.st_birthtime * 1e9)
            values = (scan, parent, display(path), os.fsencode(path), kind, str(s.st_dev), str(s.st_ino),
               s.st_mode, s.st_uid, s.st_gid, s.st_nlink, s.st_size, allocated, accounted,
               None if traversal == 'pending' else accounted, s.st_mtime_ns, s.st_ctime_ns, birth, traversal)
            row = refresh_entry(db, values) if args.incremental else db.execute(INSERT, values).lastrowid
            count += 1
            progress()
            if traversal != 'pending':
                return accounted
            try:
                it = os.scandir(path)
            except OSError as exc:
                log_error(path, exc)
                db.execute('UPDATE entries SET tree_bytes=?, traversal=? WHERE id=?',
                           (accounted, 'unreadable', row))
                if stack:
                    stack[-1][4] = 'partial'
                return accounted
            stack.append([path, row, it, accounted, 'scanned'])
            return 0

        for root in roots:
            print(f'Indexing {display(root)}', file=sys.stderr)
            try:
                root_dev = os.lstat(root).st_dev
            except OSError as exc:
                log_error(root, exc)
                continue
            enter(root, None, root, root_dev)
            while stack:
                frame = stack[-1]
                try:
                    child = next(frame[2])
                except StopIteration:
                    child = None
                except OSError as exc:
                    log_error(frame[0], exc)
                    frame[4] = 'partial'
                    child = None
                if child is None:
                    frame[2].close()
                    stack.pop()
                    db.execute('UPDATE entries SET tree_bytes=?, traversal=? WHERE id=? '
                               'AND (tree_bytes IS NOT ? OR traversal IS NOT ?)',
                               (frame[3], frame[4], frame[1], frame[3], frame[4]))
                    if stack:
                        stack[-1][3] += frame[3]
                        if frame[4] == 'partial':
                            stack[-1][4] = 'partial'
                else:
                    frame[3] += enter(child.path, frame[1], root, root_dev)
        if args.incremental:
            if not os.path.samestat(root_info, os.stat(root)) or not count:
                raise OSError('Root changed during refresh.')
            db.execute('DELETE FROM entries WHERE id NOT IN (SELECT id FROM visited)')
            db.execute('UPDATE scans SET status=?, finished_at=? WHERE id=?',
                       ('complete', int(time.time()), scan))
            db.commit()
        if errors:
            status = 'complete_with_errors'
    except (KeyboardInterrupt, sqlite3.Error, OSError) as exc:
        status = 'interrupted' if isinstance(exc, KeyboardInterrupt) else 'failed'
        failure = str(exc) or status
        db.rollback()
    finally:
        for frame in stack:
            frame[2].close()
        if not args.incremental:
            try:
                if failure:
                    try:
                        log_error(dbpath, failure)
                    except sqlite3.Error:
                        pass
                db.execute('UPDATE scans SET status=?, finished_at=? WHERE id=?',
                           (status, int(time.time()), scan))
                db.commit()
            except sqlite3.Error as exc:
                print(f'Could not finalize scan: {exc}', file=sys.stderr)
                status = 'failed'
        db.close()
    print(f'{status}: scan {scan}, {count:,} entries visited, {errors:,} errors; {dbpath}', file=sys.stderr)
    if failure:
        print(failure, file=sys.stderr)
    return 0 if status.startswith('complete') else 1


if __name__ == '__main__':
    sys.exit(main())
