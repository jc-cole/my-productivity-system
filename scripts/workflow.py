#!/usr/bin/env python3
"""Local entry point for production operations. Never copies .env or runtime."""
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time
import io
import tarfile
import uuid
import urllib.request
import urllib.error
from datetime import datetime, timezone
from contextlib import contextmanager
from release_common import SERVICES, STATE_FILES, digest_files

ROOT = Path(__file__).resolve().parents[1]
settings = {'ssh_destination': 'azureuser@debian-but-lesbian', 'remote_directory': '~/making-progress', 'local_backup_directory': 'backups', 'release_retention': 3, 'health_timeout_seconds': 120}
if (ROOT / '.deploy.json').exists():
    settings.update(json.loads((ROOT / '.deploy.json').read_text()))
ssh = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', settings['ssh_destination']]
remote_dir = settings['remote_directory']
if remote_dir.startswith('~/'):
    remote_dir = '"$HOME"/' + shlex.quote(remote_dir[2:])
elif remote_dir.startswith('/'):
    remote_dir = shlex.quote(remote_dir)
else:
    raise SystemExit('remote_directory must start with ~/ or /')
def call(*args, **kwargs):
    kwargs.setdefault('check', True)
    return subprocess.run(args, cwd=ROOT, **kwargs)
def remote(command, **kwargs):
    return call(*ssh, 'cd -- ' + remote_dir + ' && ' + command, **kwargs)
def build():
    remote_arch = remote('uname -m', capture_output=True, text=True).stdout.strip()
    local_arch = subprocess.check_output(['docker', 'info', '--format', '{{.Architecture}}'], text=True).strip()
    aliases = {'x86_64': 'amd64', 'aarch64': 'arm64'}
    if aliases.get(remote_arch, remote_arch) != aliases.get(local_arch, local_arch):
        raise SystemExit(f'Architecture mismatch: local {local_arch}, remote {remote_arch}')
    start = time.monotonic()
    call('docker', 'build', '-t', 'making-progress-planner:1.0.0', '.')
    call('docker', 'build', '-f', 'deploy/Dockerfile.radicale', '-t', 'making-progress-radicale:3.9.2', '.')
    print(f'Images built in {time.monotonic()-start:.1f}s; architecture {remote_arch}', flush=True)
def backup():
    directory = Path(settings['local_backup_directory']).expanduser()
    if not directory.is_absolute(): directory = ROOT / directory
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    directory.chmod(0o700)
    result = remote('.venv/bin/python scripts/backup.py', capture_output=True, text=True)
    name = Path(result.stdout.strip().splitlines()[-1]).name
    if not name.startswith('making-progress-') or not name.endswith('.tar.gz'):
        raise RuntimeError('Unexpected backup name')
    digest = remote('sha256sum ' + shlex.quote('backups/' + name), capture_output=True, text=True).stdout.split()[0]
    target = directory / name
    partial = target.with_suffix(target.suffix + '.partial')
    if target.exists() or partial.exists(): raise RuntimeError('Backup destination already exists')
    os.umask(0o077)
    with partial.open('xb') as f:
        remote('cat -- ' + shlex.quote('backups/' + name), stdout=f)
    h = hashlib.sha256()
    with partial.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''): h.update(block)
    if h.hexdigest() != digest:
        partial.unlink()
        raise RuntimeError('Backup checksum mismatch')
    partial.replace(target)
    print(f'Backup verified: {target} ({target.stat().st_size:,} bytes)', flush=True)

# Explicit allowlist: no .env, runtime, backups, or arbitrary working files.
RELEASE_FILES = ('compose.yaml', '.env.example', 'deploy/radicale.conf', 'deploy/state-version',
    'scripts/backup.py', 'scripts/bootstrap.py', 'scripts/restore.py',
    'deploy/tunnel/mcp-launch.py', 'deploy/tunnel/configure.py',
    'deploy/tunnel/making-progress-tunnel.service', 'backend/mp/__init__.py',
    'backend/mp/mcp_server.py', 'backend/mp/mcp_readonly.py')

def captured_remote(command):
    return remote(command, capture_output=True, text=True).stdout.strip()

