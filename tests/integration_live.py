"""Explicit disposable-stack integration harness; never run against personal data.
Usage: MP_TEST_ROOT=/tmp/mp-validation .venv/bin/python tests/integration_live.py
"""
import asyncio
from datetime import datetime, timedelta, timezone
import json
import os
import secrets
from pathlib import Path
import sys
import uuid
import httpx
import caldav
from dotenv import dotenv_values
from icalendar import Calendar
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

root=Path(os.environ['MP_TEST_ROOT']).resolve()
if not str(root).startswith('/tmp/mp-'): raise SystemExit('Use a disposable /tmp/mp-* stack only')
s=dict(dotenv_values(root/'.env'))
base=s['PUBLIC_ORIGIN'];davbase='http://localhost:'+s['CALENDAR_PORT'];vikbase=s['VIKUNJA_PUBLIC_URL']
client=httpx.Client(base_url=base,headers={'Authorization':'Bearer '+s['API_WRITE_TOKEN']},timeout=60)
def call(method,path,**kw):
    r=client.request(method,'/api'+path,**kw)
    assert r.is_success,(r.status_code,r.text)
    return r.json()

assert httpx.get(base+'/api/config').status_code==401
ro={'Authorization':'Bearer '+s['API_READ_TOKEN']}
assert httpx.post(base+'/api/tasks',headers=ro,json={'title':'must fail'}).status_code==403
assert httpx.get(base+'/api/config',headers=ro).status_code==200
assert httpx.post(vikbase+'/api/v1/register',json={'username':'forbidden','password':'x','email':'x@invalid.test'}).status_code>=400
print('PASS authentication, read-only enforcement, closed registration')

# This harness owns all calendars in the explicitly isolated stack.
cleanup_dav=caldav.DAVClient(url=davbase,username=s['CALENDAR_USER'],password=s['CALENDAR_PASSWORD'],timeout=15)
for collection in cleanup_dav.principal().calendars():
    for event in collection.events(): event.delete()

stamp=uuid.uuid4().hex[:8]
task=call('POST','/tasks',json={'title':'Disposable integration '+stamp,'due_date':'2026-12-20T22:00:00Z'})
tid=task['id']
up=httpx.Client(base_url=vikbase+'/api/v1',headers={'Authorization':'Bearer '+s['VIKUNJA_TOKEN']},timeout=15)
assert up.get(f'/tasks/{tid}').json()['title']==task['title']
call('PATCH',f'/tasks/{tid}',json={'title':'Edited '+stamp})
assert datetime.fromisoformat(up.get(f'/tasks/{tid}').json()['due_date'])==datetime.fromisoformat(task['due_date'])
print('PASS API task creation/edit changes real Vikunja')

# Use fixed future date on the disposable empty server; no personal schedule involved.
start=datetime.fromisoformat('2026-12-14T14:00:00+00:00')
payload={'task_id':tid,'start':start.isoformat(),'duration_minutes':30,'operation_id':'integration-'+stamp}
one=call('POST','/sessions',json=payload)
assert call('POST','/sessions',json=payload)['session_id']==one['session_id']
two=call('POST','/sessions',json={**payload,'start':(start+timedelta(hours=2)).isoformat(),'operation_id':'second-'+stamp})
assert datetime.fromisoformat(up.get(f'/tasks/{tid}').json()['due_date'])==datetime.fromisoformat(task['due_date'])
dav=caldav.DAVClient(url=davbase,username=s['CALENDAR_USER'],password=s['CALENDAR_PASSWORD'],timeout=15)
work=caldav.Calendar(client=dav,url=davbase+s['WORK_CALENDAR_PATH'])
objects=work.search(start=start,end=start+timedelta(days=1),event=True,expand=False)
assert len([e for e in objects if one['session_id'] in e.data])==1
assert any(two['session_id'] in e.data for e in objects)
print('PASS separate CalDAV read, multiple sessions, preserved deadline, duplicate retry')

# External native-client style read/edit, retaining all properties.
url=davbase+s['WORK_CALENDAR_PATH']+one['session_id']+'.ics'
auth=(s['CALENDAR_USER'],s['CALENDAR_PASSWORD'])
r=httpx.get(url,auth=auth);ical=Calendar.from_ical(r.content);e=ical.walk('VEVENT')[0]
e['SUMMARY']='Externally edited '+stamp
e.add('X-NATIVE-CLIENT-PROPERTY','preserve-me')
r2=httpx.put(url,auth=auth,content=ical.to_ical(),headers={'If-Match':r.headers['etag'],'Content-Type':'text/calendar'})
assert r2.is_success,r2.text
params={'start':start.isoformat(),'end':(start+timedelta(days=1)).isoformat()}
agenda=call('GET','/agenda',params=params)
changed=next(e for e in agenda['events'] if e['uid']==one['session_id'])
assert changed['title']=='Externally edited '+stamp
stale=client.patch('/api/sessions/'+one['session_id'],json={'start':(start+timedelta(hours=1)).isoformat(),'duration_minutes':30,'etag':one['etag']})
assert stale.status_code==409
moved=call('PATCH','/sessions/'+one['session_id'],json={'start':(start+timedelta(hours=1)).isoformat(),'duration_minutes':30,'etag':changed['etag']})
assert 'preserve-me' in httpx.get(url,auth=auth).text
call('POST',f'/tasks/{tid}/complete')
assert up.get(f'/tasks/{tid}').json()['done'] is True
assert httpx.get(url,auth=auth).status_code==200
print('PASS external edit refresh, stale ETag rejection, move preserving native properties, completion retains sessions')

