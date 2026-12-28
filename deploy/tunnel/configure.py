#!/usr/bin/env python3
"""Privileged VM setup: credentials arrive over stdin, never argv or logs."""
import json, os, pathlib, pwd, re, subprocess, sys
from dotenv import dotenv_values

os.umask(0o077)
data = json.load(sys.stdin)
tunnel_id, key = data['tunnel_id'], data['api_key']
if not re.fullmatch(r'tunnel_[A-Za-z0-9_-]{1,128}', tunnel_id) or not key.startswith('sk-') or '\n' in key:
    raise SystemExit('Invalid tunnel identifier or runtime key format')
directory = data['remote_directory']
if directory.startswith('~/'):
    directory = str(pathlib.Path(pwd.getpwnam(os.environ['SUDO_USER']).pw_dir) / directory[2:])
directory = pathlib.Path(directory).resolve()
values=dotenv_values(directory / '.env')
token=values.get('API_READ_TOKEN','')
if not token or token == values.get('API_WRITE_TOKEN'): raise SystemExit('Missing or invalid planner read credential')
root=pathlib.Path('/etc/making-progress-tunnel');root.mkdir(mode=0o700,exist_ok=True)
port=values.get('DASHBOARD_PORT','8080')
if not port.isdigit() or not 1 <= int(port) <= 65535: raise SystemExit('Invalid dashboard port')
for name, value in [('openai-key',key),('planner-read',token),('planner-url',f'http://127.0.0.1:{port}')]:
    temp=root/(name+'.new')
    temp.write_text(value+'\n');temp.chmod(0o600);temp.replace(root/name)
subprocess.run(['/opt/making-progress-tunnel/tunnel-client','init','--force','--sample','sample_mcp_stdio_local','--profile','making-progress','--profile-dir',str(root),'--tunnel-id',tunnel_id,'--mcp-command','/opt/making-progress-tunnel/venv/bin/python /opt/making-progress-tunnel/mcp-launch.py','--control-plane-api-key-ref','file:/run/credentials/making-progress-tunnel.service/openai','--health-listen-addr','127.0.0.1:0'],check=True,stdout=subprocess.DEVNULL)
subprocess.run(['systemctl','daemon-reload'],check=True)
subprocess.run(['systemctl','enable','making-progress-tunnel.service'],check=True)
subprocess.run(['systemctl','restart','making-progress-tunnel.service'],check=True)
print('Tunnel service configured and enabled. Run make tunnel-status and make tunnel-test.')
