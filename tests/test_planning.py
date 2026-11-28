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
