import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import actions


class FileActions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        env = patch.dict(os.environ, HOME=str(self.home))
        env.start()
        self.addCleanup(env.stop)
        folder = self.home / 'Downloads'
        folder.mkdir()
        self.db = self.home / 'inventory'
        self.files = [folder / name for name in ('a', 'b')]
        self.rows = []
        for i, path in enumerate(self.files, 1):
            path.write_text('fixture')
            s = path.stat()
            self.rows.append(dict(id=i, path=str(path), path_bytes=bytes(path), device=str(s.st_dev),
                                  inode=str(s.st_ino), logical_bytes=s.st_size, mtime_ns=s.st_mtime_ns,
                                  ctime_ns=s.st_ctime_ns))

    def test_changed_device(self):
        row = dict(self.rows[0], device='different', birthtime_ns=None)
        with self.assertRaises(ValueError):
            actions.checked(row, self.db)
        if sys.platform == 'darwin':
            s = self.files[0].stat()
            row['birthtime_ns'] = getattr(s, 'st_birthtime_ns', int(s.st_birthtime * 1e9))
            self.assertEqual(actions.checked(row, self.db), self.files[0])
            row['inode'] = 'different'
            with self.assertRaises(ValueError):
                actions.checked(row, self.db)

    def test_action_refusal_types(self):
        self.files[0].write_text('changed')
        with self.assertRaises(actions.ChangedFile):
            actions.checked(self.rows[0], self.db)
        with self.assertRaises(actions.ProtectedFile):
            actions.checked(self.rows[1], self.files[1])

    def test_protected_paths(self):
        for name in ['/System/library', '/nix/store/package', '/etc/hosts', self.home / 'Library/file',
                     self.home / 'Downloads/../file', self.home / 'Downloads/Test.app/binary',
                     self.home / 'Downloads/.hidden']:
            with self.assertRaises(ValueError):
                actions.personal_path(name)
        with self.assertRaises(ValueError):
            actions.checked(self.rows[0], self.files[0])

    @patch('actions.trash')
    @patch('actions.confirm')
    def test_cancel_then_confirm(self, confirm, trash):
        confirm.return_value = False
        self.assertEqual(actions.perform('trash', self.rows, self.db), [])
        trash.assert_not_called()
        confirm.return_value = True
        self.assertEqual(actions.perform('trash', self.rows, self.db), [1, 2])
        self.assertEqual(confirm.call_count, 2)
        self.assertEqual([call.args[0] for call in trash.call_args_list], self.files)

    @patch('actions.trash')
    def test_changed_while_confirming(self, trash):
        with patch('actions.confirm', side_effect=lambda _: self.files[1].write_text('changed!')):
            with self.assertRaises(ValueError):
                actions.perform('trash', self.rows, self.db)
        trash.assert_not_called()

    @patch('actions.confirm')
    def test_links_and_replacements(self, confirm):
        a, b = self.files
        os.link(a, self.home / 'other')
        with self.assertRaises(ValueError):
            actions.perform('trash', self.rows, self.db)
        b.rename(self.home / 'original')
        b.symlink_to(self.home / 'original')
        with self.assertRaises(ValueError):
            actions.perform('trash', self.rows[1:], self.db)
        confirm.assert_not_called()

    @patch('actions.confirm', return_value=True)
    @patch('actions.trash', side_effect=[None, OSError()])
    def test_partial_result(self, trash, confirm):
        self.assertEqual(actions.perform('trash', self.rows, self.db), [1])

    def row_for(self, path):
        s=path.lstat()
        return dict(id=9,path=str(path),path_bytes=os.fsencode(path),device=str(s.st_dev),inode=str(s.st_ino),logical_bytes=s.st_size,mtime_ns=s.st_mtime_ns,ctime_ns=s.st_ctime_ns)

    @patch('actions.mac')
    @patch('actions.trash')
    def test_hard_link_inspection_is_not_removal(self, trash, mac):
        path=self.files[0]
        os.link(path,self.home/'second-link')
        row=self.row_for(path)
        with self.assertRaisesRegex(actions.ProtectedFile,'Hard-linked'):
            actions.checked(row,self.db)
        self.assertEqual(actions.reveal_checked(row,self.db),path)
        if sys.platform=='darwin':
            self.assertEqual(actions.perform('reveal',[row],self.db),[])
            mac.assert_called_once()
        with self.assertRaises(actions.ProtectedFile):
            actions.perform('trash',[row],self.db)
        trash.assert_not_called()

    def test_git_pack_inspection_is_not_removal(self):
        path=self.home/'Downloads'/'repo'/'.git'/'objects'/'pack'/'fixture.pack'
        path.parent.mkdir(parents=True)
        path.write_text('synthetic')
        row=self.row_for(path)
        with self.assertRaisesRegex(actions.ProtectedFile,'Git-managed'):
            actions.checked(row,self.db)
        self.assertEqual(actions.reveal_checked(row,self.db),path)
        with self.assertRaises(actions.ProtectedFile):
            actions.reveal_checked(dict(row,path=str(self.home/'Downloads'/'.secret')),self.db)
