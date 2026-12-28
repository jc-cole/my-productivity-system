"""Privileged helper sent over SSH as code; secrets arrive only via stdin."""
import json, os, pathlib, re, secrets, subprocess, sys, time, urllib.error, urllib.request

os.umask(0o077)
mode=sys.argv[1]; root=pathlib.Path(sys.argv[2]).resolve(); data=json.load(sys.stdin)
planner=root/'runtime/planner'
if not (root/'.env').is_file() or not planner.is_dir() or planner.is_symlink(): raise SystemExit('Deployment runtime is unavailable')
owner=planner.stat()
root_secret=pathlib.Path('/etc/making-progress-tunnel/planner-write')
unit_dir=pathlib.Path('/etc/systemd/system/making-progress-tunnel.service.d')
dropin=unit_dir/'20-planner-write.conf'

def atomic(path,value,uid=0,gid=0):
    temp=path.with_name(path.name+'.new-'+secrets.token_hex(8))
    fd=os.open(temp,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    try:
        with os.fdopen(fd,'w') as out: out.write(value+'\n')
        os.chown(temp,uid,gid);os.replace(temp,path)
    finally: temp.unlink(missing_ok=True)

def systemctl(*args): subprocess.run(['systemctl',*args],check=True,stdout=subprocess.DEVNULL)

def verify_tunnel():
    for _ in range(30):
        ready=subprocess.run(['curl','--fail','--silent','--unix-socket','/run/making-progress-tunnel/health.sock','http://localhost/readyz'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        if ready.returncode==0: break
        time.sleep(1)
    else: raise RuntimeError('Tunnel did not become ready')
    probe='''
import asyncio, sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
async def main():
    env={'CREDENTIALS_DIRECTORY':'/run/credentials/making-progress-tunnel.service'}
    async with stdio_client(StdioServerParameters(command=sys.executable,args=['/opt/making-progress-tunnel/mcp-launch.py'],env=env)) as (r,w):
        async with ClientSession(r,w) as c:
            await c.initialize()
            tools={t.name:t for t in (await c.list_tools()).tools}
            names={'create_task','update_task','complete_task','reopen_task','set_focus','set_estimate','schedule_session','move_session','create_event','update_event','update_planning_note'}
            if not names.issubset(tools) or any(tools[n].annotations.read_only_hint for n in names): raise RuntimeError('write tools unavailable')
            if any('delete' in n for n in tools): raise RuntimeError('unexpected delete tool')
            if (await c.call_tool('get_planning_context',{})).is_error: raise RuntimeError('planner read failed')
asyncio.run(main())
'''
    result=subprocess.run(['sudo','-n','-u','mp-tunnel','/opt/making-progress-tunnel/venv/bin/python','-c',probe],capture_output=True,timeout=15)
    if result.returncode: raise RuntimeError('Tunnel tool discovery failed')

def verify_roles(port,write_token):
    base='http://127.0.0.1:'+port
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    def status(method,path,token,body=None):
        request=urllib.request.Request(base+path,data=body,method=method,headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
        try:
            with opener.open(request,timeout=5) as response: return response.status
        except urllib.error.HTTPError as exc: return exc.code
    read_token=pathlib.Path('/etc/making-progress-tunnel/planner-read').read_text().strip()
    if status('GET','/api/config',write_token)!=200: raise RuntimeError('Scoped credential cannot authenticate')
    if status('POST','/api/ai/tasks',read_token,b'{}')!=403: raise RuntimeError('Read-only credential was not denied')
    if status('DELETE','/api/sessions/mp-'+'0'*64+'?etag=x',write_token)!=403: raise RuntimeError('Scoped credential can access a prohibited operation')

if mode=='disable':
    (planner/'chatgpt-write-token').unlink(missing_ok=True)
    dropin.unlink(missing_ok=True)
    systemctl('daemon-reload')
    systemctl('restart','making-progress-tunnel.service')
    root_secret.unlink(missing_ok=True)
    print('ChatGPT writes disabled; read-only access remains enabled.')
elif mode=='enable':
    if (planner/'chatgpt-write-token').exists() or root_secret.exists() or dropin.exists():
        raise SystemExit('Write configuration already exists; disable it before rotating')
    port='8080'
    for line in (root/'.env').read_text().splitlines():
        if line.lstrip().startswith('DASHBOARD_PORT='):
            match=re.fullmatch(r"\s*DASHBOARD_PORT=['\"]?([0-9]+)['\"]?\s*",line)
            if not match: raise SystemExit('Invalid planner port')
            port=match.group(1)
    if not port.isdigit() or not 1<=int(port)<=65535: raise SystemExit('Invalid planner port')
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open('http://127.0.0.1:'+port+'/openapi.json',timeout=5) as r: schema=json.load(r)
    if not {'/api/ai/tasks','/api/ai/events','/api/ai/note'}.issubset(schema.get('paths',{})):
        raise SystemExit('Deploy and verify the scoped-write planner before enabling writes')
    token=secrets.token_urlsafe(48)
    unit_dir.mkdir(mode=0o755,parents=True,exist_ok=True)
    try:
        atomic(root_secret,token)
        atomic(planner/'chatgpt-write-token',token,owner.st_uid,owner.st_gid)
        atomic(dropin,'[Service]\nLoadCredential=planner-write:/etc/making-progress-tunnel/planner-write')
        systemctl('daemon-reload');systemctl('restart','making-progress-tunnel.service')
        systemctl('is-active','--quiet','making-progress-tunnel.service')
        verify_tunnel()
        verify_roles(port,token)
    except Exception:
        (planner/'chatgpt-write-token').unlink(missing_ok=True)
        dropin.unlink(missing_ok=True);root_secret.unlink(missing_ok=True)
        subprocess.run(['systemctl','daemon-reload'],check=False,stdout=subprocess.DEVNULL)
        subprocess.run(['systemctl','restart','making-progress-tunnel.service'],check=False,stdout=subprocess.DEVNULL)
        raise
    print('ChatGPT scoped writes enabled. Refresh tool discovery in ChatGPT.')
