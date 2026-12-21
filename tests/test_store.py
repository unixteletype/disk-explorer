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
