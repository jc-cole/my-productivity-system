from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import base64
import bcrypt
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from mp.app import create_app
from mp.config import Settings
from mp.upstream import event_rows
from mp.service import Planner

@pytest.fixture
def settings(tmp_path):
    return Settings(_env_file=None,vikunja_token='v'*40,calendar_password='c'*32,metadata_path=str(tmp_path/'meta.sqlite'),dashboard_password_hash=bcrypt.hashpw(b'test-password',bcrypt.gensalt(rounds=4)).decode(),api_read_token='r'*40,api_write_token='w'*40)

def test_auth_and_origin(settings):
    c=TestClient(create_app(settings))
    assert c.get('/api/config').status_code==401
    assert c.put('/api/note',headers={'Authorization':'Bearer '+'r'*40},json={'text':'x'}).status_code==403
    assert c.put('/api/note',headers={'Authorization':'Bearer '+'w'*40},json={'text':'x'}).status_code==200
    basic={'Authorization':'Basic '+base64.b64encode(b'progress:test-password').decode()}
    assert c.put('/api/note',headers=basic,json={'text':'evil'}).status_code==403
    assert c.put('/api/note',headers={**basic,'Origin':'http://evil.test'},json={'text':'evil'}).status_code==403
    assert c.put('/api/note',headers={**basic,'Origin':settings.public_origin},json={'text':'ok'}).status_code==200
    assert c.get('/api/config',headers=basic).headers['cache-control']=='no-store'

def test_search_filters_after_upstream_pagination(settings, monkeypatch):
    from mp.upstream import Vikunja
    class Response:
        def json(self):
            return [{'id':i+1,'done':i % 2 == 0,'project_id':1,'due_date':None} for i in range(100)]
    seen=[]
    api=Vikunja(settings)
    monkeypatch.setattr(api,'request',lambda method,path,**kw: seen.append(kw['params']) or Response())
    result=api.tasks(completed=False,cursor=2,search='work')
    assert len(result['items'])==50 and result['next_cursor']==3
    assert seen[0]['s']=='work' and 'filter' not in seen[0]

def test_chatgpt_credential_scope_revocation_and_activity(settings):
    from pathlib import Path
    credential=Path(settings.metadata_path).parent/'chatgpt-write-token'
    credential.write_text('a'*40)
    app=create_app(settings)
    app.state.planner.tasks.task=lambda task_id: {'id':task_id}
    c=TestClient(app); headers={'Authorization':'Bearer '+'a'*40}
    assert c.patch('/api/tasks/1/local',headers=headers,json={'focus':True}).status_code==200
    assert c.put('/api/note',headers=headers,json={'text':'private fixture'}).status_code==403
    assert c.post('/api/ai/note',headers=headers,json={'text':'first'}).json()=={'text':'first'}
    assert c.post('/api/ai/note',headers=headers,json={'text':'second'}).json()=={'text':'first\nsecond'}
    assert c.post('/api/ai/note',headers=headers,json={'text':'replacement','mode':'replace'}).json()=={'text':'replacement'}
    assert c.delete('/api/sessions/mp-'+'0'*64,headers=headers,params={'etag':'x'}).status_code==403
    activity=c.get('/api/activity',headers=headers).json()['items']
    assert len(activity)==4 and all(item['status']=='success' for item in activity)
    assert activity[0]['previous']=={'length':12} and activity[0]['result']=={'length':11}
    assert activity[-1]['entity_id']=='1' and activity[-1]['result']['focus_day'] is not None
    assert 'private fixture' not in str(activity)
    credential.unlink()
    assert c.patch('/api/tasks/1/local',headers=headers,json={'focus':False}).status_code==401
    assert c.get('/api/note',headers={'Authorization':'Bearer '+'r'*40}).status_code==200

