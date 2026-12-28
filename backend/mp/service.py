import hashlib
import json
import threading
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from fastapi import HTTPException
from icalendar import Calendar, Event
from .upstream import Vikunja, Calendars, checked, event_rows, event_identifier
from .store import Store
from .models import TaskUpdate

UTC=timezone.utc
class Planner:
    def __init__(self,settings):
        self.s=settings; self.tz=ZoneInfo(settings.timezone)
        self.store=Store(settings.metadata_path); self.tasks=Vikunja(settings); self.cal=Calendars(settings)
        self.lock=threading.RLock()
    def bounds(self,start,end):
        if start.tzinfo is None or end.tzinfo is None: raise HTTPException(422,'Use timezone-aware ISO timestamps')
        if not timedelta(0)<end-start<=timedelta(days=31): raise HTTPException(422,'Date ranges must be positive and at most 31 days')
    def agenda(self,start,end):
        self.bounds(start,end)
        return self.cal.agenda(start,end)
    def free(self,start,end,duration_minutes=30,ignore_uid=None):
        self.bounds(start,end)
        agenda=self.agenda(start,end)
        if not agenda['complete']: raise HTTPException(503,{'message':'Cannot calculate availability with missing calendars','errors':agenda['errors']})
        busy=[]
        buffer=timedelta(minutes=self.s.buffer_minutes)
        for e in agenda['events']:
            if e['busy'] and e['uid']!=ignore_uid:
                busy.append((datetime.fromisoformat(e['start'])-buffer,datetime.fromisoformat(e['end'])+buffer))
        windows=[]; day=start.astimezone(self.tz).date(); final=end.astimezone(self.tz).date()
        while day<=final:
            left=max(start,datetime.combine(day,datetime.min.time(),tzinfo=self.tz)+timedelta(hours=self.s.work_start))
            right=min(end,datetime.combine(day,datetime.min.time(),tzinfo=self.tz)+timedelta(hours=self.s.work_end))
            for a,b in sorted(busy):
                if b<=left or a>=right: continue
                if a>left and a-left>=timedelta(minutes=duration_minutes): windows.append({'start':left.isoformat(),'end':min(a,right).isoformat()})
                left=max(left,b)
            if right-left>=timedelta(minutes=duration_minutes): windows.append({'start':left.isoformat(),'end':right.isoformat()})
            day+=timedelta(days=1)
        return {'windows':windows,'timezone':self.s.timezone,'buffer_minutes':self.s.buffer_minutes,'refreshed_at':agenda['refreshed_at']}
    def preview(self,start,duration_minutes,ignore_uid=None):
        # UTC arithmetic gives actual elapsed minutes across DST changes.
        start=start.astimezone(UTC); end=start+timedelta(minutes=duration_minutes)
        pad=timedelta(minutes=self.s.buffer_minutes)
        agenda=self.agenda(start-pad-timedelta(seconds=1),end+pad+timedelta(seconds=1))
        if not agenda['complete']: raise HTTPException(503,{'message':'Calendar unavailable; cannot check conflicts','errors':agenda['errors']})
        conflicts=[e for e in agenda['events'] if e['busy'] and e['uid']!=ignore_uid and datetime.fromisoformat(e['start'])-pad<end and datetime.fromisoformat(e['end'])+pad>start]
        return {'start':start.isoformat(),'end':end.isoformat(),'conflicts':conflicts,'checked_at':agenda['refreshed_at']}
    def session_result(self,uid,response):
        cal=Calendar.from_ical(response.content); event=cal.walk('VEVENT')[0]
        return {'session_id':uid,'etag':response.headers.get('etag',''),'start':event.decoded('DTSTART').isoformat(),'end':event.decoded('DTEND').isoformat(),'task_id':int(event['X-VIKUNJA-TASK-ID']),'source':self.cal.url(uid)}
    def personal_interval(self,data):
        timed=data.start is not None or data.end is not None
        all_day=data.start_date is not None or data.end_date is not None
        if timed==all_day: raise HTTPException(422,'Provide both start and end, or both start_date and exclusive end_date')
        if timed:
            if data.start is None or data.end is None: raise HTTPException(422,'Both start and end are required')
            start,end=data.start,data.end
            for value in (start,end):
                if value.utcoffset()!=timedelta(0) and value.utcoffset()!=value.astimezone(self.tz).utcoffset():
                    raise HTTPException(422,'Use UTC or a valid offset for the configured timezone')
            # Fixed-offset tzinfo is not reliably serialized with a TZID by
            # icalendar. Persist UTC to avoid turning an instant into floating
            # local time and making it invisible to CalDAV time-range searches.
            stored_start,stored_end=start.astimezone(UTC),end.astimezone(UTC)
        else:
            if data.start_date is None or data.end_date is None: raise HTTPException(422,'Both start_date and end_date are required')
            stored_start,stored_end=data.start_date,data.end_date
            start=datetime.combine(stored_start,datetime.min.time(),tzinfo=self.tz)
            end=datetime.combine(stored_end,datetime.min.time(),tzinfo=self.tz)
        if not timedelta(0)<end.astimezone(UTC)-start.astimezone(UTC)<=timedelta(days=30):
            raise HTTPException(422,'Event range must be positive and at most 30 days')
        return stored_start,stored_end,start.astimezone(UTC),end.astimezone(UTC)
    def personal_conflicts(self,start,end,ignore_id=None):
        pad=timedelta(minutes=self.s.buffer_minutes)
        agenda=self.agenda(start-pad-timedelta(seconds=1),end+pad+timedelta(seconds=1))
        if not agenda['complete']: raise HTTPException(503,'Calendar data is incomplete; cannot check conflicts')
        conflicts=[e for e in agenda['events'] if e['busy'] and (ignore_id is None or e.get('event_id')!=ignore_id)
                   and datetime.fromisoformat(e['start'])-pad<end and datetime.fromisoformat(e['end'])+pad>start]
        if conflicts: raise HTTPException(409,{'message':'Event conflicts with busy events','conflicts':conflicts})
    def personal_result(self,event_id,response):
        calendar=Calendar.from_ical(response.content); event=calendar.walk('VEVENT')[0]
        return {'event_id':event_id,'uid':str(event.get('UID','')),'etag':response.headers.get('etag',''),
                'title':str(event.get('SUMMARY','')),'start':event.decoded('DTSTART').isoformat(),
                'end':event.decoded('DTEND').isoformat(),'all_day':not isinstance(event.decoded('DTSTART'),datetime),
                'description':str(event.get('DESCRIPTION','')),'location':str(event.get('LOCATION',''))}
    def create_personal_event(self,data):
        stored_start,stored_end,start,end=self.personal_interval(data)
        path=self.cal.personal_path(data.calendar_path)
        uid='mp-event-'+hashlib.sha256(data.operation_id.encode()).hexdigest()
        event_id=event_identifier(path+uid+'.ics')
        payload_hash=hashlib.sha256(data.model_dump_json(exclude={'operation_id'}).encode()).hexdigest()
        with self.lock:
            with self.store.connect() as db:
                row=db.execute('SELECT * FROM ai_event_operations WHERE operation_id=?',(data.operation_id,)).fetchone()
                if row and (row['payload_hash']!=payload_hash or row['event_id']!=event_id): raise HTTPException(409,'Operation ID already used for a different request')
                db.execute("INSERT OR IGNORE INTO ai_event_operations VALUES (?,?,?,'pending')",(data.operation_id,payload_hash,event_id))
            response=self.cal.personal_request('GET',event_id)
            if response.status_code==404:
                if row and row['status']=='committed': raise HTTPException(410,'Event was removed; use a new operation ID')
                self.personal_conflicts(start,end)
                calendar=Calendar();calendar.add('prodid','-//Making Progress//EN');calendar.add('version','2.0')
                event=Event();event.add('uid',uid);event.add('summary',data.title)
                event.add('dtstart',stored_start);event.add('dtend',stored_end);event.add('dtstamp',datetime.now(UTC))
                event.add('X-MAKING-PROGRESS-EVENT','1')
                if data.description: event.add('description',data.description)
                if data.location: event.add('location',data.location)
                calendar.add_component(event)
                checked(self.cal.personal_request('PUT',event_id,content=calendar.to_ical(),headers={'If-None-Match':'*','Content-Type':'text/calendar; charset=utf-8'}))
                response=checked(self.cal.personal_request('GET',event_id))
            else: checked(response)
            event=Calendar.from_ical(response.content).walk('VEVENT')
            if len(event)!=1 or str(event[0].get('UID',''))!=uid or str(event[0].get('X-MAKING-PROGRESS-EVENT',''))!='1':
                raise HTTPException(409,'Event identifier belongs to an unexpected calendar object')
            with self.store.connect() as db: db.execute("UPDATE ai_event_operations SET status='committed' WHERE operation_id=?",(data.operation_id,))
            return self.personal_result(event_id,response)
    def update_personal_event(self,event_id,data):
        with self.lock:
            response=checked(self.cal.personal_request('GET',event_id))
            if response.headers.get('etag')!=data.etag: raise HTTPException(409,'Event changed. Refresh before editing')
            calendar=Calendar.from_ical(response.content); events=calendar.walk('VEVENT')
            if (len(events)!=1 or 'METHOD' in calendar
                or any(k in events[0] for k in ('RRULE','RDATE','EXDATE','RECURRENCE-ID','ATTENDEE','ORGANIZER','X-MAKING-PROGRESS','X-VIKUNJA-TASK-ID'))
                or str(events[0].get('X-MAKING-PROGRESS-EVENT',''))!='1'):
                raise HTTPException(422,'Only ordinary personal events created by Making Progress can be edited')
            event=events[0]
            time_fields={'start','end','start_date','end_date'} & data.model_fields_set
            if time_fields:
                stored_start,stored_end,start,end=self.personal_interval(data)
                self.personal_conflicts(start,end,event_id)
                for key in ('DTSTART','DTEND','DURATION'): event.pop(key,None)
                event.add('dtstart',stored_start);event.add('dtend',stored_end)
            for field,key in (('title','SUMMARY'),('description','DESCRIPTION'),('location','LOCATION')):
                if field in data.model_fields_set:
                    value=getattr(data,field)
                    if field=='title' and value is None: raise HTTPException(422,'Title cannot be cleared')
                    event.pop(key,None)
                    if value is not None and value!='': event.add(key,value)
            event.pop('DTSTAMP',None);event.add('dtstamp',datetime.now(UTC))
            sequence=int(event.get('SEQUENCE',0))+1;event.pop('SEQUENCE',None);event.add('sequence',sequence)
            checked(self.cal.personal_request('PUT',event_id,content=calendar.to_ical(),headers={'If-Match':data.etag,'Content-Type':'text/calendar; charset=utf-8'}))
            return self.personal_result(event_id,checked(self.cal.personal_request('GET',event_id)))
    def schedule(self,data):
        payload=data.model_dump_json(exclude={'operation_id'})
        uid='mp-'+hashlib.sha256(data.operation_id.encode()).hexdigest()
        with self.lock:
            with self.store.connect() as db:
                row=db.execute('SELECT * FROM operations WHERE operation_id=?',(data.operation_id,)).fetchone()
                if row and row['payload']!=payload: raise HTTPException(409,'Operation key already used with a different request')
                if row and row['state']=='deleted': raise HTTPException(410,'This session was deleted; use a new operation key to schedule again')
                db.execute('INSERT OR IGNORE INTO operations VALUES (?,?,?,?,?)',(data.operation_id,payload,uid,data.task_id,'pending'))
            response=self.cal.request('GET',uid)
            if response.status_code==404:
                if row and row['state']=='committed': raise HTTPException(410,'Session was removed in another client. Use a new operation key to recreate it.')
                task=self.tasks.task(data.task_id)
                proposed=self.preview(data.start,data.duration_minutes)
                if proposed['conflicts']: raise HTTPException(409,{'message':'Session conflicts with busy events','conflicts':proposed['conflicts']})
                calendar=Calendar(); calendar.add('prodid','-//Making Progress//EN'); calendar.add('version','2.0')
                event=Event(); event.add('uid',uid); event.add('summary',task['title'])
                event.add('dtstart',datetime.fromisoformat(proposed['start'])); event.add('dtend',datetime.fromisoformat(proposed['end'])); event.add('dtstamp',datetime.now(UTC))
                event.add('X-MAKING-PROGRESS','1'); event.add('X-VIKUNJA-TASK-ID',str(data.task_id)); event.add('url',self.s.vikunja_public_url.rstrip('/')+f'/tasks/{data.task_id}')
                calendar.add_component(event)
                checked(self.cal.request('PUT',uid,content=calendar.to_ical(),headers={'If-None-Match':'*','Content-Type':'text/calendar; charset=utf-8'}))
                response=self.cal.read(uid)
            else: checked(response)
            try:
                with self.store.connect() as db: db.execute("UPDATE operations SET state='committed' WHERE operation_id=?",(data.operation_id,))
            except Exception:
                raise HTTPException(503,{'message':'Calendar write succeeded; metadata commit failed. Retry with exactly the same operation_id to reconcile.','session_id':uid})
            return self.session_result(uid,response)
    def move(self,uid,data):
        with self.lock:
            response=self.cal.read(uid)
            if response.headers.get('etag')!=data.etag: raise HTTPException(409,'Event changed. Refresh before moving.')
            calendar,event=self.cal.ordinary(response.content)
            proposed=self.preview(data.start,data.duration_minutes,uid)
            if proposed['conflicts']: raise HTTPException(409,{'message':'Session conflicts with busy events','conflicts':proposed['conflicts']})
            for key in ('DTSTART','DTEND','DURATION'):
                if key in event: del event[key]
            event.add('dtstart',datetime.fromisoformat(proposed['start'])); event.add('dtend',datetime.fromisoformat(proposed['end']))
            event.pop('DTSTAMP',None); event.add('dtstamp',datetime.now(UTC)); sequence=int(event.get('SEQUENCE',0))+1; event.pop('SEQUENCE',None); event.add('sequence',sequence)
            checked(self.cal.request('PUT',uid,content=calendar.to_ical(),headers={'If-Match':data.etag,'Content-Type':'text/calendar; charset=utf-8'}))
            return self.session_result(uid,self.cal.read(uid))
    def delete(self,uid,etag):
        with self.lock:
            response=self.cal.read(uid); self.cal.ordinary(response.content)
            if response.headers.get('etag')!=etag: raise HTTPException(409,'Event changed. Refresh before deleting.')
            checked(self.cal.request('DELETE',uid,headers={'If-Match':etag}))
            try:
                with self.store.connect() as db: db.execute("UPDATE operations SET state='deleted' WHERE uid=?",(uid,))
            except Exception:
                raise HTTPException(503,{'message':'Calendar deletion succeeded; local metadata update failed. Refresh the agenda.','session_id':uid})
            return {'deleted':True,'session_id':uid}
    def dashboard(self,start,end):
        result={'agenda':self.agenda(start,end),'timezone':self.s.timezone,'note':self.store.note(),'errors':[],'vikunja_url':self.s.vikunja_public_url}
        today=datetime.now(self.tz).date().isoformat()
        meta=self.store.meta(); result['metadata']=meta
        try:
            result['tasks']=self.tasks.tasks()
            result['upcoming']=self.tasks.tasks(due_before=datetime.now(self.tz).replace(hour=0,minute=0,second=0,microsecond=0)+timedelta(days=8))
            result['projects']=self.tasks.projects()
            result['focus']=[]
            for tid,m in meta.items():
                if m['focus_day']!=today: continue
                try: result['focus'].append(self.tasks.decorate(self.tasks.task(tid)))
                except HTTPException as exc:
                    if exc.status_code!=404: raise
        except Exception:
            result['errors'].append('Tasks or projects unavailable. Refresh after checking Vikunja.')
        return result
