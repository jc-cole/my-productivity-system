"""Rotate a planner token with rollback; receives the secret only on stdin."""
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

from dotenv import dotenv_values

os.umask(0o077)
root = Path.cwd()
env = root / '.env'
recovery = root / '.env.vikunja-token-previous'
token = json.load(sys.stdin).get('token', '')
if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{20,512}', token):
    raise SystemExit('Invalid token format; nothing changed.')
if not env.is_file() or env.is_symlink() or recovery.exists():
    raise SystemExit('Missing production configuration or an earlier rotation needs recovery; nothing changed.')

def compose(*args):
    return subprocess.run(['docker', 'compose', *args], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, timeout=120).returncode == 0

def request(port, path, credential=None):
    headers = {'Authorization': 'Bearer ' + credential} if credential else {}
    req = urllib.request.Request('http://127.0.0.1:' + str(port) + path, headers=headers)
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=8) as response:
        return response.status

def replace_file(contents):
    temporary = root / '.env.vikunja-token-new'
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'w') as out:
            out.write(contents)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, env)
    finally:
        temporary.unlink(missing_ok=True)

with (root / '.deploy.lock').open('a') as lock:
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit('Another deployment or backup is running; nothing changed.')
    if (root / '.releases/pending.json').exists():
        raise SystemExit('An unfinished deployment needs attention; nothing changed.')
    original = env.read_text()
    values = dotenv_values(env)
    if len(re.findall(r'^\s*VIKUNJA_TOKEN\s*=', original, re.MULTILINE)) != 1:
        raise SystemExit('Expected exactly one VIKUNJA_TOKEN entry; nothing changed.')
    try:
        tasks_port = int(values.get('TASKS_PORT') or 8081)
        dashboard_port = int(values.get('DASHBOARD_PORT') or 8080)
        if not all(1 <= p <= 65535 for p in (tasks_port, dashboard_port)):
            raise ValueError()
        for path in ('/api/v1/projects?per_page=1', '/api/v1/tasks?per_page=1'):
            if request(tasks_port, path, token) != 200:
                raise ValueError()
    except (ValueError, OSError, urllib.error.URLError):
        raise SystemExit('Token validation failed: check project/task read permissions and Vikunja availability. Nothing changed.')
    replacement = re.sub(r'^\s*VIKUNJA_TOKEN\s*=.*$', 'VIKUNJA_TOKEN=' + token,
                         original, count=1, flags=re.MULTILINE)
    with recovery.open('x') as out:
        out.write(original)
        out.flush()
        os.fsync(out.fileno())
    try:
        replace_file(replacement)
        if not compose('config', '-q') or not compose('up', '-d', '--no-build', '--no-deps', 'planner'):
            raise RuntimeError('Planner recreation failed')
        for attempt in range(30):
            try:
                if request(dashboard_port, '/healthz') == 200 and request(dashboard_port, '/api/config', values.get('API_READ_TOKEN')) == 200:
                    break
            except (OSError, urllib.error.URLError):
                pass
            time.sleep(2)
        else:
            raise RuntimeError('Planner did not become ready')
    except Exception:
        try:
            replace_file(original)
            restored = compose('up', '-d', '--no-build', '--no-deps', 'planner')
        except Exception:
            restored = False
        if restored:
            recovery.unlink(missing_ok=True)
            raise SystemExit('Rotation failed; the previous configuration was restored and planner restarted.')
        raise SystemExit('Rotation failed and automatic recovery was incomplete. The previous configuration is saved in .env.vikunja-token-previous on the VM; inspect it privately.')
    recovery.unlink()
    print('Token installed; planner is responding. Project/task reads were verified; create/update permissions were not tested.')
    print('Keep the old Vikunja token until project creation and existing task operations are verified.')
