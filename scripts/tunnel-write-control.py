#!/usr/bin/env python3
"""Private, explicit provisioning for the tunnel's scoped credentials."""
import json
from pathlib import Path
import shlex
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
settings = {'ssh_destination':'azureuser@debian-but-lesbian','remote_directory':'~/making-progress'}
if (ROOT/'.deploy.json').exists(): settings.update(json.loads((ROOT/'.deploy.json').read_text()))
mode = sys.argv[1] if len(sys.argv)>1 else ''
if mode not in ('enable','disable'): raise SystemExit('Choose enable or disable')
remote_dir=settings['remote_directory']
if remote_dir.startswith('~/'): remote_dir='"$HOME"/'+shlex.quote(remote_dir[2:])
elif remote_dir.startswith('/'): remote_dir=shlex.quote(remote_dir)
else: raise SystemExit('remote_directory must start with ~/ or /')
program=(ROOT/'scripts/tunnel-write-remote.py').read_text()
command='cd -- '+remote_dir+' && sudo -n /usr/bin/python3 -I -c '+shlex.quote(program)+' '+shlex.quote(mode)+' "$PWD"'
result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10',settings['ssh_destination'],command],input='{}',text=True)
raise SystemExit(result.returncode)