@contextmanager
def deployment_lock():
    # flock lives in a dedicated SSH session, so it releases on disconnect.
    command='cd -- '+remote_dir+" && flock -n .deploy.lock sh -c 'echo LOCKED; cat >/dev/null'"
    proc=subprocess.Popen([*ssh,command],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        if proc.stdout.readline().strip()!='LOCKED':
            raise RuntimeError('Another deployment or backup holds the remote lock, or SSH failed')
        yield
        if proc.poll() is not None: raise RuntimeError('Deployment lock connection was lost')
    finally:
        if proc.stdin: proc.stdin.close()
        try: proc.wait(timeout=5)
        except subprocess.TimeoutExpired: proc.terminate();proc.wait()

def remote_helper(action, rid=None, extra=None, output=False):
    if rid is None:
        helper='.releases/tool/release_remote.py'
    else:
        helper='.releases/staging-'+rid+'/release_remote.py'
    command='.venv/bin/python '+shlex.quote(helper)+' '+shlex.quote(action)
    if rid is not None: command+=' '+shlex.quote(rid)
    if extra is not None: command+=' '+shlex.quote(str(extra))
    result=remote(command,capture_output=output,text=True,check=not output)
    if output and result.returncode:
        raise RuntimeError((result.stdout+'\n'+result.stderr).strip() or 'Remote release operation failed')
    return result.stdout.strip() if output else ''

def source_snapshot():
    # Detect relevant edits made while tests/builds are running.
    paths=[ROOT/name for name in RELEASE_FILES]+[ROOT/'Dockerfile',ROOT/'requirements.lock',ROOT/'requirements-radicale.lock',ROOT/'deploy/Dockerfile.radicale']
    for directory in ('backend','frontend','scripts','tests','deploy'):
        paths += [p for p in (ROOT/directory).rglob('*') if p.is_file() and not p.is_symlink() and not any(x in p.parts for x in ('node_modules','dist','__pycache__'))]
    h=hashlib.sha256()
    for p in sorted(set(paths)):
        h.update(str(p.relative_to(ROOT)).encode()+b'\0');h.update(p.read_bytes());h.update(b'\0')
    return h.hexdigest()

def image_spec(service):
    # Compose source has one image at four-space indentation per service.
    import re
    section=None
    for line in (ROOT/'compose.yaml').read_text().splitlines():
        m=re.match(r'^  ([a-z][a-z0-9_-]*):\s*$',line)
        if m: section=m.group(1)
        if section==service:
            m=re.match(r'^    image:\s*(\S+)\s*$',line)
            if m: return m.group(1).strip('"\'')
    raise RuntimeError('Missing image reference for '+service)

def inspect_local(ref):
    return json.loads(subprocess.check_output(['docker','image','inspect',ref],text=True))[0]

def inspect_remote(ref):
    result=remote('docker image inspect '+shlex.quote(ref),capture_output=True,text=True,check=False)
    return json.loads(result.stdout)[0] if result.returncode==0 else None

def equivalent(a,b):
    # Docker versions differ in whether they serialize absent OCI defaults.
    # Compare all non-default runtime config and the uncompressed layer hashes.
    def normalized(value):
        if isinstance(value,dict):
            return {k:normalized(v) for k,v in value.items() if v is not None and v is not False and v != '' and v != [] and v != {}}
        if isinstance(value,list): return [normalized(v) for v in value]
        return value
    return all(normalized(a.get(k))==normalized(b.get(k)) for k in ('Architecture','Os','RootFS','Config'))

def current_remote_images():
    values={}
    for name in SERVICES:
        cid=captured_remote('docker compose ps -q '+name)
        if not cid: raise RuntimeError('Remote service is not running: '+name)
        values[name]=captured_remote("docker inspect --format '{{.Image}}' "+shlex.quote(cid))
    return values

def find_managed_image(service, local):
    refs=captured_remote("docker image ls --format '{{.Repository}}:{{.Tag}}'").splitlines()
    prefix='making-progress-release-'+service+':'
    for ref in refs:
        if ref.startswith(prefix):
            image=inspect_remote(ref)
            if image and equivalent(local,image): return image['Id']
    return None

def transfer_image(service,image):
    # A unique temporary tag cannot overwrite the tag used by production.
    # Docker may assign a different local ID after loading on another engine.
    start=time.monotonic(); tag='making-progress-transfer-'+service+':'+uuid.uuid4().hex
    print('Transferring '+service+' image...',flush=True)
    call('docker','tag',image,tag)
    try:
        saved=subprocess.Popen(['docker','save',tag],stdout=subprocess.PIPE,cwd=ROOT)
        compressed=subprocess.Popen(['gzip','-1'],stdin=saved.stdout,stdout=subprocess.PIPE)
        saved.stdout.close()
        try: loader=subprocess.run([*ssh,'docker load'],stdin=compressed.stdout,check=False)
        finally: compressed.stdout.close()
        comp_code=compressed.wait();save_code=saved.wait()
        if loader.returncode or comp_code or save_code: raise RuntimeError('Image transfer failed')
        loaded=inspect_remote(tag)
        if not loaded or not equivalent(inspect_local(image),loaded): raise RuntimeError('Transferred image content did not match the local image')
        print(f'{service} image transfer: {time.monotonic()-start:.1f}s',flush=True)
        return loaded['Id'],tag
    finally:
        subprocess.run(['docker','image','rm','--no-prune',tag],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=False)

def stage_release(rid,metadata):
    files={name:ROOT/name for name in RELEASE_FILES}
    files['compose.source.yaml']=ROOT/'compose.yaml'
    files['release_common.py']=ROOT/'scripts/release_common.py'
    files['release_remote.py']=ROOT/'scripts/release_remote.py'
    data=io.BytesIO()
    with tarfile.open(fileobj=data,mode='w:gz') as tar:
        for name,path in files.items():
            if not path.is_file() or path.is_symlink(): raise RuntimeError('Missing or unsafe deployment file: '+name)
            tar.add(path,arcname=name,recursive=False)
        blob=(json.dumps(metadata,sort_keys=True)+'\n').encode()
        info=tarfile.TarInfo('metadata.json');info.mode=0o600;info.size=len(blob);tar.addfile(info,io.BytesIO(blob))
    target='.releases/staging-'+rid
    remote('umask 077 && mkdir -p .releases && mkdir '+shlex.quote(target)+' && tar -xzf - -C '+shlex.quote(target),input=data.getvalue())

def install_tool(rid):
    # A non-secret copy supports status, endpoint checks and rollback outside a staging directory.
    remote('mkdir -p .releases/tool && cp '+shlex.quote('.releases/staging-'+rid+'/release_remote.py')+' '+shlex.quote('.releases/staging-'+rid+'/release_common.py')+' .releases/tool/')

def external_health(urls):
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*args,**kwargs): return None
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    expected=({401},{200,301,302,307,308},{200,207,301,302,307,308,401})
    suffix=('/api/config','/','/.well-known/caldav')
    for url,path,allowed in zip(urls,suffix,expected):
        try:
            try:
                with opener.open(url.rstrip('/')+path,timeout=10) as response: status=response.status
            except urllib.error.HTTPError as exc: status=exc.code
            if status not in allowed: raise RuntimeError('Unexpected HTTPS status '+str(status))
        except (OSError,ValueError,RuntimeError) as exc:
            raise RuntimeError('Tailscale HTTPS verification failed; no automatic rollback was attempted: '+str(exc)) from None
    print('All three Tailscale HTTPS endpoints responded.',flush=True)

