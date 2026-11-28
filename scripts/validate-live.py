#!/usr/bin/env python3
"""Explicit disposable integration + backup/restore validation. Leaves private artifacts in /tmp."""
import argparse
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import httpx
from dotenv import dotenv_values

SOURCE=Path(__file__).resolve().parents[1]
parser=argparse.ArgumentParser();parser.add_argument('--build',action='store_true',help='Build images instead of using previously built pinned images');args=parser.parse_args()
os.umask(0o077)
root=Path(tempfile.mkdtemp(prefix='mp-validate-'))
restore=Path(str(root)+'-restore')
for name in ['backend','frontend','deploy','scripts','tests']:
    shutil.copytree(SOURCE/name,root/name,ignore=shutil.ignore_patterns('node_modules','dist','__pycache__'))
for name in ['compose.yaml','compose.vps.yaml','Dockerfile','requirements.lock','requirements-radicale.lock','.env.example','.dockerignore','pyproject.toml']:
    shutil.copy(SOURCE/name,root/name)

def run(*command,**kwargs):subprocess.run(command,check=True,**kwargs)
def ports():
    holders=[]
    try:
        for _ in range(3):
            sock=socket.socket();sock.bind(('127.0.0.1',0));holders.append(sock)
        return [str(sock.getsockname()[1]) for sock in holders]
    finally:
        for sock in holders:sock.close()
def configure(path,project):
    values=dict(dotenv_values(path/'.env'));a,b,c=ports()
    values.update(COMPOSE_PROJECT_NAME=project,DASHBOARD_PORT=a,TASKS_PORT=b,CALENDAR_PORT=c,PUBLIC_ORIGIN='http://localhost:'+a,VIKUNJA_PUBLIC_URL='http://localhost:'+b)
    (path/'.env').write_text(''.join(f"{k}='{v}'\n" for k,v in values.items()))
    return values
def ready(origin):
    for _ in range(60):
        try:
            if httpx.get(origin+'/healthz',timeout=2).status_code==200:return
        except httpx.RequestError:pass
        time.sleep(1)
    raise RuntimeError('Planning service did not become ready')

try:
    run(sys.executable,str(root/'scripts/bootstrap.py'),'--configure-only')
    values=configure(root,root.name)
    env=dict(os.environ)
    if not args.build:env['MP_SKIP_BUILD']='1'
    run(sys.executable,str(root/'scripts/bootstrap.py'),env=env)
    ready(values['PUBLIC_ORIGIN'])
    testenv={**os.environ,'MP_TEST_ROOT':str(root)}
    run(sys.executable,'-u',str(SOURCE/'tests/integration_live.py'),env=testenv)
    run('docker','compose','up','-d','--force-recreate','--no-build',cwd=root)
    ready(values['PUBLIC_ORIGIN'])
    run(sys.executable,str(SOURCE/'tests/check_persistence.py'),env=testenv)
    run(sys.executable,str(root/'scripts/backup.py'),'--keep','2')
    archive=sorted((root/'backups').glob('*.tar.gz'))[-1]
    run(sys.executable,str(SOURCE/'scripts/restore.py'),str(archive),str(restore))
    restored=configure(restore,restore.name)
    run('docker','compose','up','-d','--no-build',cwd=restore)
    ready(restored['PUBLIC_ORIGIN'])
    run(sys.executable,str(SOURCE/'tests/check_persistence.py'),env={**os.environ,'MP_TEST_ROOT':str(restore),'MP_FIXTURE_ROOT':str(root)})
    print('PASS complete live bootstrap, integration, recreation, and isolated backup restore. Artifacts: '+str(root))
finally:
    for path in [restore,root]:
        if (path/'compose.yaml').exists() and (path/'.env').exists():
            subprocess.run(['docker','compose','down'],cwd=path,check=False)
