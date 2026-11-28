import hashlib
import json
import threading
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from fastapi import HTTPException
from icalendar import Calendar, Event
from .upstream import Vikunja, Calendars, checked, event_rows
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