def deploy():
    start=time.monotonic(); before=source_snapshot()
    with deployment_lock():
        print('Checking production connectivity and prerequisites...',flush=True)
        remote('test -f .env && test -d runtime && test -x .venv/bin/python && docker compose version >/dev/null && command -v tailscale >/dev/null && command -v flock >/dev/null')
        print('Running tests...',flush=True)
        call(sys.executable,'scripts/check.py')
        build()
        if source_snapshot()!=before: raise RuntimeError('Deployment files changed during testing/build; retry')
        active=current_remote_images()
        names={'planner':'making-progress-planner:1.0.0','radicale':'making-progress-radicale:3.9.2','vikunja':image_spec('vikunja')}
        try: inspect_local(names['vikunja'])
        except subprocess.CalledProcessError: call('docker','pull',names['vikunja'])
        images={}
        transfer_tags=[]
        for service in SERVICES:
            local=inspect_local(names[service]); running=inspect_remote(active[service])
            if running and equivalent(local,running):
                images[service]=active[service];print(service+': running image matches; no transfer',flush=True)
            else:
                existing=inspect_remote(local['Id'])
                match=existing['Id'] if existing else find_managed_image(service,local)
                if match:
                    images[service]=match;print(service+': image already on VM; no transfer',flush=True)
                else:
                    images[service],tag=transfer_image(service,local['Id']);transfer_tags.append(tag)
        git=subprocess.run(['git','rev-parse','HEAD'],cwd=ROOT,capture_output=True,text=True)
        commit=git.stdout.strip() if git.returncode==0 else None
        dirty=subprocess.run(['git','status','--porcelain','--untracked-files=normal'],cwd=ROOT,capture_output=True,text=True)
        if dirty.returncode: raise RuntimeError('Cannot determine Git working-tree state')
        rid=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex[:12]
        metadata={'id':rid,'timestamp':datetime.now(timezone.utc).isoformat(),'git_commit':commit,
                  'dirty':bool(dirty.stdout.strip()),'images':images,'state_hash':digest_files(ROOT,STATE_FILES),
                  'configuration_hash':digest_files(ROOT,RELEASE_FILES), 'force_state_change':os.environ.get('MP_STATE_CHANGE')=='1'}
        print('Release '+rid+(' (modified working tree)' if metadata['dirty'] else ' (clean commit)'),flush=True)
        stage_release(rid,metadata);install_tool(rid)
        urls=json.loads(remote_helper('endpoints',output=True))
        external_health(urls)
        first=remote('test -f .releases/current.json',check=False).returncode!=0
        if not first:
            pointer=json.loads(captured_remote('cat .releases/current.json'))
            first=pointer.get('current')=='baseline' and not pointer.get('previous')
        prepared=json.loads(remote_helper('prepare',rid,output=True).splitlines()[-1])
        for tag in transfer_tags:
            remote('docker image rm --no-prune '+shlex.quote(tag),capture_output=True,text=True,check=False)
        if first or not prepared['rollback_safe']:
            print('Taking a consistent pre-deployment backup; state compatibility is not established.' if not prepared['rollback_safe'] else 'Taking the first managed-deployment backup.',flush=True)
            backup()
        before_containers={name:captured_remote('docker compose ps -q '+name) for name in SERVICES}
        apply_start=time.monotonic()
        result=remote_helper('activate',rid,settings['health_timeout_seconds'],output=True)
        print(result,flush=True)
        if 'NO_CHANGE' in result and first:
            remote_helper('commit',rid,settings['release_retention'])
            external_health(urls)
            print(f'Baseline release {rid} recorded without restarting services. Total {time.monotonic()-start:.1f}s',flush=True)
            return
        if 'NO_CHANGE' in result:
            remote('.venv/bin/python .releases/staging-'+rid+'/release_remote.py discard '+rid)
            print(f'Already current; no services restarted. Total {time.monotonic()-start:.1f}s',flush=True)
            return
        remote_helper('commit',rid,settings['release_retention'])
        elapsed=time.monotonic()-apply_start
        after_containers={name:captured_remote('docker compose ps -q '+name) for name in SERVICES}
        recreated=[name for name in SERVICES if before_containers[name]!=after_containers[name]]
        print(f'Application/health phase: {elapsed:.1f}s; recreated: '+(', '.join(recreated) if recreated else 'none'),flush=True)
        external_health(urls)
        print(f'Deployed {rid} in {time.monotonic()-start:.1f}s.',flush=True)

