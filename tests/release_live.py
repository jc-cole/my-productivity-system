"""Disposable real Compose deployment and rollback check; never uses live data."""
import json, os, shutil, socket, subprocess, sys, tempfile, time, uuid, tarfile
from datetime import datetime, timezone
from pathlib import Path
from dotenv import dotenv_values

SOURCE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(SOURCE/'scripts'))
from release_common import SERVICES, STATE_FILES, digest_files
ROOT=Path(tempfile.mkdtemp(prefix='mp-release-test-'))

def run(*args, **kw):
    return subprocess.run(args,cwd=ROOT,check=True,text=True,**kw)

def available_ports():
    held=[]
    try:
        for _ in range(3):
            s=socket.socket();s.bind(('127.0.0.1',0));held.append(s)
        return [str(s.getsockname()[1]) for s in held]
    finally:
        for s in held:s.close()

def stage(label=False):
    rid=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex[:12]
    dest=ROOT/'.releases'/('staging-'+rid);dest.mkdir(parents=True)
    for name in ('compose.yaml','.env.example','deploy/radicale.conf','deploy/state-version','scripts/backup.py','scripts/bootstrap.py','scripts/restore.py','deploy/tunnel/mcp-launch.py','deploy/tunnel/configure.py','deploy/tunnel/making-progress-tunnel.service','backend/mp/__init__.py','backend/mp/mcp_server.py','backend/mp/mcp_readonly.py'):
        dst=dest/name;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(SOURCE/name,dst)
    source=(SOURCE/'compose.yaml').read_text()
    if label: source=source.replace('  planner:\n    <<: *defaults','  planner:\n    <<: *defaults\n    labels: ["test.release=second"]')
    (dest/'compose.source.yaml').write_text(source)
    for name in ('release_remote.py','release_common.py'):shutil.copy2(SOURCE/'scripts'/name,dest/name)
    ids={}
    for name in SERVICES:
        cid=run('docker','compose','ps','-q',name,stdout=subprocess.PIPE).stdout.strip()
        ids[name]=run('docker','inspect','--format','{{.Image}}',cid,stdout=subprocess.PIPE).stdout.strip()
    meta={'id':rid,'timestamp':datetime.now(timezone.utc).isoformat(),'images':ids,'state_hash':digest_files(SOURCE,STATE_FILES),'dirty':True,'git_commit':None}
    (dest/'metadata.json').write_text(json.dumps(meta))
    run(sys.executable,str(dest/'release_remote.py'),'prepare',rid)
    run(sys.executable,str(dest/'release_remote.py'),'activate',rid,'120')
    run(sys.executable,str(dest/'release_remote.py'),'commit',rid,'3')
    return rid

try:
    for name in ('backend','frontend','deploy','scripts'):
        shutil.copytree(SOURCE/name,ROOT/name,ignore=shutil.ignore_patterns('node_modules','dist','__pycache__'))
    for name in ('compose.yaml','Dockerfile','.dockerignore','.env.example','requirements.lock','requirements-radicale.lock'):
        shutil.copy2(SOURCE/name,ROOT/name)
    run(sys.executable,str(ROOT/'scripts/bootstrap.py'),'--configure-only')
    p=ROOT/'.env';v=dict(dotenv_values(p));a,b,c=available_ports()
    v.update(COMPOSE_PROJECT_NAME='mp-release-test-'+uuid.uuid4().hex[:8],DASHBOARD_PORT=a,TASKS_PORT=b,CALENDAR_PORT=c,PUBLIC_ORIGIN='http://localhost:'+a,VIKUNJA_PUBLIC_URL='http://localhost:'+b)
    p.write_text(''.join(f"{k}='{x}'\n" for k,x in v.items()));p.chmod(0o600)
    run(sys.executable,str(ROOT/'scripts/bootstrap.py'),env={**os.environ,'MP_SKIP_BUILD':'1'})
    first=stage();second=stage(label=True)
    run(sys.executable,str(ROOT/'scripts/backup.py'),'--keep','2')
    archive=sorted((ROOT/'backups').glob('*.tar.gz'))[-1]
    with tarfile.open(archive,'r:gz') as backup:
        names=backup.getnames()
        assert '.releases/current.json' in names
        assert f'.releases/{first}/metadata.json' in names and f'.releases/{second}/metadata.json' in names
        assert not any('openai-key' in name or 'planner-read' in name for name in names)
    helper=ROOT/'.releases'/second/'release_remote.py'
    run(sys.executable,str(helper),'rollback','120')
    pointer=json.loads((ROOT/'.releases/current.json').read_text())
    assert pointer['current']==first and pointer['previous']==second
    print('PASS isolated real Compose deployment and rollback: '+str(ROOT),flush=True)
finally:
    if (ROOT/'.env').exists():subprocess.run(['docker','compose','down'],cwd=ROOT,check=False)
