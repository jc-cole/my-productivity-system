#!/usr/bin/env python3
"""Prompt locally and pass secrets directly to the VM over SSH stdin."""
import getpass,json,subprocess,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
settings={'ssh_destination':'azureuser@debian-but-lesbian','remote_directory':'~/making-progress'}
if (ROOT/'.deploy.json').exists(): settings.update(json.loads((ROOT/'.deploy.json').read_text()))
if not sys.stdin.isatty(): raise SystemExit('Run make tunnel-setup from an interactive terminal')
tunnel_id=input('OpenAI tunnel ID: ').strip()
key=getpass.getpass('Restricted runtime API key (input hidden): ').strip()
if not tunnel_id or not key: raise SystemExit('Both values are required')
process=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10',settings['ssh_destination'],'sudo -n /opt/making-progress-tunnel/venv/bin/python /opt/making-progress-tunnel/configure.py'],input=json.dumps({'tunnel_id':tunnel_id,'api_key':key,'remote_directory':settings['remote_directory']}),text=True)
raise SystemExit(process.returncode)
