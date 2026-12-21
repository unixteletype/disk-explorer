"""Opt-in local delivery of verified Disk Explorer packages. No host activation."""
import fcntl
import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time


def approved(revision):
    # A fixed public read: never transmit index data, local revisions or credentials.
    client = http.client.HTTPSConnection('api.github.com', timeout=10)
    try:
        client.request('GET', '/repos/unixteletype/disk-explorer/commits/main/status',
                       headers={'User-Agent': 'disk-explorer-delivery'})
        response = client.getresponse()
        if response.status != 200:
            return False
        data = json.load(response)
        states = {row['context']: row['state'] for row in data['statuses']}
        return data['sha'] == revision and all(
            states.get('native/' + system) == 'success'
            for system in ('aarch64-darwin', 'x86_64-linux'))
    finally:
        client.close()


def healthy(port, revision):
    client = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
    try:
        client.request('GET', '/healthz')
        response = client.getresponse()
        return response.status == 200 and response.read(64).decode() == revision
    except (OSError, http.client.HTTPException, UnicodeError):
        return False
    finally:
        client.close()


def restart_service():
    command = (['/bin/launchctl', 'kickstart', '-k',
                f'gui/{os.getuid()}/org.nix-community.home.disk-explorer']
               if sys.platform == 'darwin' else
               ['/run/current-system/sw/bin/systemctl', '--user', 'restart', 'disk-explorer.service'])
    subprocess.run(command, check=True, timeout=40)

def restart(port, revision):
    restart_service()
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if healthy(port, revision):
            return
        time.sleep(1)
    raise RuntimeError('Health check failed')


def version(package):
    rev = (package / 'revision').read_text().strip()
    if not re.fullmatch('[0-9a-f]{40}', rev):
        raise ValueError('Cannot promote an unversioned build')
    return rev


def point(link, target):
    temporary = link.with_suffix('.new')
    temporary.unlink(missing_ok=True)
    temporary.symlink_to(target)
    temporary.replace(link)


def retain(package, slot):
    # Nix registers the indirect root before we select it.
    subprocess.run(['nix-store', '--realise', str(package), '--add-root', str(slot)],
                   check=True, timeout=30, stdout=subprocess.DEVNULL)
    if slot.resolve(strict=True) != package:
        raise RuntimeError('Unexpected store output')


def promote(state, ci, pinned, port, store=Path("/nix/store")):
    current = state / 'current'
    pending = state / 'pending'
    blocked = state / 'failed'
    if pending.is_symlink():
        # Interrupted between selecting a candidate and confirming health.
        previous = pending.resolve(strict=True)
        point(current, previous)
        restart(port, version(previous))
        pending.unlink()
        return 'Recovered previous version'
    if (state / 'paused').exists():
        return 'Paused'
    previous = current.resolve(strict=True) if current.is_symlink() else pinned
    old = version(previous)
    revision, status = (ci / 'status').read_text().split()
    if status != 'success' or revision == old:
        return 'No update'
    if blocked.exists() and blocked.read_text() == revision:
        return 'Failed revision held'
    candidate = (ci / 'result').resolve(strict=True)
    if candidate.parent != store or version(candidate) != revision:
        raise ValueError('Mismatched CI output')
    if not healthy(port, old) or not approved(revision):
        return 'Waiting for verified main and healthy baseline'
    # Do not overwrite either working GC root during a trial.
    protected = {previous, (state / 'previous').resolve()}
    slot = next(state / name for name in ('a', 'b', 'c')
                if (state / name).resolve() not in protected)
    retain(candidate, slot)
    if ((state / 'paused').exists() or (ci / 'status').read_text().split() != [revision, 'success']
            or (ci / 'result').resolve(strict=True) != candidate):
        return 'Promotion deferred'
    blocked.write_text(revision)
    point(pending, previous)
    try:
        point(current, candidate)
        restart(port, revision)
    except Exception:
        point(current, previous)
        restart(port, old)
        pending.unlink()
        raise
    point(state / 'previous', previous)
    pending.unlink()
    blocked.unlink()
    return 'Promoted ' + revision


def main():
    os.umask(0o077)
    base = Path.home() / '.local/state'
    state = base / 'disk-explorer/delivery'
    state.mkdir(parents=True, exist_ok=True)
    with (state / 'lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        print(promote(state, base / 'native-ci/disk-explorer', Path(sys.argv[1]), int(sys.argv[2])))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        sys.exit('Delivery did not complete. Check the active revision and recovery state.')