def do_rollback():
    with deployment_lock():
        # The current release or Serve configuration may be unhealthy; attempt recovery first.
        remote('.venv/bin/python .releases/tool/release_remote.py rollback '+str(int(settings['health_timeout_seconds'])))
        urls=json.loads(remote_helper('endpoints',output=True))
        external_health(urls)

def main():
    action = sys.argv[1]
    if action == 'build': build()
    elif action == 'backup':
        with deployment_lock(): backup()
    elif action == 'status':
        if remote('test -f .releases/tool/release_remote.py',check=False).returncode == 0:
            remote('.venv/bin/python .releases/tool/release_remote.py status')
        else:
            remote('docker compose ps; docker stats --no-stream --format "{{.Name}} {{.CPUPerc}} {{.MemUsage}}" $(docker compose ps -q); free -h; df -h .; tailscale serve status')
    elif action == 'logs':
        service = sys.argv[2:]
        if len(service) > 1 or (service and service[0] not in ('planner','vikunja','radicale')): raise SystemExit('Unknown service')
        remote('docker compose logs --tail=100 -f' + (' ' + service[0] if service else ''))
    elif action == 'deploy': deploy()
    elif action == 'rollback': do_rollback()
    else: raise SystemExit('Unknown operation')
if __name__ == '__main__':
    try: main()
    except (subprocess.CalledProcessError, OSError, ValueError, RuntimeError) as e:
        print(f'Workflow failed: {e}', file=sys.stderr)
        sys.exit(1)
