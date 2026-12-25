from contextlib import closing
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
import web


class TrashReconciliation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.folder = self.home / 'Downloads'
        self.folder.mkdir()
        self.file = self.folder / 'file'
        self.file.write_bytes(b'x' * 8192)
        self.other = self.folder / 'keep'
        self.other.write_bytes(b'y' * 4096)
        self.db = self.home / 'inventory.sqlite3'
        self.env = patch.dict(os.environ, HOME=str(self.home))
        self.env.start()
        self.addCleanup(self.env.stop)
        subprocess.run([sys.executable, str(ROOT / 'src/scanner.py'), '--root', str(self.folder), '--db', str(self.db), '--max-db-mib', '16'], check=True, capture_output=True)
        with closing(sqlite3.connect(self.db)) as db:
            self.id, self.parent, self.size = db.execute('SELECT id,parent_id,accounted_bytes FROM entries WHERE path=?', (str(self.file),)).fetchone()
            self.before = db.execute('SELECT tree_bytes FROM entries WHERE id=?', (self.parent,)).fetchone()[0]

    def pending(self):
        from reconcile import locked, record
        with locked(self.db) as db:
            record(db, [self.id])

    def finish(self):
        from reconcile import locked, recover
        with locked(self.db) as db:
            return recover(db)

    def test_confirmed_move_reduces_parent_and_preserves_other_row(self):
        self.pending()
        self.file.rename(self.home / 'trash-fixture')
        self.assertEqual(self.finish(), 0)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertIsNone(db.execute('SELECT id FROM entries WHERE id=?', (self.id,)).fetchone())
            self.assertEqual(db.execute('SELECT tree_bytes FROM entries WHERE id=?', (self.parent,)).fetchone()[0], self.before-self.size)
            self.assertEqual(db.execute('SELECT count(*) FROM entries WHERE path=?', (str(self.other),)).fetchone()[0], 1)
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
        self.assertEqual(self.finish(), 0)

    def test_cancelled_operation_retains_row(self):
        self.pending()
        self.assertEqual(self.finish(), 0)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('SELECT tree_bytes FROM entries WHERE id=?', (self.parent,)).fetchone()[0], self.before)
            self.assertIsNotNone(db.execute('SELECT id FROM entries WHERE id=?', (self.id,)).fetchone())

    def test_replacement_is_not_removed(self):
        self.pending()
        self.file.rename(self.home / 'trash-fixture')
        self.file.write_bytes(b'replacement')
        self.assertEqual(self.finish(), 1)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertIsNotNone(db.execute('SELECT id FROM entries WHERE id=?', (self.id,)).fetchone())
        with closing(web.connect(self.db)) as db:
            self.assertEqual(web.load(db)['pending_updates'], 1)

    def test_missing_parent_is_not_proof_of_deletion(self):
        self.pending()
        self.folder.rename(self.home / 'moved-folder')
        self.assertEqual(self.finish(), 1)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertIsNotNone(db.execute('SELECT id FROM entries WHERE id=?', (self.id,)).fetchone())

    def test_unrelated_entries_do_not_require_a_scan(self):
        self.pending()
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("""
                WITH RECURSIVE numbers(n) AS (
                    VALUES(1) UNION ALL SELECT n+1 FROM numbers WHERE n<50000
                )
                INSERT INTO entries
                SELECT NULL,1,?,'/fixture/'||n,x'00','file','0','0',0,0,0,1,
                       0,0,0,0,0,0,NULL,'leaf' FROM numbers
            """, (self.parent,))
        self.file.rename(self.home / 'trash-fixture')
        from reconcile import locked, recover
        with locked(self.db) as db:
            db.set_progress_handler(lambda: 1, 5000)
            self.assertEqual(recover(db), 0)
            db.set_progress_handler(None, 0)
            self.assertEqual(db.execute('SELECT tree_bytes FROM entries WHERE id=?', (self.parent,)).fetchone()[0], self.before-self.size)

    def test_permission_failure_is_not_deletion(self):
        self.pending()
        from reconcile import locked, recover
        with locked(self.db) as db, patch('reconcile.actions.personal_path', side_effect=PermissionError):
            self.assertEqual(recover(db), 1)
            self.assertIsNotNone(db.execute('SELECT id FROM entries WHERE id=?', (self.id,)).fetchone())

    def test_shared_rescan_lock_refuses_concurrent_writer(self):
        from reconcile import locked
        with locked(self.db):
            with self.assertRaises(BlockingIOError):
                with locked(self.db):
                    pass

    def test_review_post_reconciles_confirmed_fixture_move(self):
        subprocess.run([sys.executable, '-c', '''
import json, os, re, sqlite3, sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, sys.argv[1])
import web
from django.test import Client
path, entry, file, parent, size = sys.argv[2:]
sys.argv = ['web', '--db', path]
with patch('django.core.management.execute_from_command_line'):
    web.main()
client = Client(HTTP_HOST='127.0.0.1')
response = client.get('/?section=review')
assert response.status_code == 200
inventory = re.search(rb'storage-v1-([a-f0-9]+)-', response.content)[1].decode()
payload = json.dumps(dict(action='trash', inventory=inventory, ids=[int(entry)]))
headers = dict(HTTP_X_DISK_EXPLORER='review', HTTP_ORIGIN='http://127.0.0.1')
with patch('actions.confirm', return_value=False):
    response = client.post('/files', payload, content_type='application/json', **headers)
    assert response.status_code == 200 and response.json()['moved'] == []
assert Path(file).exists()
with patch('actions.confirm', return_value=True), patch('actions.trash', side_effect=lambda p: p.rename(Path.home() / 'trash-fixture')):
    response = client.post('/files', payload, content_type='application/json', **headers)
    assert response.status_code == 200, response.status_code
    assert response.json() == {'moved': [int(entry)], 'pending': 0}, response.json()
with sqlite3.connect(path) as db:
    assert db.execute('SELECT id FROM entries WHERE id=?',(entry,)).fetchone() is None
    assert db.execute('SELECT tree_bytes FROM entries WHERE id=?',(parent,)).fetchone()[0] == int(size)
assert not Path(file).exists()
''', str(ROOT/'src'), str(self.db), str(self.id), str(self.file), str(self.parent), str(self.before-self.size)], check=True)

    def test_protected_review_inspection_and_trash_denial(self):
        import os
        os.link(self.file, self.home/'other-link')
        pack=self.folder/'repo'/'.git'/'objects'/'pack'/'fixture.pack'
        pack.parent.mkdir(parents=True)
        pack.write_bytes(b'p'*8192)
        fresh=self.home/'protected-index.sqlite3'
        subprocess.run([sys.executable,str(ROOT/'src/scanner.py'),'--root',str(self.folder),'--db',str(fresh),'--max-db-mib','16'],check=True,capture_output=True)
        subprocess.run([sys.executable, '-c', '''
import json,re,sqlite3,sys
from unittest.mock import patch
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import web
from django.test import Client
path,file,pack=sys.argv[2:]
sys.argv=['web','--db',path]
with patch('django.core.management.execute_from_command_line'):
    web.main()
client=Client(HTTP_HOST='127.0.0.1')
response=client.get('/?section=review')
assert response.status_code==200
assert b'Hard-linked file' in response.content and b'Git-managed storage' in response.content
inventory=re.search(rb'storage-v1-([a-f0-9]+)-',response.content)[1].decode()
headers=dict(HTTP_X_DISK_EXPLORER='review',HTTP_ORIGIN='http://127.0.0.1')
with sqlite3.connect(path) as db:
    for name in (file,pack):
        id=db.execute('SELECT id FROM entries WHERE path=?',(name,)).fetchone()[0]
        def post(action):
            return client.post('/files',json.dumps(dict(action=action,inventory=inventory,ids=[id])),content_type='application/json',**headers)
        with patch('actions.confirm') as confirm,patch('actions.trash') as trash,patch('actions.mac') as mac:
            assert post('trash').status_code==409
            confirm.assert_not_called();trash.assert_not_called()
            if sys.platform=='darwin':
                assert post('reveal').status_code==200
                mac.assert_called_once()
        assert Path(name).is_file()
''', str(ROOT/'src'),str(fresh),str(self.file),str(pack)],check=True)