def test_chatgpt_outside_hours_requires_explicit_flag(settings,monkeypatch):
    from pathlib import Path
    (Path(settings.metadata_path).parent/'chatgpt-write-token').write_text('a'*40)
    app=create_app(settings);calls=[]
    def schedule(data):
        calls.append(data)
        return {'session_id':'mp-'+'a'*64,'etag':'etag','task_id':data.task_id,'source':'fixture',
                'start':'2026-12-28T01:00:00Z','end':'2026-12-28T01:30:00Z'}
    monkeypatch.setattr(app.state.planner,'schedule',schedule)
    c=TestClient(app);headers={'Authorization':'Bearer '+'a'*40}
    data={'task_id':1,'start':'2026-12-28T01:00:00Z','duration_minutes':30,'operation_id':'fixture-session'}
    assert c.post('/api/sessions',headers=headers,json=data).status_code==403
    assert c.post('/api/ai/sessions',headers=headers,json=data).status_code==422
    assert c.post('/api/ai/sessions',headers=headers,json={**data,'allow_outside_working_hours':True}).status_code==200
    assert len(calls)==1

def test_repeat_completion_does_not_send_another_upstream_update(settings,monkeypatch):
    app=create_app(settings)
    task={'id':1,'title':'Fixture','project_id':1,'done':True,'due_date':None,'updated':'2026-01-01T00:00:00Z'}
    monkeypatch.setattr(app.state.planner.tasks,'task',lambda task_id:dict(task))
    monkeypatch.setattr(app.state.planner.tasks,'update',lambda *args:pytest.fail('Repeated completion wrote upstream'))
    c=TestClient(app)
    response=c.post('/api/tasks/1/complete',headers={'Authorization':'Bearer '+'w'*40})
    assert response.status_code==200 and response.json()['done'] is True

def test_repeated_reopen_does_not_send_another_upstream_update(settings,monkeypatch):
    from mp.models import TaskUpdate
    from mp.upstream import Vikunja
    api=Vikunja(settings)
    monkeypatch.setattr(api,'task',lambda task_id:{'id':task_id,'done':False})
    monkeypatch.setattr(api,'request',lambda *args,**kwargs:pytest.fail('Repeated reopening wrote upstream'))
    assert api.update(1,TaskUpdate(done=False))['done'] is False

def test_assistant_task_retry_does_not_duplicate(settings, monkeypatch):
    from pathlib import Path
    (Path(settings.metadata_path).parent/'chatgpt-write-token').write_text('a'*40)
    app=create_app(settings); calls=[]
    task={'id':4,'title':'Fixture','project_id':1,'done':False,'due_date':None,'updated':'2026-01-01T00:00:00Z'}
    monkeypatch.setattr(app.state.planner.tasks,'create',lambda data: calls.append(data) or dict(task))
    monkeypatch.setattr(app.state.planner.tasks,'task',lambda task_id:dict(task))
    c=TestClient(app); headers={'Authorization':'Bearer '+'a'*40}
    body={'operation_id':'fixture-create-1','title':'Fixture'}
    assert c.post('/api/ai/tasks',headers=headers,json=body).json()['status']=='success'
    assert c.post('/api/ai/tasks',headers=headers,json=body).json()['task']['id']==4
    assert len(calls)==1
    assert c.post('/api/ai/tasks',headers=headers,json={**body,'title':'Different'}).status_code==409

def test_assistant_project_creation_retry_duplicates_and_auth(settings, monkeypatch):
    from pathlib import Path
    (Path(settings.metadata_path).parent/'chatgpt-write-token').write_text('a'*40)
    app=create_app(settings); tasks=app.state.planner.tasks; created=[]
    project={'id':13,'title':'Fixture','parent_project_id':0,'description':''}
    monkeypatch.setattr(tasks,'projects',lambda cursor:{'items':[], 'next_cursor':None})
    monkeypatch.setattr(tasks,'create_project',lambda data:created.append(data) or project)
    monkeypatch.setattr(tasks,'project',lambda project_id:project)
    client=TestClient(app); body={'operation_id':'project-fixture-1','title':'Fixture'}
    assert client.post('/api/ai/projects',headers={'Authorization':'Bearer '+'r'*40},json=body).status_code==403
    headers={'Authorization':'Bearer '+'a'*40}
    assert client.post('/api/ai/projects',headers=headers,json=body).json()['project']['id']==13
    assert client.post('/api/ai/projects',headers=headers,json=body).json()['project']['id']==13
    assert len(created)==1
    assert client.post('/api/ai/projects',headers=headers,json={**body,'title':'Other'}).status_code==409
    monkeypatch.setattr(tasks,'projects',lambda cursor:{'items':[project], 'next_cursor':None})
    duplicate=client.post('/api/ai/projects',headers=headers,json={**body,'operation_id':'project-fixture-2','title':'fixture'})
    assert duplicate.status_code==409 and duplicate.json()['detail']['candidates'][0]['id']==13
    assert len(created)==1
    assert any(row['entity_id']=='13' for row in client.get('/api/activity',headers=headers).json()['items'])

