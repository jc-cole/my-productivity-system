#!/usr/bin/env python3
"""Prompt on the desktop; send the replacement token to the VM over SSH stdin."""
import getpass
import json
from pathlib import Path
import shlex
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
settings = {'ssh_destination': 'azureuser@debian-but-lesbian', 'remote_directory': '~/making-progress'}
if (root / '.deploy.json').exists():
    settings.update(json.loads((root / '.deploy.json').read_text()))
if not sys.stdin.isatty():
    raise SystemExit('Run make vikunja-token-setup in an interactive terminal.')
directory = settings['remote_directory']
if directory.startswith('~/'):
    directory = '"$HOME"/' + shlex.quote(directory[2:])
elif directory.startswith('/'):
    directory = shlex.quote(directory)
else:
    raise SystemExit('remote_directory must start with ~/ or /.')
token = getpass.getpass('Paste the replacement Vikunja API token (input hidden): ').strip()
if not token:
    raise SystemExit('No token entered; nothing changed.')
helper = (root / 'scripts/vikunja-token-remote.py').read_text()
command = 'cd -- ' + directory + ' && .venv/bin/python -I -c ' + shlex.quote(helper)
result = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                         settings['ssh_destination'], command],
                        input=json.dumps({'token': token}), text=True)
raise SystemExit(result.returncode)
