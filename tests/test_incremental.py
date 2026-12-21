import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stderr
from io import StringIO
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import scanner
import web


class Refresh(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name, 'tree')
        self.root.mkdir()
        self.db = Path(tmp.name, 'inventory')
        self.file = self.root / 'item'
        self.file.write_bytes(b'abc')
        self.args = ['scan', '--db', str(self.db), '--root', str(self.root),
                     '--max-db-mib', '1', '--incremental']

    def run_scan(self, result=0):
        with patch.object(sys, 'argv', self.args), patch.object(scanner, 'mounts', return_value=[]), redirect_stderr(StringIO()):
            self.assertEqual(scanner.main(), result)

    def inventory(self):
        with closing(web.connect(self.db)) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])
            self.assertEqual(db.execute('SELECT count(*) FROM scans').fetchone()[0], 1)
            self.assertEqual(web.load(db)['scan']['status'], 'complete')
            self.assertEqual(db.execute('SELECT tree_bytes FROM entries WHERE parent_id IS NULL').fetchone()[0],
                             db.execute('SELECT sum(accounted_bytes) FROM entries').fetchone()[0])
            return {Path(r['path']).name: tuple(r) for r in db.execute('SELECT * FROM entries')}

    def test_unchanged_pass_does_not_write_entries(self):
        self.run_scan()
        with closing(sqlite3.connect(self.db)) as db:
            for event in ('INSERT', 'UPDATE', 'DELETE'):
                db.execute(f"""CREATE TRIGGER forbid_{event} BEFORE {event} ON entries
                               BEGIN SELECT RAISE(ABORT, 'unexpected write'); END""")
        self.run_scan()

    def test_reuse_and_changes(self):
        self.run_scan()
        initial = self.inventory()
        self.run_scan()
        self.assertEqual(self.inventory(), initial)
        self.file.write_bytes(b'x' * 8192)
        (self.root / 'sub').mkdir()
        self.run_scan()
        changed = self.inventory()
        self.assertNotEqual(changed['item'][0], initial['item'][0])
        self.assertEqual(changed['tree'][0], initial['tree'][0])
        self.file.rename(self.root / 'moved')
        os.link(self.root / 'moved', self.root / 'linked')
        self.run_scan()
        after = self.inventory()
        self.assertNotIn('item', after)
        self.assertEqual(after['linked'][14]+after['moved'][14], after['moved'][13])
        self.assertTrue((self.root / 'moved').is_file())

    def test_interruption_and_retry(self):
        self.run_scan()
        initial = self.inventory()
        self.file.write_bytes(b'changed')
        real = scanner.refresh_entry

        def interrupt(db, values):
            row = real(db, values)
            if values[4] == 'file':
                raise KeyboardInterrupt
            return row

        with patch.object(scanner, 'refresh_entry', interrupt):
            self.run_scan(1)
        self.assertEqual(initial, self.inventory())
        with patch.object(scanner.os, 'scandir', side_effect=PermissionError):
            self.run_scan(1)
        self.assertEqual(initial, self.inventory())
        self.run_scan()
        self.assertNotEqual(initial, self.inventory())

    def test_cap_rolls_back(self):
        self.run_scan()
        initial = self.inventory()
        for n in range(2200):
            (self.root / (str(n) + 'a'*150)).touch()
        self.run_scan(1)
        self.assertEqual(self.inventory(), initial)

    def test_mode_and_root_guards(self):
        self.run_scan()
        initial = self.inventory()
        self.args.remove('--incremental')
        with self.assertRaises(SystemExit):
            self.run_scan()
        self.args.append('--incremental')
        other = self.root.parent / 'other'
        other.mkdir()
        self.args[4] = str(other)
        with self.assertRaises(SystemExit):
            self.run_scan()
        self.assertEqual(initial, self.inventory())

    def test_refuse_legacy(self):
        self.args.remove('--incremental')
        self.run_scan()
        initial = self.inventory()
        self.args.append('--incremental')
        with self.assertRaises(SystemExit):
            self.run_scan()
        self.assertEqual(initial, self.inventory())
