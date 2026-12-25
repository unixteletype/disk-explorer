import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))


class HostIdentity(unittest.TestCase):
    def test_configured_mac_name_survives_dynamic_hostname_change(self):
        import host_identity as host
        with patch('host_identity.sys.platform','darwin'), patch('host_identity.platform.node',return_value='Mac.domain.name'), patch('host_identity.subprocess.check_output',return_value='unix-fixture\n'):
            self.assertEqual(host.recorded_name(),'unix-fixture.local')
            self.assertTrue(host.matches('unix-fixture.local'))
            self.assertTrue(host.matches('Mac.domain.name'))
            self.assertFalse(host.matches('another-machine.local'))
            self.assertFalse(host.matches(''))

    def test_unavailable_or_malformed_mac_name_uses_original_check(self):
        import host_identity as host
        with patch('host_identity.sys.platform','darwin'), patch('host_identity.platform.node',return_value='local-original'):
            for result in ('', 'invalid/name', 'two names'):
                with patch('host_identity.subprocess.check_output',return_value=result):
                    self.assertEqual(host.recorded_name(),'local-original')
                    self.assertFalse(host.matches('foreign.local'))
            with patch('host_identity.subprocess.check_output',side_effect=subprocess.TimeoutExpired('scutil',1)):
                self.assertTrue(host.matches('local-original'))

    def test_linux_does_not_use_mac_alias(self):
        import host_identity as host
        with patch('host_identity.sys.platform','linux'), patch('host_identity.platform.node',return_value='linux-fixture'), patch('host_identity.subprocess.check_output') as command:
            self.assertEqual(host.recorded_name(),'linux-fixture')
            self.assertTrue(host.matches('linux-fixture'))
            self.assertFalse(host.matches('linux-fixture.local'))
            command.assert_not_called()
