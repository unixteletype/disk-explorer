"""Desktop actions on the current Review selection."""
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import threading

PERSONAL = {'Downloads', 'Movies', 'Desktop', 'Documents', 'Music', 'Pictures', 'Videos'}
busy = threading.Lock()


class ProtectedFile(ValueError):
    pass


class ChangedFile(ValueError):
    pass


def personal_path(raw, inspect=False):
    path = Path(raw)
    home = Path.home()
    if sys.platform == 'darwin' and path.is_relative_to('/System/Volumes/Data/Users'):
        path = Path('/') / path.relative_to('/System/Volumes/Data')
    if path.is_relative_to('/nix/store') or path.is_relative_to('/System'):
        raise ValueError
    parts = path.relative_to(home).parts
    if len(parts) < 2 or parts[0] not in PERSONAL:
        raise ValueError
    git_pack = tuple(parts[-4:-1]) == ('.git', 'objects', 'pack') and parts[-1].endswith('.pack')
    if '.git' in parts and not (inspect and git_pack):
        raise ProtectedFile('Git-managed storage; manage the repository rather than individual objects')
    if any(not p.isprintable() or (p.startswith('.') and not (inspect and git_pack and p == '.git')) for p in parts):
        raise ValueError
    if any(p.lower().endswith(('.app', '.bundle', '.framework', '.photoslibrary')) for p in parts[:-1]):
        raise ValueError
    return path


def checked(row, database):
    return verified(row, database, inspect=False)


def reveal_checked(row, database):
    return verified(row, database, inspect=True)


def verified(row, database, inspect):
    try:
        path = personal_path(row['path'], inspect=inspect)
    except ProtectedFile:
        raise
    except ValueError as exc:
        raise ProtectedFile('Protected file or location') from exc
    if os.fsencode(row['path']) != row['path_bytes'] or path.resolve(strict=True) != path:
        raise ProtectedFile
    db = Path(database).expanduser().resolve()
    if path == db or str(path).startswith(str(db) + '-'):
        raise ProtectedFile
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
        raise ProtectedFile
    if info.st_nlink != 1 and not inspect:
        raise ProtectedFile(f'Hard-linked file ({info.st_nlink} links); removing one link will not free its storage')
    if info.st_dev != Path.home().stat().st_dev:
        raise ProtectedFile
    # A Mac can remount the home volume with a different device number.
    if str(info.st_dev) != row['device']:
        if sys.platform != 'darwin' or not hasattr(info, 'st_birthtime'):
            raise ChangedFile
        birth = getattr(info, 'st_birthtime_ns', int(info.st_birthtime * 1e9))
        if row['birthtime_ns'] != birth:
            raise ChangedFile
    if (str(info.st_ino), info.st_size, info.st_mtime_ns, info.st_ctime_ns) != (
        row['inode'], row['logical_bytes'], row['mtime_ns'], row['ctime_ns']
    ):
        raise ChangedFile
    return path


def run(command, text=None, timeout=30):
    return subprocess.run(command, input=text, text=True, check=True, timeout=timeout,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout.strip()


def mac(script, value):
    # Pass data as JSON on stdin. Keep private names out of command arguments.
    source = 'const value = ' + json.dumps(value) + ';\n' + script
    return run(['/usr/bin/osascript', '-l', 'JavaScript', '-'], source, 180)


def confirm(paths):
    count = len(paths)
    noun = 'file' if count == 1 else 'files'
    message = f'Move {count} {noun} to Trash?\n\n' + '\n'.join(map(str, paths))
    if len(message) > 1500:
        raise ValueError
    if sys.platform == 'darwin':
        return mac("""
            const app = Application.currentApplication()
            app.includeStandardAdditions = true
            app.displayDialog(value, {withTitle:'Disk Explorer', buttons:['Cancel','Move to Trash'],
                defaultButton:'Cancel', givingUpAfter:120}).buttonReturned
        """, message) == 'Move to Trash'
    return run([sys.executable, '-c', """
import sys, tkinter.messagebox as dialog
print(dialog.askyesno('Disk Explorer', sys.stdin.read(), default='no'))
"""], message, 180) == 'True'


def trash(path):
    if sys.platform == 'darwin':
        mac("""
            ObjC.import('Foundation')
            const url = $.NSURL.fileURLWithPath(value)
            if (!$.NSFileManager.defaultManager.trashItemAtURLResultingItemURLError(url, null, null))
                throw Error('Trash unavailable')
        """, str(path))
    else:
        run(['gio', 'trash', '--', str(path)])


def perform(action, rows, database):
    if action == 'reveal' and len(rows) == 1 and sys.platform == 'darwin':
        path = reveal_checked(rows[0], database)
        mac("""
            ObjC.import('AppKit')
            const urls = [$.NSURL.fileURLWithPath(value)]
            $.NSWorkspace.sharedWorkspace.activateFileViewerSelectingURLs(urls)
        """, str(path))
        return []
    paths = [checked(row, database) for row in rows]
    if action != 'trash' or not paths or len(set(paths)) != len(paths):
        raise ValueError
    if not confirm(paths):
        return []
    # Reject the batch if anything changed while the dialog was open.
    for row in rows:
        checked(row, database)
    moved = []
    for row in rows:
        try:
            trash(checked(row, database))
        except (OSError, ValueError, subprocess.SubprocessError):
            break
        moved.append(row['id'])
    return moved
