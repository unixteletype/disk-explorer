from contextlib import closing
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from reconcile import locked


class EventRefresh(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / 'root'
        self.folder = self.root / 'leaf'
        self.folder.mkdir(parents=True)
        self.a = self.folder / 'a'
        self.b = self.folder / 'b'
        self.a.write_bytes(b'a'*8192)
        self.b.write_bytes(b'b'*4096)
        self.other = self.root / 'other'
        self.other.write_bytes(b'c'*4096)
        self.db = self.base / 'index.sqlite3'
        self.scan(self.db)
        with closing(sqlite3.connect(self.db)) as db:
            self.folder_id = db.execute('SELECT id FROM entries WHERE path=?',(str(self.folder),)).fetchone()[0]
            self.before = dict(db.execute('SELECT path,id FROM entries'))

    def scan(self, db):
        subprocess.run([sys.executable, str(ROOT/'src/scanner.py'), '--root', str(self.root), '--db', str(db), '--max-db-mib', '16'], check=True, capture_output=True)

    def refresh(self, limit=4096):
        from event_refresh import refresh_leaf
        with locked(self.db) as db:
            return refresh_leaf(db, self.folder_id, limit=limit)

    def totals(self, path):
        with closing(sqlite3.connect(path)) as db:
            return db.execute('SELECT path,kind,logical_bytes,allocated_bytes,accounted_bytes,tree_bytes FROM entries ORDER BY path').fetchall()

    def test_external_changes_match_reference(self):
        self.a.rename(self.folder/'renamed')
        self.b.write_bytes(b'new'*8192)
        (self.folder/'new').write_bytes(b'n'*4096)
        self.assertTrue(self.refresh())
        fresh = self.base/'reference.sqlite3'
        self.scan(fresh)
        self.assertEqual(self.totals(self.db), self.totals(fresh))
        with closing(sqlite3.connect(self.db)) as db:
            ids = dict(db.execute('SELECT path,id FROM entries'))
            self.assertEqual(ids[str(self.other)],self.before[str(self.other)])
            self.assertEqual(ids[str(self.folder)],self.folder_id)
            self.assertNotEqual(ids[str(self.b)],self.before[str(self.b)])
            self.assertNotEqual(ids[str(self.folder/'renamed')],self.before[str(self.a)])
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],'ok')
        self.assertTrue(self.refresh())
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(dict(db.execute('SELECT path,id FROM entries')),ids)

    def test_link_and_directory_changes_stay_stale(self):
        old = self.totals(self.db)
        (self.folder/'newdir').mkdir()
        self.assertFalse(self.refresh())
        self.assertEqual(self.totals(self.db),old)
        (self.folder/'newdir').rmdir()
        os.link(self.a,self.folder/'link')
        self.assertFalse(self.refresh())
        self.assertEqual(self.totals(self.db),old)

    def test_permission_or_budget_failure_preserves_index(self):
        old=self.totals(self.db)
        self.assertFalse(self.refresh(limit=1))
        self.assertEqual(self.totals(self.db),old)
        with patch('event_refresh.os.scandir',side_effect=PermissionError):
            self.assertFalse(self.refresh())
        self.assertEqual(self.totals(self.db),old)
        from event_refresh import stale_count
        with locked(self.db) as db:
            self.assertEqual(stale_count(db),1)
        self.assertTrue(self.refresh())
        with locked(self.db) as db:
            self.assertEqual(stale_count(db),0)

    def test_replaced_parent_and_gap_preserve_inventory(self):
        from event_refresh import mark_gap, stale_count
        old=self.totals(self.db)
        self.folder.rename(self.root/'moved')
        self.folder.mkdir()
        self.assertFalse(self.refresh())
        self.assertEqual(self.totals(self.db),old)
        with locked(self.db) as db:
            mark_gap(db)
            self.assertGreaterEqual(stale_count(db),1)
        self.assertFalse(self.refresh())
        self.assertEqual(self.totals(self.db),old)

    def test_watch_session_updates_external_change_and_marks_offline(self):
        import threading
        from event_watch import watch_session
        from event_refresh import stale_count
        ready = threading.Event()
        def change():
            if ready.wait(3):
                self.a.rename(self.folder/'external-rename')
        worker = threading.Thread(target=change)
        worker.start()
        try:
            self.assertTrue(watch_session(self.db,self.folder_id,seconds=1.5,on_ready=ready.set))
        finally:
            worker.join()
        with locked(self.db) as db:
            self.assertIsNone(db.execute('SELECT id FROM entries WHERE path=?',(str(self.a),)).fetchone())
            self.assertIsNotNone(db.execute('SELECT id FROM entries WHERE path=?',(str(self.folder/'external-rename'),)).fetchone())
            self.assertEqual(stale_count(db),1)