# A real recurring calendar object with all-day and transparent behavior across DST.
personal=davbase+'/progress/personal/'
ics='''BEGIN:VCALENDAR\r
VERSION:2.0\r
BEGIN:VEVENT\r
UID:dst-test\r
DTSTART;TZID=America/New_York:20261025T090000\r
DTEND;TZID=America/New_York:20261025T100000\r
RRULE:FREQ=WEEKLY;COUNT=3\r
SUMMARY:DST recurrence\r
END:VEVENT\r
END:VCALENDAR\r
'''
assert httpx.put(personal+'dst.ics',auth=auth,content=ics,headers={'Content-Type':'text/calendar','If-None-Match':'*'}).is_success
r=call('GET','/agenda',params={'start':'2026-10-24T00:00:00Z','end':'2026-11-10T00:00:00Z'})
rec=[e for e in r['events'] if e['uid']=='dst-test']
assert len(rec)==3 and rec[0]['start'].endswith('-04:00') and rec[1]['start'].endswith('-05:00')
busy='''BEGIN:VCALENDAR\r
VERSION:2.0\r
BEGIN:VEVENT\r
UID:day-off\r
DTSTART;VALUE=DATE:20261102\r
DTEND;VALUE=DATE:20261103\r
SUMMARY:Day off\r
END:VEVENT\r
END:VCALENDAR\r
'''
assert httpx.put(personal+'day.ics',auth=auth,content=busy,headers={'Content-Type':'text/calendar'}).is_success
assert call('GET','/free-time',params={'start':'2026-11-02T00:00:00-05:00','end':'2026-11-03T00:00:00-05:00'})['windows']==[]
assert client.post('/api/sessions',json={**payload,'start':'2026-11-02T14:00:00Z','operation_id':'blocked-'+stamp}).status_code==409
print('PASS real CalDAV recurring events, DST offsets, all-day availability and conflict rejection')

# Fixed-offset timestamps must survive an actual CalDAV range search. A
# floating serialization would make the second overlapping creation succeed.
event_payload={'operation_id':'personal-'+stamp,'title':'Disposable personal event',
               'start':'2032-12-25T10:00:00-05:00','end':'2032-12-25T11:00:00-05:00'}
token_path=root/'runtime/planner/chatgpt-write-token'
if token_path.exists(): raise SystemExit('Unexpected scoped credential in disposable stack')
scoped_token=secrets.token_urlsafe(48)
token_path.write_text(scoped_token);token_path.chmod(0o600)
try:
    with httpx.Client(base_url=base,headers={'Authorization':'Bearer '+scoped_token},timeout=60) as scoped:
        first=scoped.post('/api/ai/events',json=event_payload);first.raise_for_status();personal_event=first.json()
        retry=scoped.post('/api/ai/events',json=event_payload);retry.raise_for_status();assert retry.json()['event_id']==personal_event['event_id']
        conflict=scoped.post('/api/ai/events',json={**event_payload,'operation_id':'overlap-'+stamp})
        assert conflict.status_code==409 and conflict.json()['detail']['conflicts']
        edited=scoped.patch('/api/ai/events/'+personal_event['event_id'],json={'etag':personal_event['etag'],'title':'Edited personal event'})
        edited.raise_for_status();assert edited.json()['title']=='Edited personal event'
        assert scoped.delete('/api/sessions/'+one['session_id'],params={'etag':'x'}).status_code==403
        history=scoped.get('/api/activity');history.raise_for_status()
        assert any(item['operation_id']==event_payload['operation_id'] and item['entity_id']==personal_event['event_id'] for item in history.json()['items'])
finally:
    token_path.unlink(missing_ok=True)
print('PASS ordinary event conditional creation, offset-aware conflict detection and editing')

async def mcp():
    env={**os.environ,'PYTHONPATH':str(Path(__file__).resolve().parents[1]/'backend'),'MP_API_URL':base,'MP_API_TOKEN':s['API_WRITE_TOKEN']}
    async with stdio_client(StdioServerParameters(command=sys.executable,args=['-m','mp.mcp_server'],env=env)) as streams:
        async with ClientSession(*streams) as session:
            await session.initialize();tools=await session.list_tools()
            assert len(tools.tools)==11
            assert next(t for t in tools.tools if t.name=='delete_work_session').annotations.destructive_hint
            result=await session.call_tool('get_agenda',params);assert not result.is_error,result
            result=await session.call_tool('create_task',{'title':'MCP disposable '+stamp});assert not result.is_error,result
    env['MP_API_TOKEN']=s['API_READ_TOKEN']
    async with stdio_client(StdioServerParameters(command=sys.executable,args=['-m','mp.mcp_server'],env=env)) as streams:
        async with ClientSession(*streams) as session:
            await session.initialize();result=await session.call_tool('create_task',{'title':'must be denied'});assert result.is_error
asyncio.run(mcp())
print('PASS real MCP SDK stdio handshake/list/read/write and read-only denial')

call('PUT','/note',json={'text':'Persistence check '+stamp})
(root/'test-expected.json').write_text(json.dumps({'task_id':tid,'session_id':two['session_id'],'note':'Persistence check '+stamp,'base':base}))
call('DELETE','/sessions/'+one['session_id'],params={'etag':moved['etag']})
assert client.post('/api/sessions',json=payload).status_code==410
url2=davbase+s['WORK_CALENDAR_PATH']+two['session_id']+'.ics'
r=httpx.get(url2,auth=auth);assert httpx.delete(url2,auth=auth,headers={'If-Match':r.headers['etag']}).is_success
assert not any(e['uid']==two['session_id'] for e in call('GET','/agenda',params=params)['events'])
assert client.post('/api/sessions',json={**payload,'start':(start+timedelta(hours=2)).isoformat(),'operation_id':'second-'+stamp}).status_code==410
print('PASS linked delete and stale native deletion retry handling')
print('ALL LIVE CHECKS PASSED; fixture remains only in disposable stack for recreation/restore checks')
