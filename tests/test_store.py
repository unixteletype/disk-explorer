import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import web


class StoreReport(unittest.TestCase):
    @patch('web.subprocess.run')
    def test_aggregate_only(self, run):
        run.side_effect = [subprocess.CompletedProcess([], 0, data) for data in
                           (b'/private/a 1024\n/private/b 2048\n', b'/private/a\n/private/unregistered\n')]
        report = web.store_summary()
        self.assertIn('Total: 3.0 KiB', report)
        self.assertIn('Live: 2.0 KiB', report)
        self.assertIn('Potentially reclaimable: 1.0 KiB', report)
        self.assertIn('Dead entries excluded for missing sizes: 1', report)
        self.assertNotIn('/private', report)
        self.assertEqual([c.args[0] for c in run.call_args_list], [
            ['nix', 'path-info', '--all', '--size', '--store', 'daemon'],
            ['nix-store', '--gc', '--print-dead', '--store', 'daemon'],
        ])

    @patch('web.subprocess.run')
    def test_inconsistent_inventory(self, run):
        run.side_effect = [subprocess.CompletedProcess([], 0, data) for data in
                           (b'/a 100\n', b'/b\n')]
        with self.assertRaises(ValueError):
            web.store_summary()

    @patch('sys.argv', ['disk-explorer', '--store-summary'])
    @patch('web.subprocess.run', side_effect=subprocess.CalledProcessError(1, '/private'))
    def test_failure_is_private(self, run):
        with patch('sys.stderr') as err, self.assertRaises(SystemExit) as exit:
            web.main()
        self.assertEqual(exit.exception.code, 1)
        self.assertNotIn('/private', str(err.mock_calls))


class Generations(unittest.TestCase):
    def test_shared_cycles_and_duplicate_roots(self):
        graph = {
            'a': dict(narSize=10, references=['hash-common', 'a']),
            'b': dict(narSize=20, references=['hash-common']),
            'hash-common': dict(narSize=30, references=['hash-common']),
        }
        report = web.compare_generations({1: 'a', 2: 'b', 3: 'b'}, graph, 'system-3-link')
        self.assertIn('3 (profile) | 50 B | 50 B | 0 B | 1', report)
        self.assertIn('1 | 40 B | 30 B | 10 B | 1', report)
        self.assertIn('Combined, counted once: 60 B', report)
        self.assertIn('common · 30 B · generations 1, 2, 3', report)

    def test_incomplete_graph(self):
        with self.assertRaises(KeyError):
            web.compare_generations({1: 'a'}, {'a': dict(references=['missing'])}, '')

    def test_unavailable_profiles(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                web.generation_report(Path(tmp))
            (Path(tmp) / 'system-1-link').symlink_to('missing')
            with self.assertRaises(FileNotFoundError):
                web.generation_report(Path(tmp))
