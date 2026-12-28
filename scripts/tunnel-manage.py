#!/usr/bin/env python3
import json, subprocess, sys
from pathlib import Path
root=Path(__file__).resolve().parents[1]
settings={'ssh_destination':'azureuser@debian-but-lesbian'}
if (root/'.deploy.json').exists():settings.update(json.loads((root/'.deploy.json').read_text()))
actions={'status':'sudo -n systemctl status --no-pager making-progress-tunnel.service',
'logs':'sudo -n journalctl -u making-progress-tunnel.service -n 100 -f --no-pager',
'restart':'sudo -n systemctl restart making-progress-tunnel.service',
'test':'sudo -n curl --fail --silent --show-error --unix-socket /run/making-progress-tunnel/health.sock http://localhost/readyz && sudo -n -u mp-tunnel env CREDENTIALS_DIRECTORY=/run/credentials/making-progress-tunnel.service /opt/making-progress-tunnel/tunnel-client doctor --profile-file /run/credentials/making-progress-tunnel.service/profile.yaml --explain'}
if len(sys.argv)!=2 or sys.argv[1] not in actions:raise SystemExit('Unknown action')
raise SystemExit(subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10',settings['ssh_destination'],actions[sys.argv[1]]]).returncode)
