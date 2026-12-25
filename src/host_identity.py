"""Local hostname matching that survives macOS DHCP/network renames."""
import platform
import re
import subprocess
import sys


def configured_mac_name():
    if sys.platform != 'darwin':
        return None
    try:
        name = subprocess.check_output(['/usr/sbin/scutil','--get','LocalHostName'],
                                       text=True,stderr=subprocess.DEVNULL,timeout=1).strip()
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None
    if re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?',name):
        return name+'.local'
    return None


def recorded_name():
    return configured_mac_name() or platform.node()


def matches(saved):
    # Recognize the configured local name and the current network name, not
    # arbitrary historical hostnames. File actions still verify device/inode,
    # ownership, timestamps and size independently.
    return bool(saved) and (saved == platform.node() or saved == configured_mac_name())