def test_assistant_project_uncertain_creation_not_repeated(settings,monkeypatch):
    from pathlib import Path
    (Path(settings.metadata_path).parent/'chatgpt-write-token').write_text('a'*40)
    app=create_app(settings); tasks=app.state.planner.tasks; calls=[]
    monkeypatch.setattr(tasks,'projects',lambda cursor:{'items':[],'next_cursor':None})
    def uncertain(data):
        calls.append(data)
        raise HTTPException(503,'Uncertain')
    monkeypatch.setattr(tasks,'create_project',uncertain)
    client=TestClient(app); headers={'Authorization':'Bearer '+'a'*40}; body={'operation_id':'project-fixture-3','title':'Fixture'}
    assert client.post('/api/ai/projects',headers=headers,json=body).status_code==503
    assert client.post('/api/ai/projects',headers=headers,json=body).status_code==409
    assert len(calls)==1

def test_assistant_uncertain_task_create_is_not_repeated(settings,monkeypatch):
    from pathlib import Path
    (Path(settings.metadata_path).parent/'chatgpt-write-token').write_text('a'*40)
    app=create_app(settings); calls=[]
    def unavailable(data):
        calls.append(data)
        raise HTTPException(503,'Uncertain')
    monkeypatch.setattr(app.state.planner.tasks,'create',unavailable)
    c=TestClient(app); headers={'Authorization':'Bearer '+'a'*40}; body={'operation_id':'fixture-create-2','title':'Fixture'}
    assert c.post('/api/ai/tasks',headers=headers,json=body).status_code==503
    assert c.post('/api/ai/tasks',headers=headers,json=body).status_code==409
    assert len(calls)==1

def test_personal_event_idempotency_etag_and_property_preservation(settings,monkeypatch):
    import httpx
    from icalendar import Calendar
    from mp.models import PersonalEventCreate, PersonalEventUpdate
    p=Planner(settings); objects={}; puts=[]
    monkeypatch.setattr(p.cal,'agenda',lambda a,b:{'events':[],'errors':[],'complete':True,'refreshed_at':'now'})
    def remote(method,event_id,**kwargs):
        if method=='GET':
            return httpx.Response(200,content=objects[event_id],headers={'etag':'"v1"'}) if event_id in objects else httpx.Response(404)
        assert method=='PUT'
        if event_id not in objects: assert kwargs['headers']['If-None-Match']=='*'
        else: assert kwargs['headers']['If-Match']=='"v1"'
        objects[event_id]=kwargs['content']; puts.append(event_id)
        return httpx.Response(201)
    monkeypatch.setattr(p.cal,'personal_request',remote)
    data=PersonalEventCreate(operation_id='event-fixture-1',title='Fixture',start='2026-03-08T01:30:00-05:00',end='2026-03-08T03:30:00-04:00')
    first=p.create_personal_event(data)
    assert first['start']=='2026-03-08T06:30:00+00:00' and first['end']=='2026-03-08T07:30:00+00:00'
    assert p.create_personal_event(data)==first and len(puts)==1
    calendar=Calendar.from_ical(objects[first['event_id']]);calendar.walk('VEVENT')[0].add('X-UNRELATED','keep')
    objects[first['event_id']]=calendar.to_ical()
    result=p.update_personal_event(first['event_id'],PersonalEventUpdate(etag='"v1"',title='Renamed'))
    assert result['title']=='Renamed' and str(Calendar.from_ical(objects[first['event_id']]).walk('VEVENT')[0]['X-UNRELATED'])=='keep'
    with pytest.raises(HTTPException) as exc:p.update_personal_event(first['event_id'],PersonalEventUpdate(etag='old',title='Lost'))
    assert exc.value.status_code==409

