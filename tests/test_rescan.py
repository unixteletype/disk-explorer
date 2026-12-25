import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import rescan


class Rescan(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tree = Path(tmp.name, 'tree')
        self.tree.mkdir()
        self.db = self.tree / 'index.sqlite3'
        self.file = self.tree / 'item'
        self.file.write_bytes(b'first')
        self.run_scan(self.db)
        identity = patch.object(rescan.host_identity, "configured_mac_name", return_value=rescan.host_identity.configured_mac_name())
        identity.start()
        self.addCleanup(identity.stop)
        self.before = self.db.read_bytes()

    def run_scan(self, db):
        subprocess.run([sys.executable, str(Path(rescan.__file__).with_name('scanner.py')),
                        '--db', str(db), '--root', str(self.tree)], check=True,
                       capture_output=True)

    def refresh(self, **kwargs):
        return rescan.replace_index(self.db, max_db_mib=16, **kwargs)

    def names(self, db):
        with closing(sqlite3.connect(db)) as c:
            return {Path(row[0]).name for row in c.execute('SELECT path FROM entries')}

    def test_replaces_one_snapshot_and_keeps_one_backup(self):
        self.file.unlink()
        (self.tree / 'new').touch()
        self.refresh()
        self.assertEqual(self.names(self.db), {'tree', 'new'})
        previous = self.db.with_name(self.db.name + '.previous')
        self.assertEqual(previous.read_bytes(), self.before)
        new_bytes = self.db.read_bytes()
        (self.tree / 'again').touch()
        with self.assertRaises(ValueError):
            self.refresh()
        self.refresh(rotate_backup=True)
        self.assertEqual(previous.read_bytes(), new_bytes)
        self.assertEqual(self.names(self.db), {'tree', 'new', 'again'})
        self.assertEqual({p.name for p in self.tree.iterdir()},
                         {'new', 'again', self.db.name, previous.name, self.db.name + '.rescan.lock'})
        self.assertEqual(self.db.stat().st_mode & 0o777, 0o600)

    def test_failed_scan_and_validation_preserve_original(self):
        with patch.object(rescan.subprocess, 'run', side_effect=subprocess.CalledProcessError(1, [])):
            with self.assertRaises(subprocess.CalledProcessError):
                self.refresh()
        self.assertEqual(self.db.read_bytes(), self.before)
        with patch.object(rescan, 'validate_candidate', side_effect=ValueError('broken')):
            with self.assertRaises(ValueError):
                self.refresh()
        self.assertEqual(self.db.read_bytes(), self.before)
        self.assertFalse(self.db.with_name(self.db.name + '.previous').exists())

    def test_unrelated_backup_is_never_overwritten(self):
        previous = self.db.with_name(self.db.name + '.previous')
        previous.touch(mode=0o600)
        previous.write_bytes(b'unrelated')
        with self.assertRaises((ValueError, sqlite3.Error)):
            self.refresh(rotate_backup=True)
        self.assertEqual(previous.read_bytes(), b'unrelated')
        self.assertEqual(self.db.read_bytes(), self.before)

    def test_candidate_missing_root_never_promoted(self):
        real = subprocess.run
        def scan_then_remove_root(cmd, **kwargs):
            result = real(cmd, **kwargs)
            with closing(sqlite3.connect(cmd[cmd.index('--db') + 1])) as db:
                db.execute("UPDATE entries SET traversal='unreadable' WHERE parent_id IS NULL")
                db.commit()
            return result
        with patch.object(rescan.subprocess, 'run', side_effect=scan_then_remove_root):
            with self.assertRaises(ValueError):
                self.refresh(allow_skipped=True)
        self.assertEqual(self.db.read_bytes(), self.before)

    def test_sidecars_refused(self):
        self.db.with_name(self.db.name + '-wal').touch()
        with self.assertRaises(ValueError):
            self.refresh()
        self.assertEqual(self.db.read_bytes(), self.before)

    def test_partial_scan_requires_opt_in(self):
        real = subprocess.run
        def scan_then_mark_skipped(cmd, **kwargs):
            result = real(cmd, **kwargs)
            with closing(sqlite3.connect(cmd[cmd.index('--db') + 1])) as db:
                db.execute("UPDATE scans SET status='complete_with_errors'")
                db.commit()
            return result
        with patch.object(rescan.subprocess, 'run', side_effect=scan_then_mark_skipped):
            with self.assertRaises(ValueError):
                self.refresh()
            self.assertEqual(self.db.read_bytes(), self.before)
            self.refresh(allow_skipped=True)
        self.assertNotEqual(self.db.read_bytes(), self.before)
