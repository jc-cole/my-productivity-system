#!/usr/bin/env python3
"""Run with the project venv. Creates only this repository's local stack/data."""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import time
import pty
import select
import termios
import bcrypt
import caldav
import httpx
from dotenv import dotenv_values

ROOT=Path(__file__).resolve().parents[1]
os.chdir(ROOT)
os.umask(0o077)
parser=argparse.ArgumentParser();parser.add_argument('--configure-only',action='store_true');args=parser.parse_args()

def compose(*args,**kw):return subprocess.run(['docker','compose',*args],check=True,**kw)
def create_account(password):
    # Vikunja's supported CLI reads passwords from a terminal, not a pipe.
    # Supply a private PTY so the secret never enters argv, logs, or output.
    master,slave=pty.openpty()
    attrs=termios.tcgetattr(slave);attrs[3] &= ~termios.ECHO;termios.tcsetattr(slave,termios.TCSANOW,attrs)
    command=['docker','compose','run','--rm','--no-deps','vikunja','user','create','--username','progress','--email','progress@localhost.invalid']
    process=subprocess.Popen(command,stdin=slave,stdout=slave,stderr=slave,start_new_session=True)
    os.close(slave);buffer=b'';sent=0;deadline=time.monotonic()+90
    try:
        while process.poll() is None:
            if time.monotonic()>deadline:
                process.terminate();raise RuntimeError('Account bootstrap timed out')
            if not select.select([master],[],[],1)[0]:continue
            try: chunk=os.read(master,4096)
            except OSError:break
            buffer+=chunk
            prompt=b'Enter Password:' if sent==0 else b'Confirm Password:'
            if sent<2 and prompt in buffer:
                os.write(master,password.encode()+b'\n');sent+=1;buffer=b''
        if process.wait(timeout=10)!=0:raise RuntimeError('Account creation failed; inspect service health and rerun bootstrap')
    finally:os.close(master)

def save(values):
    # Single quotes protect bcrypt's dollar signs from Compose interpolation.
    tmp=ROOT/'.env.tmp';tmp.write_text(''.join(f"{k}='{v}'\n" for k,v in values.items()));os.chmod(tmp,0o600);tmp.replace(ROOT/'.env')
for path in ['vikunja/db','vikunja/files','radicale','planner','caddy/data','caddy/config','secrets']:
    p=ROOT/'runtime'/path;p.mkdir(parents=True,exist_ok=True);p.chmod(0o700)
if os.getuid()==0: raise SystemExit('Run bootstrap as an ordinary Docker-enabled user, not root.')
if not (ROOT/'.env').exists():
    password=secrets.token_urlsafe(24)
    values=dict(dotenv_values(ROOT/'.env.example'))
    values.update(LOCAL_UID=str(os.getuid()),LOCAL_GID=str(os.getgid()),VIKUNJA_JWT_SECRET=secrets.token_hex(32),CALENDAR_PASSWORD=secrets.token_urlsafe(32),DASHBOARD_PASSWORD_HASH=bcrypt.hashpw(password.encode(),bcrypt.gensalt()).decode(),API_READ_TOKEN=secrets.token_urlsafe(40),API_WRITE_TOKEN=secrets.token_urlsafe(40),VIKUNJA_TOKEN='')
    save(values)
    (ROOT/'runtime/secrets/first-login.json').write_text(json.dumps({'username':'progress','dashboard_password':password,'vikunja_password':secrets.token_urlsafe(24)},indent=2)+'\n')
values=dict(dotenv_values(ROOT/'.env'))
users=ROOT/'runtime/secrets/radicale.users'
if not users.exists(): users.write_text(values['CALENDAR_USER']+':'+bcrypt.hashpw(values['CALENDAR_PASSWORD'].encode(),bcrypt.gensalt()).decode()+'\n')
if args.configure_only:
    print('Local credentials generated in ignored .env and runtime/secrets/first-login.json. Run again without --configure-only to initialize.');raise SystemExit()
