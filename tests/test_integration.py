import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from contextlib import closing

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
import web

class Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        cls.root = base / 'fixture'
        cls.root.mkdir()
        (cls.root / 'folder').mkdir()
        f = cls.root / 'folder' / 'large.bin'
        f.write_bytes(b'x' * 8192)
        os.link(f, cls.root / 'hardlink')
        (cls.root / 'symlink').symlink_to(f)
        cls.db = base / 'index.sqlite3'
        subprocess.run([sys.executable, str(ROOT / 'src/scanner.py'),
                        '--root', str(cls.root), '--db', str(cls.db),
                        '--max-db-mib', '16'], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_metadata_and_integrity(self):
        with closing(web.connect(self.db)) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertEqual(db.execute('SELECT status FROM scans').fetchone()[0], 'complete')
            self.assertEqual(db.execute('SELECT count(*) FROM entries').fetchone()[0], 5)
            rows = db.execute("SELECT allocated_bytes,accounted_bytes FROM entries WHERE kind='file'").fetchall()
            self.assertEqual(len(rows), 2)
            self.assertEqual(sum(r[1] for r in rows), max(r[0] for r in rows))
            self.assertEqual(db.execute('SELECT tree_bytes FROM entries WHERE parent_id IS NULL').fetchone()[0], db.execute('SELECT sum(accounted_bytes) FROM entries').fetchone()[0])
            self.assertEqual(db.execute("SELECT count(*) FROM entries WHERE kind='symlink'").fetchone()[0], 1)
            with self.assertRaises(sqlite3.OperationalError):
                db.execute('DELETE FROM entries')

    def test_overview_and_browse_skip_unrelated_descendants(self):
        with closing(web.connect(self.db)) as source, closing(sqlite3.connect(':memory:')) as db:
            source.backup(db)
            db.row_factory = sqlite3.Row
            root = db.execute('SELECT id FROM entries WHERE parent_id IS NULL').fetchone()[0]
            folder = db.execute("SELECT id FROM entries WHERE parent_id=? AND kind='directory'", (root,)).fetchone()[0]
            db.execute('UPDATE entries SET tree_bytes=10 WHERE id=?', (folder,))
            # Many higher-ranked descendants should not make either overview query scan the tree.
            db.execute("""
                WITH RECURSIVE numbers(n) AS (
                    VALUES(1) UNION ALL SELECT n+1 FROM numbers WHERE n<50000
                )
                INSERT INTO entries
                SELECT NULL,1,?,'/nested/'||n,x'00','directory','0','0',0,0,0,1,
                       0,0,0,n+100,0,0,NULL,'scanned' FROM numbers
            """, (folder,))
            db.execute('PRAGMA query_only=ON')
            db.set_progress_handler(lambda: 1, 5000)
            data = web.load(db)
            self.assertEqual(data['root'], root)
            self.assertEqual([r['id'] for r in data['highlights']], [folder])
            listing = web.load(db, section='browse')
            self.assertEqual(listing['total'], 1)
            self.assertEqual([r['id'] for r in listing['rows']], [root])
            db.set_progress_handler(None, 0)
            db.execute('PRAGMA query_only=OFF')
            db.execute('DROP INDEX entries_parent')
            db.execute('PRAGMA query_only=ON')
            self.assertEqual(web.load(db), data)
            self.assertEqual(web.load(db, section='browse'), listing)

    def test_missing_file_and_restore(self):
        with closing(web.connect(self.db)) as db:
            row = web.load(db, section='review')['rows'][0]
            path = Path(row['path'])
            moved = self.root / 'moved'

            def check(present):
                for section in ('review', 'files', 'browse'):
                    rows = web.load(db, folder=row['parent_id'], section=section)['rows']
                    self.assertEqual(row['id'] in [r['id'] for r in rows], present, section)

            check(True)
            path.rename(moved)
            try:
                check(False)
                from unittest.mock import patch
                with patch('web.platform.node', return_value='another-host'):
                    check(True)
                with patch('web.os.lstat', side_effect=PermissionError):
                    check(True)
            finally:
                moved.rename(path)
            check(True)

    def test_review(self):
        with closing(web.connect(self.db)) as db:
            rows = web.load(db, section='review')['rows']
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]['plan_bytes'], 0)
            self.assertEqual(rows[0]['group'], 'other')
        self.assertEqual(web.review_group(str(Path.home()/'Downloads'/'file.iso')), 'downloads')
        self.assertEqual(web.review_group(str(Path.home()/'Library'/'assets')), 'other')
        self.assertEqual(web.review_group('/nix/store/package'), 'other')

    def test_dashboard_views(self):
        with closing(web.connect(self.db)) as db:
            for section in ('overview', 'browse', 'files', 'review', 'details'):
                self.assertEqual(web.load(db, section=section)['section'], section)
            root = db.execute('SELECT id FROM entries WHERE parent_id IS NULL').fetchone()[0]
            self.assertEqual(web.load(db, folder=root, section='browse')['total'], 3)
            with self.assertRaises(LookupError):
                web.load(db, folder=9999, section='browse')

    def test_django_template(self):
        try:
            from django.conf import settings
            from django.template import Engine, Context
            import django
        except ImportError:
            self.skipTest('Django not present in this runtime; required by Nix check')
        if not settings.configured:
            settings.configure(USE_I18N=False)
        django.setup()
        template = Engine().from_string(web.TEMPLATE)
        with closing(web.connect(self.db)) as db:
            for section in ('overview', 'browse', 'files', 'review', 'details'):
                self.assertIn('Storage', template.render(Context(web.load(db, section=section))))

        with closing(web.connect(self.db)) as db:
            review = web.load(db, section='review')
            review['rows'][0].update(group='downloads', unavailable='File changed since scan; rescan')
            html = template.render(Context(review))
            self.assertIn('Unavailable · File changed since scan; rescan', html)
            self.assertNotIn('class="pick"', html)
            data = web.load(db)
            data['partial'] = True
            folder = dict(id=9876, value=1024, size='1 KiB')
            data['highlights'] = [folder]
            web.layout(data['highlights'])
            folder.update(name='<demo>', incomplete=True)
            html = template.render(Context(data))
            self.assertIn('aria-label="&lt;demo&gt;, '+folder['size']+', partial"', html)
            self.assertIn('Incomplete scan', html)
            self.assertEqual(html.count('folder='+str(folder['id'])+'"'), 2)
            data['highlights'] = []
            self.assertNotIn('class="map"', template.render(Context(data)))


class FolderMap(unittest.TestCase):
    def test_proportions_and_bounds(self):
        for weights in ([], [1], [99, 1], [6, 5, 4, 3, 2]):
            rows = [dict(value=w) for w in weights]
            web.layout(rows)
            for i, r in enumerate(rows):
                self.assertAlmostEqual(r['width'] * r['height'], 10000*r['value']/sum(weights))
                for axis, size in [('x','width'), ('y','height')]:
                    self.assertGreaterEqual(r[axis], 0)
                    self.assertLessEqual(r[axis]+r[size], 100.000001)
                for other in rows[:i]:
                    self.assertTrue(other['x']+other['width'] <= r['x']+1e-8 or
                                    other['y']+other['height'] <= r['y']+1e-8)


if __name__ == '__main__':
    unittest.main()