def test_personal_event_rejects_conflicts_outage_and_unsafe_ids(settings,monkeypatch):
    from mp.models import PersonalEventCreate
    p=Planner(settings)
    data=PersonalEventCreate(operation_id='event-fixture-2',title='Fixture',start_date='2026-11-01',end_date='2026-11-02')
    _,_,start,end=p.personal_interval(data)
    assert (end-start).total_seconds()==25*3600
    utc_data=PersonalEventCreate(operation_id='event-fixture-3',title='UTC fixture',start='2026-03-08T06:30:00Z',end='2026-03-08T07:30:00Z')
    assert p.personal_interval(utc_data)[2].isoformat()=='2026-03-08T06:30:00+00:00'
    nonexistent=PersonalEventCreate(operation_id='event-fixture-4',title='DST fixture',start='2026-03-08T02:30:00-05:00',end='2026-03-08T04:00:00-04:00')
    with pytest.raises(HTTPException):p.personal_interval(nonexistent)
    monkeypatch.setattr(p.cal,'agenda',lambda a,b:{'events':[{'busy':True,'start':'2026-11-01T14:00:00Z','end':'2026-11-01T15:00:00Z'}],'complete':True,'errors':[]})
    with pytest.raises(HTTPException) as exc:p.personal_conflicts(start,end)
    assert exc.value.status_code==409
    monkeypatch.setattr(p.cal,'agenda',lambda a,b:{'events':[],'complete':False,'errors':[]})
    with pytest.raises(HTTPException) as exc:p.personal_conflicts(start,end)
    assert exc.value.status_code==503
    from mp.upstream import event_identifier
    for path in ('/progress/work-sessions/example.ics','/progress/personal/../other.ics','/elsewhere/example.ics'):
        with pytest.raises(HTTPException):p.cal.personal_event_url(event_identifier(path))

def test_recurrence_all_day_transparency_dst():
    raw='''BEGIN:VCALENDAR\r
VERSION:2.0\r
BEGIN:VEVENT\r
UID:weekly\r
DTSTART;TZID=America/New_York:20261025T090000\r
DTEND;TZID=America/New_York:20261025T100000\r
RRULE:FREQ=WEEKLY;COUNT=3\r
SUMMARY:Weekly\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:all-day\r
DTSTART;VALUE=DATE:20261102\r
DTEND;VALUE=DATE:20261103\r
SUMMARY:Day off\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:free\r
DTSTART:20261102T140000Z\r
DTEND:20261102T150000Z\r
TRANSP:TRANSPARENT\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:cancelled\r
DTSTART:20261102T140000Z\r
DTEND:20261102T150000Z\r
STATUS:CANCELLED\r
END:VEVENT\r
END:VCALENDAR\r
'''
    rows=event_rows(raw,datetime.fromisoformat('2026-10-24T00:00:00Z'),datetime.fromisoformat('2026-11-10T00:00:00Z'),ZoneInfo('America/New_York'),'url','etag')
    weekly=[r for r in rows if r['uid']=='weekly']
    assert len(weekly)==3
    assert weekly[0]['start'].endswith('-04:00') and weekly[1]['start'].endswith('-05:00')
    assert next(r for r in rows if r['uid']=='all-day')['all_day']
    assert not next(r for r in rows if r['uid']=='free')['busy']
    assert all(r['uid']!='cancelled' for r in rows)

def test_availability_and_outage(settings,monkeypatch):
    p=Planner(settings)
    monkeypatch.setattr(p.cal,'agenda',lambda a,b:{'events':[{'start':'2026-11-02T00:00:00-05:00','end':'2026-11-03T00:00:00-05:00','busy':True,'uid':'all'}],'complete':True,'refreshed_at':'now'})
    assert p.free(datetime.fromisoformat('2026-11-02T00:00:00-05:00'),datetime.fromisoformat('2026-11-03T00:00:00-05:00'))['windows']==[]
    monkeypatch.setattr(p.cal,'agenda',lambda a,b:{'events':[],'complete':False,'errors':['outage']})
    with pytest.raises(HTTPException) as exc:p.free(datetime.fromisoformat('2026-11-02T00:00:00Z'),datetime.fromisoformat('2026-11-03T00:00:00Z'))
    assert exc.value.status_code==503

def test_bounds(settings):
    p=Planner(settings)
    with pytest.raises(HTTPException):p.bounds(datetime(2026,1,1),datetime(2026,1,2))
    with pytest.raises(HTTPException):p.bounds(datetime(2026,1,1,tzinfo=timezone.utc),datetime(2026,3,1,tzinfo=timezone.utc))

