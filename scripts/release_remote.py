#!/usr/bin/env python3
"""VM-side release operations. Run only with the deployment lock held."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import hashlib, json, os, shutil, subprocess, sys, time
import httpx
from dotenv import dotenv_values
import yaml
from release_common import SERVICES, STATE_FILES, atomic_json, render_images, schema_safe, validate_release_id

ROOT = Path.cwd().resolve()
RELEASES = ROOT / '.releases'
POINTER = RELEASES / 'current.json'
TUNNEL = Path('/opt/making-progress-tunnel')
TUNNEL_UNIT = Path('/etc/systemd/system/making-progress-tunnel.service')
FILES = ('compose.yaml', 'deploy/radicale.conf', 'deploy/state-version', 'scripts/backup.py', 'scripts/bootstrap.py', 'scripts/restore.py', 'deploy/tunnel/mcp-launch.py', 'deploy/tunnel/configure.py', 'deploy/tunnel/making-progress-tunnel.service')
TUNNEL_FILES = {'app/mp/__init__.py':'backend/mp/__init__.py', 'app/mp/mcp_server.py':'backend/mp/mcp_server.py', 'app/mp/mcp_readonly.py':'backend/mp/mcp_readonly.py', 'mcp-launch.py':'deploy/tunnel/mcp-launch.py', 'configure.py':'deploy/tunnel/configure.py', 'making-progress-tunnel.service':'deploy/tunnel/making-progress-tunnel.service'}

def run(*args, **kw):
    return subprocess.run(args, check=True, **kw)

def capture(*args):
    return subprocess.check_output(args, text=True).strip()

def compose(*args, path=None, capture_output=False):
    cmd=['docker','compose','--project-directory',str(ROOT),'-f',str(path or ROOT/'compose.yaml'),*args]
    return subprocess.run(cmd, check=True, text=True, stdout=subprocess.PIPE if capture_output else None, stderr=subprocess.PIPE if capture_output else None)

def image_id(ref): return capture('docker','image','inspect','--format','{{.Id}}',ref)
def running_images():
    out={}
    for service in SERVICES:
        cid=compose('ps','-q',service,capture_output=True).stdout.strip()
        if not cid: raise RuntimeError('Missing running service: '+service)
        out[service]=capture('docker','inspect','--format','{{.Image}}',cid)
    return out

def alias(service, image):
    if not image.startswith('sha256:') or len(image)!=71: raise ValueError('Invalid image ID')
    return 'making-progress-release-'+service+':'+image[7:]

def tag_images(images):
    if set(images) != set(SERVICES): raise ValueError('Invalid service image set')
    refs={}
    for service,image in images.items():
        if image_id(image)!=image: raise RuntimeError('Required image unavailable: '+service)
        refs[service]=alias(service,image)
        run('docker','tag',image,refs[service])
    return refs

def state_hash_live():
    cid=compose('ps','-q','planner',capture_output=True).stdout.strip()
    # Read application code only, never the planner or upstream databases.
    store=subprocess.check_output(['docker','exec',cid,'cat','/app/backend/mp/store.py'])
    requirements=subprocess.check_output(['docker','exec',cid,'cat','/app/requirements.lock'])
    version=(ROOT/'deploy/state-version').read_bytes() if (ROOT/'deploy/state-version').exists() else b'1\n'
    values=[store,(ROOT/'deploy/radicale.conf').read_bytes(),requirements,version]
    h=hashlib.sha256()
    for name,data in zip(STATE_FILES,values): h.update(name.encode()+b'\0');h.update(data);h.update(b'\0')
    return h.hexdigest()

def tunnel_installed():
    return TUNNEL.exists() and TUNNEL_UNIT.is_file()

def tunnel_active():
    return tunnel_installed() and subprocess.run(['systemctl','is-active','--quiet','making-progress-tunnel.service']).returncode==0

def tunnel_enabled():
    return tunnel_installed() and subprocess.run(['systemctl','is-enabled','--quiet','making-progress-tunnel.service']).returncode==0

def snapshot(dest):
    dest.mkdir(parents=True,mode=0o700,exist_ok=False)
    for name in FILES:
        src=ROOT/name
        if src.is_file():
            target=dest/name; target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(src,target)
    if not (dest/'deploy/state-version').exists(): (dest/'deploy/state-version').write_text('1\n')
    images=running_images(); refs=tag_images(images)
    (dest/'compose.yaml').write_text(render_images((dest/'compose.yaml').read_text(),refs))
    active=tunnel_active()
    if tunnel_installed():
        for target,source in TUNNEL_FILES.items():
            p=TUNNEL_UNIT if target.endswith('.service') else TUNNEL/target
            if not p.is_file(): raise RuntimeError('Missing tunnel component: '+target)
            dst=dest/source;dst.parent.mkdir(parents=True,exist_ok=True)
            # These installed files contain no credentials.
            dst.write_bytes(subprocess.check_output(['sudo','-n','cat',str(p)]))
    meta={'id':'baseline','timestamp':datetime.now(timezone.utc).isoformat(), 'images':images,
          'state_hash':state_hash_live(), 'rollback_safe':True, 'tunnel':active, 'baseline':True}
    atomic_json(dest/'metadata.json',meta)
    return meta

def effective(path):
    # Captured Compose output contains environment secrets. Never print or persist it.
    try: result=compose('config','--format','json',path=path,capture_output=True)
    except subprocess.CalledProcessError: raise RuntimeError('Compose validation failed; check the staged file and required environment names') from None
    return json.loads(result.stdout)

def validate_config(candidate, current):
    if candidate.get('name') != current.get('name'): raise RuntimeError('Compose project name changed; manual migration required')
    if set(candidate['services'])!=set(SERVICES): raise RuntimeError('Expected exactly planner, vikunja and radicale services')
    for name, service in candidate['services'].items():
        for port in service.get('ports',[]):
            if port.get('host_ip') not in ('127.0.0.1','::1'):
                raise RuntimeError('Non-loopback published port rejected for '+name)
        def port_set(value):
            return {(v.get('host_ip'),str(v.get('published')),str(v.get('target')),v.get('protocol','tcp')) for v in value}
        if port_set(service.get('ports',[])) != port_set(current['services'][name].get('ports',[])):
            raise RuntimeError('Published ports changed for '+name+'; update private access deliberately before deploying')
        old=current['services'].get(name,{}).get('volumes',[])
        new=service.get('volumes',[])
        def persistent(volumes):
            return {json.dumps(v,sort_keys=True) for v in volumes if v.get('type')=='bind' and (v.get('source') or '').startswith(str(ROOT/'runtime')+'/')}
        if persistent(old) != persistent(new):
            raise RuntimeError('Persistent bind mounts changed for '+name+'; manual migration required')

def validate_env(stage):
    required=dotenv_values(stage/'.env.example'); present=dotenv_values(ROOT/'.env')
    missing=sorted(k for k in required if k not in present or present[k] in (None,''))
    if missing: raise RuntimeError('Missing production environment variables: '+', '.join(missing))

def changed_tunnel(stage):
    if not tunnel_installed(): return []
    changed=[]
    for target, source in TUNNEL_FILES.items():
        p=TUNNEL_UNIT if target.endswith('.service') else TUNNEL/target
        data=subprocess.check_output(['sudo','-n','cat',str(p)]) if p.exists() else b''
        if data != (stage/source).read_bytes(): changed.append(target)
    return changed

def validate_tunnel_adapter(stage):
    """Fail before deployment if the installed tunnel venv cannot import new code."""
    changes=changed_tunnel(stage)
    if not any(name.startswith('app/mp/') for name in changes): return
    import uuid
    folder=TUNNEL/('validate-'+uuid.uuid4().hex)
    run('sudo','-n','mkdir','-m','0755',str(folder))
    try:
        run('sudo','-n','mkdir','-m','0755',str(folder/'mp'))
        for name in ('__init__.py','mcp_server.py','mcp_readonly.py'):
            run('sudo','-n','install','-m','0644',str(stage/'backend/mp'/name),str(folder/'mp'/name))
        check=subprocess.run(['sudo','-n','-u','mp-tunnel','env','PYTHONPATH='+str(folder),'PYTHONDONTWRITEBYTECODE=1',str(TUNNEL/'venv/bin/python'),'-c','import mp.mcp_readonly'],capture_output=True,timeout=30)
        if check.returncode:
            raise RuntimeError('The updated MCP adapter cannot load in the existing tunnel environment; update and verify its dependencies before deploying')
    finally:
        # Remove only the temporary directory created above, never credentials or data.
        subprocess.run(['sudo','-n','/usr/bin/python3','-c','import shutil,sys;shutil.rmtree(sys.argv[1])',str(folder)],check=False)

def install_tunnel(stage):
    changed=changed_tunnel(stage)
    if not changed: return False
    was_active=tunnel_active()
    for target in changed:
        source=stage/TUNNEL_FILES[target]
        dest=TUNNEL_UNIT if target.endswith('.service') else TUNNEL/target
        run('sudo','-n','install','-m','0644',str(source),str(dest))
    if 'making-progress-tunnel.service' in changed: run('sudo','-n','systemctl','daemon-reload')
    if was_active: run('sudo','-n','systemctl','restart','making-progress-tunnel.service')
    return True

def apply_files(stage):
    for name in FILES:
        src=stage/name
        if not src.exists(): continue
        dest=ROOT/name;dest.parent.mkdir(parents=True,exist_ok=True)
        temp=dest.with_name(dest.name+'.deploy-tmp')
        shutil.copy2(src,temp);temp.replace(dest)

def tunnel_discovery():
    """Probe MCP initialization and discovery with dummy credentials only."""
    program = '''
import asyncio, os, sys
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
async def check():
    env={'PATH':'/usr/bin:/bin','PYTHONPATH':'/opt/making-progress-tunnel/app','MP_API_TOKEN':'test-read-token','MP_API_URL':'http://127.0.0.1:9'}
    if Path('/run/credentials/making-progress-tunnel.service/planner-write').is_file():
        env.update(MP_API_WRITE_TOKEN='test-write-token',MP_MCP_WRITES='1')
    async with stdio_client(StdioServerParameters(command=sys.executable,args=['-m','mp.mcp_readonly'],env=env)) as (reader,writer):
        async with ClientSession(reader,writer) as session:
            await session.initialize()
            tools={t.name:t for t in (await session.list_tools()).tools}
            required={'get_dashboard','get_agenda','get_tasks','get_task','get_projects','get_calendars','get_free_time','get_planning_context','get_planning_note'}
            if not required.issubset(tools) or any(not tools[name].annotations.read_only_hint for name in required): raise RuntimeError('read tools unavailable')
            if 'MP_MCP_WRITES' in env:
                writes={'create_task','update_task','complete_task','reopen_task','set_focus','set_estimate','schedule_session','move_session','update_planning_note','create_event','update_event'}
                if not writes.issubset(tools) or any(tools[name].annotations.read_only_hint for name in writes): raise RuntimeError('write tool discovery failed')
            if any('delete' in name for name in tools): raise RuntimeError('unexpected delete tool')
asyncio.run(check())
'''
    result=subprocess.run(['sudo','-n','-u','mp-tunnel',str(TUNNEL/'venv/bin/python'),'-c',program],capture_output=True,timeout=15)
    if result.returncode: raise RuntimeError('Tunnel MCP initialization or tool discovery failed')

def local_health(timeout, expect_tunnel):
    s=dotenv_values(ROOT/'.env'); base='http://127.0.0.1:'+s.get('DASHBOARD_PORT','8080')
    deadline=time.monotonic()+timeout; last='containers not ready'
    while time.monotonic()<deadline:
        try:
            ids={name:compose('ps','-q',name,capture_output=True).stdout.strip() for name in SERVICES}
            if not all(ids.values()): raise RuntimeError('Missing service')
            inspected=subprocess.check_output(['docker','inspect','--format','{{.State.Running}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}} {{json .HostConfig.PortBindings}}',*ids.values()],text=True)
            for line in inspected.splitlines():
                running,health,ports_text=line.split(' ',2)
                bindings=json.loads(ports_text)
                if running!='true' or health!='healthy': raise RuntimeError('Containers not healthy')
                for entries in (bindings or {}).values():
                    if any(e.get('HostIp') not in ('127.0.0.1','::1') for e in entries or []): raise RuntimeError('Non-loopback container port')
            with httpx.Client(base_url=base,timeout=6,trust_env=False) as c:
                if c.get('/healthz').status_code!=200 or c.get('/api/config').status_code!=401: raise RuntimeError('Planner health or authentication failed')
                token={'Authorization':'Bearer '+s['API_READ_TOKEN']}
                config=c.get('/api/config',headers=token)
                if config.status_code!=200: raise RuntimeError('Planner read authentication failed')
                if config.json().get('vikunja_url','').rstrip('/')!=s['VIKUNJA_PUBLIC_URL'].rstrip('/'): raise RuntimeError('Planner task URL configuration does not match production')
                for path in ('/api/projects','/api/calendars'):
                    if c.get(path,headers=token).status_code!=200: return 'upstream', 'Planner upstream read failed'
                now=datetime.now(timezone.utc)
                agenda=c.get('/api/agenda',headers=token,params={'start':now.isoformat(),'end':(now+timedelta(days=1)).isoformat()})
                if agenda.status_code!=200 or not agenda.json().get('complete'): return 'upstream', 'Calendar data is incomplete or unavailable'
            if expect_tunnel:
                check=subprocess.run(['sudo','-n','curl','--fail','--silent','--show-error','--unix-socket','/run/making-progress-tunnel/health.sock','http://localhost/readyz'],capture_output=True,timeout=5)
                if check.returncode: raise RuntimeError('Tunnel is not ready')
                tunnel_discovery()
            return 'ok','Local health, read authentication and upstream checks passed'
        except Exception as exc:
            last=str(exc)[:200]; time.sleep(2)
    return 'application',last


def verify_current_release(pointer, images):
    """Do not replace untracked manual VM changes or roll back to the wrong state."""
    release=RELEASES/pointer['current']
    metadata=json.loads((release/'metadata.json').read_text())
    if metadata.get('images') != images: raise RuntimeError('Running images differ from the recorded release; inspect production drift before deploying')
    if metadata.get('state_hash') != state_hash_live(): raise RuntimeError('Persistent-state compatibility markers differ from the recorded release')
    if pointer['current']!='baseline':
        for name in FILES:
            saved=release/name; live=ROOT/name
            if saved.exists() and (not live.exists() or saved.read_bytes()!=live.read_bytes()):
                raise RuntimeError('Production configuration drift detected in '+name+'; reconcile it before deploying')
        if tunnel_installed() and changed_tunnel(release): raise RuntimeError('Installed tunnel files differ from the recorded release; reconcile them before deploying')
    return metadata

def prepare(stage):
    validate_env(stage)
    candidate=json.loads((stage/'metadata.json').read_text())
    images=candidate['images']; current_images=running_images(); current_config=effective(ROOT/'compose.yaml')
    refs=tag_images(images)
    # Keep the current reference for a matching image, avoiding needless recreation.
    current_source=yaml.safe_load((ROOT/'compose.yaml').read_text())
    for name in SERVICES:
        if images[name]==current_images[name]:
            old=current_source['services'][name]['image']
            if image_id(old)==images[name]: refs[name]=old
    source=(stage/'compose.source.yaml').read_text()
    (stage/'compose.yaml').write_text(render_images(source,refs))
    validate_config(effective(stage/'compose.yaml'),current_config)
    validate_tunnel_adapter(stage)
    RELEASES.mkdir(mode=0o700,exist_ok=True)
    if (RELEASES/'pending.json').exists(): raise RuntimeError('An interrupted deployment is pending; inspect .releases/pending.json and recover before proceeding')
    if not POINTER.exists():
        baseline=RELEASES/'baseline'
        if baseline.exists(): raise RuntimeError('Unregistered baseline exists; inspect .releases before proceeding')
        snapshot(baseline)
        atomic_json(POINTER,{'current':'baseline','previous':None})
    pointer=json.loads(POINTER.read_text()); previous=verify_current_release(pointer,current_images)
    candidate['rollback_safe']=schema_safe(previous,candidate)
    if tunnel_enabled() and not tunnel_active(): raise RuntimeError('Tunnel service is enabled but not active; resolve it before deployment')
    candidate['previous']=pointer['current'];candidate['tunnel']=tunnel_active()
    atomic_json(stage/'metadata.json',candidate)
    print(json.dumps({'rollback_safe':candidate['rollback_safe'],'previous':pointer['current'],'tunnel_changed':bool(changed_tunnel(stage))}))

def endpoints():
    s=dotenv_values(ROOT/'.env'); status=json.loads(capture('tailscale','serve','status','--json'))
    ports=[s.get('DASHBOARD_PORT','8080'),s.get('TASKS_PORT','8081'),s.get('CALENDAR_PORT','8082')]
    found={}
    for host,web in status.get('Web',{}).items():
        handler=web.get('Handlers',{}).get('/',{})
        proxy=handler.get('Proxy','')
        for port in ports:
            if proxy in ('http://127.0.0.1:'+port,'http://localhost:'+port):
                found[port]='https://'+host
    if not all(p in found for p in ports): raise RuntimeError('Tailscale Serve endpoints could not be mapped to all three loopback ports')
    print(json.dumps([found[p] for p in ports]))

def activate(stage,timeout):
    candidate=json.loads((stage/'metadata.json').read_text())
    old_conf=(ROOT/'deploy/radicale.conf').read_bytes()
    old_files={name:(ROOT/name).read_bytes() if (ROOT/name).exists() else None for name in FILES}
    desired={name:(stage/name).read_bytes() if (stage/name).exists() else None for name in FILES}
    if old_files==desired and not changed_tunnel(stage):
        kind,message=local_health(timeout,candidate['tunnel'])
        if kind!='ok': raise RuntimeError('Existing release health check failed ('+kind+'): '+message)
        print('NO_CHANGE: '+message); return
    atomic_json(RELEASES/'pending.json',{'candidate':candidate['id'],'previous':candidate['previous'],'rollback_safe':candidate['rollback_safe']})
    failure_kind='application'
    try:
        apply_files(stage)
        compose('up','-d','--no-build','--no-deps',*SERVICES)
        if old_conf != (ROOT/'deploy/radicale.conf').read_bytes(): compose('up','-d','--no-build','--no-deps','--force-recreate','radicale')
        install_tunnel(stage)
        kind,message=local_health(timeout,candidate['tunnel'])
        if kind!='ok':
            failure_kind=kind
            raise RuntimeError('HEALTH_'+kind.upper()+': '+message)
    except Exception:
        if failure_kind=='application' and candidate['rollback_safe']:
            try:
                previous=RELEASES/candidate['previous'];apply_files(previous)
                compose('up','-d','--no-build','--no-deps',*SERVICES);install_tunnel(previous)
                restored,detail=local_health(timeout,candidate['tunnel'])
                print('ROLLBACK_'+restored.upper()+': '+detail,flush=True)
                if restored=='ok': (RELEASES/'pending.json').unlink()
            except Exception:
                print('Automatic rollback failed; inspect pending release and recover manually.',file=sys.stderr)
        else:
            print('No automatic rollback: persistent state compatibility or upstream health is uncertain.',file=sys.stderr)
        raise
    print('HEALTH_OK: '+message)

def commit(stage,retention):
    candidate=json.loads((stage/'metadata.json').read_text()); pointer=json.loads(POINTER.read_text());rid=candidate['id']
    dest=RELEASES/validate_release_id(rid)
    if dest.exists(): raise RuntimeError('Release already exists')
    stage.rename(dest)
    atomic_json(POINTER,{'current':rid,'previous':pointer['current']})
    (RELEASES/'pending.json').unlink(missing_ok=True)
    # Prune only our own obsolete release directories and image tags.
    import re
    keep={rid,pointer['current']}
    managed=[p for p in RELEASES.iterdir() if p.is_dir() and (p.name=='baseline' or re.fullmatch(r'[0-9]{8}T[0-9]{6}Z-[0-9a-f]{12}',p.name)) and (p/'metadata.json').is_file()]
    others=sorted((p for p in managed if p.name not in keep),key=lambda p:p.stat().st_mtime,reverse=True)
    keep.update(p.name for p in others[:max(0,retention-len(keep))])
    protected=set(running_images().values())
    for item in managed:
        if item.name in keep:
            protected.update(json.loads((item/'metadata.json').read_text()).get('images',{}).values())
    for item in managed:
        if item.name in keep: continue
        old=json.loads((item/'metadata.json').read_text()).get('images',{})
        shutil.rmtree(item)
        for service,image in old.items():
            if service in SERVICES and image not in protected:
                subprocess.run(['docker','image','rm','--no-prune',alias(service,image)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=False)
    print('Committed release '+rid)

def rollback(timeout):
    if (RELEASES/'pending.json').exists(): raise RuntimeError('Interrupted deployment pending; inspect .releases/pending.json before recovery')
    pointer=json.loads(POINTER.read_text()); previous=pointer.get('previous')
    if not previous: raise RuntimeError('No previous release')
    current=verify_current_release(pointer,running_images())
    if not current.get('rollback_safe'): raise RuntimeError('Image rollback is unsafe because persistent state may have changed; restore requires explicit recovery to a new destination')
    target=RELEASES/previous; backup=RELEASES/pointer['current']
    expect_tunnel=tunnel_active()
    if tunnel_enabled() and not expect_tunnel: raise RuntimeError('Tunnel service is enabled but not active; resolve it before rollback')
    # Validate the target before touching the currently running services.
    validate_config(effective(target/'compose.yaml'),effective(ROOT/'compose.yaml'))
    atomic_json(RELEASES/'pending.json',{'action':'rollback','candidate':previous,'previous':pointer['current'],'rollback_safe':True})
    try:
        old_conf=(ROOT/'deploy/radicale.conf').read_bytes()
        apply_files(target)
        compose('up','-d','--no-build','--no-deps',*SERVICES)
        if old_conf != (ROOT/'deploy/radicale.conf').read_bytes(): compose('up','-d','--no-build','--no-deps','--force-recreate','radicale')
        install_tunnel(target)
        kind,message=local_health(timeout,expect_tunnel)
        if kind!='ok': raise RuntimeError('Rollback verification failed: '+message)
    except Exception:
        try:
            apply_files(backup);compose('up','-d','--no-build','--no-deps',*SERVICES);install_tunnel(backup)
            restored,detail=local_health(timeout,expect_tunnel)
            if restored=='ok': (RELEASES/'pending.json').unlink()
            print('Restoring current release after rollback failure: '+detail,flush=True)
        except Exception:
            print('Could not restore the previous running release; inspect pending state.',file=sys.stderr)
        raise
    atomic_json(POINTER,{'current':previous,'previous':pointer['current']})
    (RELEASES/'pending.json').unlink()
    print('Rolled back to '+previous+'; '+message)

def status():
    if POINTER.exists():
        pointer=json.loads(POINTER.read_text())
        meta=json.loads((RELEASES/pointer['current']/'metadata.json').read_text())
        print('Release:',pointer['current'],'deployed:',meta.get('timestamp'),'commit:',meta.get('git_commit') or 'unknown','dirty:',meta.get('dirty','unknown'),flush=True)
        print('Previous release:',pointer.get('previous') or 'none',flush=True)
        for name,image in meta.get('images',{}).items():print(name,'image:',image,flush=True)
    else: print('Release: unmanaged baseline',flush=True)
    if (RELEASES/'pending.json').exists(): print('WARNING: interrupted deployment requires recovery',flush=True)
    compose('ps')
    ids=[]
    for name in SERVICES:
        cid=compose('ps','-q',name,capture_output=True).stdout.strip()
        if cid:
            ids.append(cid);print(name,'running image:',capture('docker','inspect','--format','{{.Image}}',cid),flush=True)
    if ids:run('docker','stats','--no-stream','--format','{{.Name}} {{.CPUPerc}} {{.MemUsage}}',*ids)
    run('free','-h');run('df','-h',str(ROOT));run('tailscale','serve','status')
    if TUNNEL.exists(): subprocess.run(['systemctl','is-active','making-progress-tunnel.service'],check=False)

def main():
    action=sys.argv[1]
    if action=='status': status();return
    if action=='endpoints': endpoints();return
    if action=='rollback': rollback(int(sys.argv[2]));return
    rid=validate_release_id(sys.argv[2]);stage=RELEASES/('staging-'+rid)
    if not stage.is_dir(): raise RuntimeError('Staged release missing')
    if action=='discard': shutil.rmtree(stage); return
    if action=='prepare':prepare(stage)
    elif action=='activate':activate(stage,int(sys.argv[3]))
    elif action=='commit':commit(stage,max(2,int(sys.argv[3])))
    else:raise RuntimeError('Unknown release action')
if __name__=='__main__':
    try: main()
    except Exception as e:
        print('Release failed: '+str(e),file=sys.stderr);sys.exit(1)