compose('up','-d',*(['--build'] if not os.environ.get('MP_SKIP_BUILD') else ['--no-build']),'vikunja','radicale')
# Internal bootstrap accesses services from a disposable container, never binds upstream ports publicly.
credentials=json.loads((ROOT/'runtime/secrets/first-login.json').read_text())
compose('run','--rm','--no-deps','-T','vikunja','user','list',stdout=subprocess.DEVNULL)
# Use supported CLI on every rerun only if the exact username is absent.
users_out=subprocess.check_output(['docker','compose','run','--rm','--no-deps','-T','vikunja','user','list'],text=True)
if 'progress' not in users_out:
    create_account(credentials['vikunja_password'])
# Bootstrap script inside the planning image; secrets sent over stdin, not container args.
if not os.environ.get('MP_SKIP_BUILD'): compose('build','planner')
bootstrap_code='''
import os,json,time,httpx,caldav
from datetime import datetime,timedelta,timezone
from pathlib import Path
client=httpx.Client(base_url=os.environ['VIKUNJA_URL']+'/api/v1',timeout=15)
credentials=json.loads(input())
for i in range(30):
 try:
  r=client.post('/login',json={'username':'progress','password':credentials['vikunja_password']});r.raise_for_status();break
 except Exception:
  if i==29:raise
  time.sleep(1)
client.headers['Authorization']='Bearer '+r.json()['token']
projects=client.get('/projects',params={'per_page':100}).json()
inbox=next((p for p in projects if p['title']=='Inbox'),None)
if inbox is None:
 r=client.put('/projects',json={'title':'Inbox'});r.raise_for_status();inbox=r.json()
# Find existing named token to avoid token sprawl. Its secret is only returned once.
saved=Path('/data/bootstrap-token.json')
token=os.environ.get('VIKUNJA_TOKEN','') or (json.loads(saved.read_text())['token'] if saved.exists() else '')
if not token:
 r=client.put('/tokens',json={'title':'Making Progress backend','expires_at':(datetime.now(timezone.utc)+timedelta(days=365)).isoformat(),'permissions':{'tasks':['read_all','read_one','create','update'],'projects':['read_all','read_one']}});r.raise_for_status();token=r.json()['token'];saved.write_text(json.dumps({'token':token}));saved.chmod(0o600)
dav=caldav.DAVClient(url=os.environ['RADICALE_URL'],username=os.environ['CALENDAR_USER'],password=os.environ['CALENDAR_PASSWORD'],timeout=15)
principal=dav.principal();existing={str(c.url).rstrip('/').split('/')[-1] for c in principal.calendars()}
for name,cid in [('Personal','personal'),('Work Sessions','work-sessions')]:
 if cid not in existing: principal.make_calendar(name=name,cal_id=cid,supported_calendar_component_set=['VEVENT'])
print(json.dumps({'VIKUNJA_TOKEN':token,'INBOX_PROJECT':str(inbox['id'])}))
'''
result=subprocess.run(['docker','compose','run','--rm','--no-deps','-T','planner','python','-c',bootstrap_code],input=json.dumps(credentials)+'\n',text=True,capture_output=True)
if result.returncode:
    print(result.stderr[-2000:]);raise SystemExit('Bootstrap failed; fix the error then rerun. Existing data is preserved.')
values.update(json.loads(result.stdout.strip().splitlines()[-1]));save(values)
# One-shot ownership initialization also handles data from an older root-run Caddy.
compose('run','--rm','--no-deps','--user','0','--entrypoint','chown','caddy','-R',str(os.getuid())+':'+str(os.getgid()),'/data','/config')
compose('up','-d')
print('Ready: '+values['PUBLIC_ORIGIN']+'\nFirst-login credentials: runtime/secrets/first-login.json\nCalDAV password and machine tokens: .env (keep private).')