def test_idempotency_reconciles_after_metadata_commit_failure(settings,monkeypatch):
    """A successful CalDAV PUT must be discovered on retry, not sent twice."""
    from contextlib import contextmanager
    import httpx
    from mp.models import SessionCreate
    p=Planner(settings);events={};puts=[]
    monkeypatch.setattr(p.tasks,'task',lambda tid:{'id':tid,'title':'Fixture'})
    monkeypatch.setattr(p.cal,'agenda',lambda a,b:{'events':[],'errors':[],'complete':True,'refreshed_at':'2026-01-01T00:00:00Z'})
    def remote(method,uid,**kwargs):
        if method=='GET':return httpx.Response(200,content=events[uid],headers={'etag':'"v1"'}) if uid in events else httpx.Response(404)
        assert method=='PUT' and kwargs['headers']['If-None-Match']=='*'
        assert uid not in events
        events[uid]=kwargs['content'];puts.append(uid)
        return httpx.Response(201)
    monkeypatch.setattr(p.cal,'request',remote)
    real_connect=p.store.connect;count=0
    @contextmanager
    def fail_commit():
        nonlocal count
        count+=1
        if count==2:raise OSError('simulated disk full after remote write')
        with real_connect() as db:yield db
    monkeypatch.setattr(p.store,'connect',fail_commit)
    data=SessionCreate(task_id=1,start='2026-12-14T14:00:00Z',duration_minutes=30,operation_id='recover-fixture')
    with pytest.raises(HTTPException) as exc:p.schedule(data)
    assert exc.value.status_code==503 and 'session_id' in exc.value.detail
    result=p.schedule(data)
    assert result['session_id']==puts[0] and len(puts)==1
    assert p.schedule(data)==result
    with pytest.raises(HTTPException) as exc:p.schedule(data.model_copy(update={'duration_minutes':60}))
    assert exc.value.status_code==409

def test_unsupported_calendar_edits_rejected(settings):
    p=Planner(settings)
    for extra in ['RRULE:FREQ=DAILY','ATTENDEE:mailto:someone@example.invalid','ORGANIZER:mailto:someone@example.invalid']:
        raw='BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:x\r\nDTSTART:20261214T140000Z\r\nX-MAKING-PROGRESS:1\r\n'+extra+'\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n'
        with pytest.raises(HTTPException) as exc:p.cal.ordinary(raw)
        assert exc.value.status_code==422

def test_mcp_refuses_cleartext_remote_token(monkeypatch):
    from mp.mcp_server import request
    monkeypatch.setenv('MP_API_TOKEN','secret')
    for url in ['http://public.example:80','http://localhost:123@public.example:80']:
        monkeypatch.setenv('MP_API_URL',url)
        with pytest.raises(ValueError):request('GET','/api/config')


def test_dense_recurrence_refuses_unbounded_expansion():
    raw='BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:dense\r\nDTSTART:20261214T140000Z\r\nRRULE:FREQ=SECONDLY\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n'
    with pytest.raises(ValueError,match='expansion bounds'):
        event_rows(raw,datetime.fromisoformat('2026-12-14T00:00:00Z'),datetime.fromisoformat('2026-12-15T00:00:00Z'),ZoneInfo('America/New_York'),'url','etag')


def test_read_only_note_task_and_context(settings, monkeypatch):
    app=create_app(settings)
    monkeypatch.setattr(app.state.planner.tasks, 'task', lambda task_id: {'id':task_id,'title':'Example','project_id':1,'done':False,'due_date':None,'updated':'2026-12-01T00:00:00Z'})
    c=TestClient(app); headers={'Authorization':'Bearer '+'r'*40}
    assert c.get('/api/note').status_code==401
    assert c.get('/api/note',headers=headers).json()=={'text':''}
    response=c.get('/api/tasks/7',headers=headers)
    assert response.status_code==200 and response.json()['id']==7 and response.json()['due_date'] is None and response.json()['focus_today'] is False
    assert c.get('/api/config',headers=headers).json()['buffer_minutes']==settings.buffer_minutes
    assert c.post('/api/tasks',headers=headers,json={'title':'forbidden'}).status_code==403
