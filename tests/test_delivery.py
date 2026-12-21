import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, call

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import deliver


class Delivery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Path(tmp.name).resolve()
        self.old = self.store / 'pinned'
        self.candidate = self.store / 'new'
        self.state = self.store / 'state'
        self.ci = self.store / 'ci'
        for folder in (self.old, self.candidate, self.ci, self.state):
            folder.mkdir()
        self.before = 'a' * 40
        self.after = 'b' * 40
        (self.old / 'revision').write_text(self.before)
        (self.candidate / 'revision').write_text(self.after)
        (self.ci / 'result').symlink_to(self.candidate)
        (self.ci / 'status').write_text(self.after + ' success')
        self.approved = self.mock('approved', return_value=True)
        self.restart = self.mock('restart')
        self.health = self.mock('healthy', return_value=True)
        self.retain = self.mock('retain', side_effect=lambda package, slot: deliver.point(slot, package))

    def mock(self, name, **kwargs):
        p = patch.object(deliver, name, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def promote(self):
        return deliver.promote(self.state, self.ci, self.old, 8766, self.store)

    def test_gate(self):
        (self.state / 'paused').touch()
        self.promote()
        self.approved.assert_not_called()
        (self.state / 'paused').unlink()
        self.approved.return_value = False
        self.promote()
        self.approved.return_value = True
        self.health.return_value = False
        self.promote()
        (self.ci / 'status').write_text(self.after + ' pending')
        self.promote()
        (self.ci / 'status').write_text('d' * 40 + ' success')
        with self.assertRaises(ValueError):
            self.promote()
        self.restart.assert_not_called()
        self.retain.assert_not_called()

    def test_success_and_no_duplicate(self):
        self.promote()
        self.promote()
        self.restart.assert_called_once_with(8766, self.after)
        self.assertEqual((self.state / 'previous').resolve(), self.old)
        self.assertEqual((self.state / 'current').resolve(), self.candidate)

    def test_rollback_and_hold(self):
        self.restart.side_effect = [RuntimeError('failed'), None]
        with self.assertRaises(RuntimeError):
            self.promote()
        self.assertEqual((self.state / 'current').resolve(), self.old)
        self.assertEqual(self.restart.call_args_list, [call(8766, self.after), call(8766, self.before)])
        self.assertEqual(self.promote(), 'Failed revision held')

    def test_interrupted_promotion(self):
        self.restart.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.promote()
        self.restart.side_effect = None
        self.promote()
        self.assertEqual((self.state / 'current').resolve(), self.old)
        self.restart.assert_called_with(8766, self.before)

class Gate(unittest.TestCase):
    @patch('deliver.http.client.HTTPSConnection')
    def test_both_contexts_on_same_head(self, connection):
        rev = 'c' * 40
        for sha, linux, expected in [(rev, 'success', True), (rev, 'pending', False),
                                     (rev, 'failure', False), ('d'*40, 'success', False)]:
            statuses = [{'context': 'native/aarch64-darwin', 'state': 'success'},
                        {'context': 'native/x86_64-linux', 'state': linux}]
            result = io.BytesIO(json.dumps(dict(sha=sha, statuses=statuses)).encode())
            result.status = 200
            connection.return_value.getresponse.return_value = result
            self.assertEqual(deliver.approved(rev), expected)
