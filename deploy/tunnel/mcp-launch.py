#!/usr/bin/env python3
"""Start only the read-only adapter with a minimal environment."""
import os
from pathlib import Path
import sys

credential_dir = Path(os.environ['CREDENTIALS_DIRECTORY'])
token = (credential_dir / 'planner-read').read_text().strip()
if not token: raise SystemExit('Planner read credential is missing')
env = {'PATH':'/usr/bin:/bin', 'PYTHONPATH':'/opt/making-progress-tunnel/app',
       'MP_API_URL':(credential_dir / 'planner-url').read_text().strip(), 'MP_API_TOKEN':token,
       'PYTHONDONTWRITEBYTECODE':'1'}
write_credential = credential_dir / 'planner-write'
if write_credential.is_file():
    write_token = write_credential.read_text().strip()
    if len(write_token) < 32 or write_token == token: raise SystemExit('Invalid planner write credential')
    env['MP_API_WRITE_TOKEN'] = write_token
    env['MP_MCP_WRITES'] = '1'
os.execve(sys.executable, [sys.executable, '-m', 'mp.mcp_readonly'], env)
