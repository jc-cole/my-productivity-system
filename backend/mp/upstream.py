from datetime import datetime, date, timedelta, timezone
import base64
import re
from urllib.parse import urlsplit, unquote, quote
from zoneinfo import ZoneInfo
import httpx
import caldav
from caldav.elements import dav
import recurring_ical_events
from icalendar import Calendar
from fastapi import HTTPException

UTC = timezone.utc

def event_identifier(path):
    return base64.urlsafe_b64encode(path.encode()).decode().rstrip('=')

def checked(response):
    if response.status_code == 412:
        raise HTTPException(409, 'Event changed in another client. Refresh before editing.')
    if response.status_code == 404:
        raise HTTPException(404, 'Source object was removed. Refresh to clear the stale link.')
    if response.is_error:
        raise HTTPException(502, f'Upstream returned HTTP {response.status_code}; check service health and credentials.')
    return response

class Vikunja:
    def __init__(self, settings): self.s = settings
    def request(self, method, path, **kwargs):
        with httpx.Client(base_url=self.s.vikunja_url+'/api/v1', timeout=15, headers={'Authorization':'Bearer '+self.s.vikunja_token}) as client:
            return checked(client.request(method, path, **kwargs))
    def task(self, task_id): return self.request('GET', f'/tasks/{task_id}').json()
    def projects(self, cursor=1):
        r = self.request('GET', '/projects', params={'page':cursor,'per_page':100})
        return {'items':r.json(), 'next_cursor':cursor+1 if len(r.json()) == 100 else None}
    def project(self, project_id): return self.request('GET', f'/projects/{project_id}').json()
    def create_project(self, data):
        return self.request('PUT', '/projects', json=data).json()
    def tasks(self, project=None, due_before=None, completed=False, cursor=1, search=None):
        filters = [f'done = {str(completed).lower()}']
        if project: filters.append(f'project_id = {project}')
        if due_before: filters += [f'due_date < "{due_before.isoformat()}"', 'due_date > "1970-01-02T00:00:00Z"']
        params={'page':cursor,'per_page':100,'filter':' && '.join(filters),'sort_by':'due_date' if due_before else 'id','order_by':'asc'}
        # Vikunja documents search and filter as mutually exclusive. Filter
        # each returned search page locally, retaining the upstream cursor.
        if search is not None:
            params.pop('filter')
            params['s'] = search
        r = self.request('GET','/tasks', params=params)
        items = r.json() or []
        next_cursor=cursor+1 if len(items)==100 else None
        if search is not None:
            items=[t for t in items if bool(t.get('done')) == completed and (project is None or t.get('project_id') == project)]
            if due_before is not None:
                items=[t for t in items if t.get('due_date') and not t['due_date'].startswith('0001-') and datetime.fromisoformat(t['due_date'].replace('Z','+00:00')) < due_before]
        return {'items':[self.decorate(t) for t in items], 'next_cursor':next_cursor}
    def decorate(self, t):
        t['url'] = self.s.vikunja_public_url.rstrip('/')+f'/tasks/{t["id"]}'
        if (t.get('due_date') or '').startswith('0001-'): t['due_date'] = None
        return t
    def create(self, data):
        values=data.model_dump(mode='json',exclude={'project'},exclude_none=True)
        return self.decorate(self.request('PUT',f'/projects/{data.project or self.s.inbox_project}/tasks',json=values).json())
    def update(self, task_id, data):
        # Vikunja's POST replaces fields; merge the fresh source before updating.
        original = self.task(task_id)
        changes = data.model_dump(mode='json',exclude_unset=True)
        if any(changes.get(k, 'absent') is None for k in ('title','description','done','priority')):
            raise HTTPException(422, 'Only due_date may be cleared with null')
        if changes.get('due_date', 'absent') is None: changes['due_date']='0001-01-01T00:00:00Z'
        if all(original.get(key)==value for key,value in changes.items()): return self.decorate(original)
        original.update(changes)
        return self.decorate(self.request('POST',f'/tasks/{task_id}',json=original).json())


def event_rows(raw, start, end, tz, source, etag, work=False):
    calendar = Calendar.from_ical(raw)
    originals = calendar.walk('VEVENT')
    recurring = any('RRULE' in e or 'RECURRENCE-ID' in e or 'RDATE' in e for e in originals)
    if any(str(e.get('RRULE',{}).get('FREQ',[''])[0]).upper() in ('SECONDLY','MINUTELY') for e in originals):
        raise ValueError('SECONDLY/MINUTELY recurrence exceeds this planner’s supported expansion bounds')
    result=[]
    def aware(value):
        if isinstance(value,datetime): return value.replace(tzinfo=tz) if value.tzinfo is None else value
        return datetime.combine(value,datetime.min.time(),tzinfo=tz)
    # Expand locally, preserving master source URL/ETag. No recurring writes supported.
    for event in recurring_ical_events.of(calendar).between(start,end):
        if str(event.get('STATUS','')).upper() == 'CANCELLED': continue
        if 'DTSTART' not in event: continue
        begin=event.decoded('DTSTART')
        finish=event.decoded('DTEND') if 'DTEND' in event else begin + (event.decoded('DURATION') if 'DURATION' in event else timedelta(days=1) if not isinstance(begin,datetime) else timedelta())
        a,b=aware(begin),aware(finish)
        if not (a < end and b > start): continue
        uid=str(event.get('UID',''))
        result.append({'uid':uid, 'instance_id':str(event.get('RECURRENCE-ID',event['DTSTART']).to_ical().decode()),'title':str(event.get('SUMMARY','Untitled event')),'start':a.isoformat(),'end':b.isoformat(),'all_day':not isinstance(begin,datetime),'busy':str(event.get('TRANSP','OPAQUE')).upper()!='TRANSPARENT','source':source,'etag':etag,'recurring':recurring,'session_id':uid if work and str(event.get('X-MAKING-PROGRESS',''))=='1' else None,'task_id':int(event['X-VIKUNJA-TASK-ID']) if str(event.get('X-VIKUNJA-TASK-ID','')).isdigit() else None,'event_id':event_identifier(urlsplit(source).path)})
    return result

