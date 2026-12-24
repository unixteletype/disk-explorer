import os
from pathlib import Path
import sys
import tempfile
import unittest
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))


@unittest.skipUnless(sys.platform in ('darwin','linux'), 'native watcher platforms')
class NativeEvents(unittest.TestCase):
    def settle(self, watch):
        # FSEvents may coalesce creation of the temporary directory into
        # the first notification after registration. Drain startup hints.
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            result=watch.wait(.2)
            self.assertNotEqual(result,'gap')
            if result=='timeout':
                return
        self.fail('Watcher did not settle')

    def test_native_file_change_wakes_bounded_watch(self):
        from native_events import watcher
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d).resolve()
            with watcher(folder) as watch:
                self.settle(watch)
                def make_file():
                    (folder/'fixture').write_text('synthetic')
                timer = threading.Timer(.15, make_file)
                timer.start()
                try:
                    self.assertEqual(watch.wait(5), 'changed')
                    self.assertTrue((folder/'fixture').exists())
                finally:
                    timer.join()

    def test_idle_wait_times_out(self):
        from native_events import watcher
        with tempfile.TemporaryDirectory() as d:
            with watcher(Path(d).resolve()) as watch:
                self.settle(watch)
                self.assertEqual(watch.wait(.1), 'timeout')

    def test_gap_flags_are_not_normal_changes(self):
        from native_events import classify_linux, classify_mac
        for flag in (0x4000,0x8000,0x2000,0x400,0x800):
            self.assertEqual(classify_linux(flag), 'gap')
        for flag in (1,2,4,8,32,64,128):
            self.assertEqual(classify_mac(flag), 'gap')
        self.assertEqual(classify_linux(0x100), 'changed')
        self.assertEqual(classify_mac(0x100), 'changed')