class Calendars:
    def __init__(self, settings): self.s=settings; self.tz=ZoneInfo(settings.timezone)
    def client(self):
        return caldav.DAVClient(url=self.s.radicale_url,username=self.s.calendar_user,password=self.s.calendar_password,timeout=15)
    def collection(self,path): return caldav.Calendar(client=self.client(), url=self.s.radicale_url.rstrip('/')+path)
    def list(self):
        found = self.client().principal().calendars()
        selected=self.s.calendar_paths.split(',')
        return [{'url':str(c.url),'name':c.name,'selected':any(str(c.url).endswith(p) for p in selected)} for c in found]
    def agenda(self,start,end):
        rows=[]; errors=[]
        for path in self.s.calendar_paths.split(','):
            try:
                objects = self.collection(path).search(start=start,end=end,event=True,expand=False)
                if len(objects)>1000: raise ValueError('Calendar result limit exceeded; narrow the date range')
                for obj in objects:
                    raw=obj.data
                    etag=str(obj.get_property(dav.GetEtag(), use_cached=True) or '')
                    rows.extend(event_rows(raw,start,end,self.tz,str(obj.url),etag,path==self.s.work_calendar_path))
                    if len(rows)>2000: raise ValueError('Expanded event limit exceeded')
            except ValueError as exc:
                errors.append({'calendar':path,'error':'Calendar cannot be safely expanded: '+str(exc)[:200]})
            except Exception:
                errors.append({'calendar':path,'error':'Calendar unavailable or unreadable; schedule is incomplete.'})
        return {'events':sorted(rows,key=lambda r:r['start']), 'errors':errors, 'complete':not errors,'refreshed_at':datetime.now(UTC).isoformat()}
    def url(self,uid):
        # Only our deterministic UIDs can become paths. Never accept arbitrary client URLs.
        import re
        if not re.fullmatch(r'mp-[0-9a-f]{64}',uid): raise HTTPException(422,'Invalid work session identifier')
        return self.s.radicale_url.rstrip('/')+self.s.work_calendar_path+uid+'.ics'
    def request(self,method,uid,**kwargs):
        with httpx.Client(auth=(self.s.calendar_user,self.s.calendar_password),timeout=15) as c:
            return c.request(method,self.url(uid),**kwargs)
    def personal_path(self, calendar_path=None):
        selected=[p for p in self.s.calendar_paths.split(',') if p!=self.s.work_calendar_path]
        if not selected: raise HTTPException(422,'No personal calendar is selected')
        path=calendar_path or selected[0]
        if path not in selected: raise HTTPException(422,'Choose a selected personal calendar')
        return path
    def personal_event_url(self, event_id):
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,1500}',event_id): raise HTTPException(422,'Invalid event identifier')
        try: path=unquote(base64.b64decode(event_id+'='*(-len(event_id)%4),altchars=b'-_',validate=True).decode())
        except (ValueError,UnicodeError): raise HTTPException(422,'Invalid event identifier') from None
        for collection in self.s.calendar_paths.split(','):
            if collection==self.s.work_calendar_path or not path.startswith(collection): continue
            name=path[len(collection):]
            if name and name not in ('.','..') and '/' not in name and '\\' not in name and '%' not in name and not any(ord(c)<32 for c in name):
                return self.s.radicale_url.rstrip('/')+collection+quote(name,safe='')
        raise HTTPException(422,'Event is not in a selected personal calendar')
    def personal_request(self,method,event_id,**kwargs):
        with httpx.Client(auth=(self.s.calendar_user,self.s.calendar_password),timeout=15) as c:
            return c.request(method,self.personal_event_url(event_id),**kwargs)
    def read(self,uid):
        return checked(self.request('GET',uid))
    def ordinary(self,raw):
        cal=Calendar.from_ical(raw); events=cal.walk('VEVENT')
        if len(events)!=1 or any(k in events[0] for k in ('RRULE','RDATE','RECURRENCE-ID','ATTENDEE','ORGANIZER')):
            raise HTTPException(422,'Recurring events and invitations cannot be edited here. Use your calendar client.')
        if str(events[0].get('X-MAKING-PROGRESS',''))!='1': raise HTTPException(422,'Only linked Work Sessions can be edited')
        return cal,events[0]
