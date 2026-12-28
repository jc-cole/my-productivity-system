import base64
import hmac
import hashlib
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
import bcrypt
import httpx
from fastapi import FastAPI, Depends, HTTPException, Request, Query, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.openapi.utils import get_openapi
from .config import Settings
from .models import TaskCreate, AssistantTaskCreate, AssistantProjectCreate, TaskUpdate, SessionCreate, SessionMove, AssistantSessionCreate, AssistantSessionMove, LocalTask, Note, AssistantNote, PersonalEventCreate, PersonalEventUpdate, PositiveID, AgendaResponse, TaskResponse, TaskPage, FreeTimeResponse, PreviewResponse, SessionResponse
from .service import Planner


def create_app(settings=None):
    s=settings or Settings(); planner=Planner(s)
    app=FastAPI(docs_url=None,redoc_url=None,title='Making Progress planning API',version='1.0.0',description='Single-user tasks and CalDAV planning. All ranges ≤31 days; pages ≤100 tasks. Bearer read/write tokens or browser HTTP Basic. Writes with Basic require the configured Origin.')
    app.state.planner=planner
    @app.middleware('http')
    async def security(request,call_next):
        try:
            response=await call_next(request)
        except Exception:
            if getattr(request.state,'ai_activity_id',None):
                planner.store.activity_finish(request.state.ai_activity_id,'uncertain')
            raise
        if getattr(request.state,'ai_activity_id',None):
            status=('uncertain' if response.status_code>=500 else 'failed' if response.status_code>=400
                    else 'partial' if response.headers.get('x-mp-partial')=='1' else 'success')
            planner.store.activity_finish(request.state.ai_activity_id,status)
        response.headers['Cache-Control']='no-store'
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Referrer-Policy']='no-referrer'
        response.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        return response
    def auth(request:Request):
        header=request.headers.get('authorization','')
        role=None
        if header.startswith('Bearer '):
            token=header[7:]
            if hmac.compare_digest(token,s.api_read_token): role='read'
            elif hmac.compare_digest(token,s.api_write_token): role='write'
            else:
                # This optional credential is separate from both existing machine
                # tokens. Removing it immediately disables ChatGPT writes.
                credential=Path(s.metadata_path).parent/'chatgpt-write-token'
                try: scoped_token=credential.read_text().strip()
                except (OSError,UnicodeError): scoped_token=''
                if len(scoped_token)>=32 and scoped_token not in (s.api_read_token,s.api_write_token) and hmac.compare_digest(token,scoped_token): role='chatgpt'
        elif header.startswith('Basic '):
            try:
                user,password=base64.b64decode(header[6:],validate=True).decode().split(':',1)
                if hmac.compare_digest(user,s.dashboard_user) and len(password.encode())<=72 and bcrypt.checkpw(password.encode(),s.dashboard_password_hash.encode()): role='write'
            except (ValueError,UnicodeError): pass
            if role and request.method not in ('GET','HEAD','OPTIONS') and request.headers.get('origin')!=s.public_origin:
                raise HTTPException(403,'Browser writes require the configured PUBLIC_ORIGIN')
        if not role: raise HTTPException(401,'Authentication required',headers={'WWW-Authenticate':'Basic realm="Making Progress", charset="UTF-8"'})
        if request.method not in ('GET','HEAD','OPTIONS'):
            if role=='chatgpt':
                path=request.url.path; method=request.method
                allowed = ((method=='POST' and path in ('/api/sessions/preview','/api/ai/sessions','/api/ai/note','/api/ai/tasks','/api/ai/events','/api/ai/projects'))
                    or (method=='POST' and re.fullmatch(r'/api/tasks/[1-9][0-9]*/complete',path))
                    or (method=='PATCH' and re.fullmatch(r'/api/tasks/[1-9][0-9]*(?:/local)?',path))
                    or (method=='PATCH' and re.fullmatch(r'/api/ai/sessions/mp-[0-9a-f]{64}',path))
                    or (method=='PATCH' and re.fullmatch(r'/api/ai/events/[A-Za-z0-9_-]{1,1500}',path)))
                if not allowed: raise HTTPException(403,'Operation is not permitted for the ChatGPT credential')
                if path!='/api/sessions/preview':
                    parts=path.split('/')
                    entity=parts[3] if len(parts)>3 and parts[2] in ('tasks','sessions') else (parts[4] if len(parts)>4 and parts[2:4] in (['ai','events'],['ai','sessions']) else None)
                    action=method+' '+('/'.join(parts[:4]) if parts[2]=='ai' else '/'.join(parts[:3]))
                    request.state.ai_activity_id=planner.store.activity_start(action,entity)
            elif role!='write': raise HTTPException(403,'Read-only credential cannot write')
        return role
    @app.exception_handler(httpx.RequestError)
    async def network_error(request,exc): return JSONResponse(status_code=503,content={'detail':'Upstream unreachable or timed out. No availability assumptions can be made.'})
    def record_fields(request,fields):
        activity_id=getattr(request.state,'ai_activity_id',None)
        if activity_id: planner.store.activity_fields(activity_id,fields)
    def record_values(request,**values):
        activity_id=getattr(request.state,'ai_activity_id',None)
        if activity_id: planner.store.activity_values(activity_id,**values)
    def task_snapshot(task):
        return {key:task[key] for key in ('id','done','due_date','priority') if key in task}
    def task_metadata(task,metadata):
        row=metadata.get(task['id'],{})
        task['focus_today']=row.get('focus_day')==datetime.now(planner.tz).date().isoformat()
        if row.get('estimate') is not None: task['estimate_minutes']=row['estimate']
        return task
    def check_ai_working_hours(start,duration,allow):
        if allow: return
        utc_start=start.astimezone(timezone.utc);utc_end=utc_start+timedelta(minutes=duration)
        day=utc_start.astimezone(planner.tz).date()
        midnight=datetime.combine(day,datetime.min.time(),tzinfo=planner.tz)
        work_start=(midnight+timedelta(hours=s.work_start)).astimezone(timezone.utc)
        work_end=(midnight+timedelta(hours=s.work_end)).astimezone(timezone.utc)
        if utc_start<work_start or utc_end>work_end:
            raise HTTPException(422,'Outside configured working hours; explicit permission is required')
    @app.get('/healthz')
    def health(): return {'status':'ok'}
    @app.get('/api/config',dependencies=[Depends(auth)])
    def config(): return {'timezone':s.timezone,'vikunja_url':s.vikunja_public_url,'work_start':s.work_start,'work_end':s.work_end,'buffer_minutes':s.buffer_minutes}
    @app.get('/api/agenda',response_model=AgendaResponse,dependencies=[Depends(auth)])
    def agenda(start:datetime,end:datetime): return planner.agenda(start,end)
    @app.get('/api/dashboard',dependencies=[Depends(auth)])
    def dashboard(start:datetime,end:datetime): return planner.dashboard(start,end)
    @app.get('/api/calendars',dependencies=[Depends(auth)])
    def calendars(): return planner.cal.list()
    @app.get('/api/projects',dependencies=[Depends(auth)])
    def projects(cursor:int=Query(1,ge=1,le=10000)): return planner.tasks.projects(cursor)
    @app.get('/api/tasks',response_model=TaskPage,dependencies=[Depends(auth)])
    def tasks(project:int|None=Query(None,gt=0),due_before:datetime|None=None,completed:bool=False,cursor:int=Query(1,ge=1,le=10000),search:str|None=Query(None,min_length=1,max_length=200)):
        if due_before is not None and due_before.tzinfo is None: raise HTTPException(422,'Use timezone-aware due_before')
        if search is None: page=planner.tasks.tasks(project,due_before,completed,cursor)
        else: page=planner.tasks.tasks(project,due_before,completed,cursor,search=search)
        metadata=planner.store.meta()
        page['items']=[task_metadata(task,metadata) for task in page['items']]
        return page
    @app.get('/api/tasks/{task_id}',response_model=TaskResponse,dependencies=[Depends(auth)])
    def get_task(task_id:PositiveID): return task_metadata(planner.tasks.decorate(planner.tasks.task(task_id)),planner.store.meta())
    @app.get('/api/note',dependencies=[Depends(auth)])
    def get_note(): return {'text':planner.store.note()}
    @app.get('/api/activity',dependencies=[Depends(auth)])
    def get_activity(limit:int=Query(50,ge=1,le=100)): return {'items':planner.store.activity_recent(limit)}
    @app.post('/api/tasks',response_model=TaskResponse,dependencies=[Depends(auth)])
    def create_task(data:TaskCreate): return planner.tasks.create(data)
    @app.post('/api/ai/projects',dependencies=[Depends(auth)])
    def assistant_project(data:AssistantProjectCreate,request:Request):
        record_fields(request,data.model_fields_set-{'operation_id'})
        record_values(request,operation_id=data.operation_id)
        payload_hash=hashlib.sha256(data.model_dump_json(exclude={'operation_id'}).encode()).hexdigest()
        with planner.lock:
            with planner.store.connect() as db:
                previous=db.execute('SELECT * FROM ai_project_operations WHERE operation_id=?',(data.operation_id,)).fetchone()
                if previous:
                    if previous['payload_hash']!=payload_hash: raise HTTPException(409,'Operation ID already used for a different request')
                    if not previous['project_id']: raise HTTPException(409,'Creation outcome is uncertain; inspect projects before retrying')
                    project=planner.tasks.project(previous['project_id'])
                    record_values(request,entity_id=project['id'])
                    return {'status':'success','project':{k:project[k] for k in ('id','title','description','parent_project_id') if k in project}}
            for cursor in range(1,11):
                page=planner.tasks.projects(cursor)
                matches=[{'id':p['id'],'title':p['title'],'parent_project_id':p.get('parent_project_id',0)} for p in page['items'] if p.get('title','').strip().casefold()==data.title.casefold() and (p.get('parent_project_id') or None)==data.parent_project_id]
                if matches: raise HTTPException(409,{'message':'A project with this title already exists under the same parent','candidates':matches})
                if not page['next_cursor']: break
            else: raise HTTPException(503,'Too many projects to check for duplicates safely')
            if data.parent_project_id: planner.tasks.project(data.parent_project_id)
            with planner.store.connect() as db:
                db.execute("INSERT INTO ai_project_operations VALUES (?,?,NULL,'pending')",(data.operation_id,payload_hash))
            project=planner.tasks.create_project(data.model_dump(exclude={'operation_id'},exclude_none=True))
            with planner.store.connect() as db:
                db.execute("UPDATE ai_project_operations SET project_id=?,status='success' WHERE operation_id=?",(project['id'],data.operation_id))
            record_values(request,entity_id=project['id'],result={'id':project['id']})
            return {'status':'success','project':{k:project[k] for k in ('id','title','description','parent_project_id') if k in project}}
    @app.post('/api/ai/tasks',dependencies=[Depends(auth)])
    def assistant_task(data:AssistantTaskCreate,response:Response,request:Request):
        record_fields(request,data.model_fields_set-{'operation_id'})
        record_values(request,operation_id=data.operation_id)
        payload_hash=hashlib.sha256(data.model_dump_json(exclude={'operation_id'}).encode()).hexdigest()
        with planner.lock:
            with planner.store.connect() as db:
                previous=db.execute('SELECT * FROM ai_task_operations WHERE operation_id=?',(data.operation_id,)).fetchone()
                if previous:
                    if previous['payload_hash']!=payload_hash: raise HTTPException(409,'Operation ID already used for a different request')
                    if not previous['task_id']: raise HTTPException(409,'Creation outcome is uncertain; inspect tasks before deciding whether to try again')
                    if previous['status']!='success': response.headers['X-MP-Partial']='1'
                    task=planner.tasks.decorate(planner.tasks.task(previous['task_id']))
                    record_values(request,entity_id=previous['task_id'],result=task_snapshot(task))
                    return {'status':previous['status'],'task':task}
                db.execute("INSERT INTO ai_task_operations VALUES (?,?,NULL,'pending')",(data.operation_id,payload_hash))
            # Never repeat an uncertain upstream creation automatically.
            task=planner.tasks.create(TaskCreate(**data.model_dump(exclude={'operation_id','estimate_minutes'})))
            record_values(request,entity_id=task['id'],result=task_snapshot(task))
            with planner.store.connect() as db:
                db.execute("UPDATE ai_task_operations SET task_id=?,status='created' WHERE operation_id=?",(task['id'],data.operation_id))
            status='success'
            if data.estimate_minutes is not None:
                try: planner.store.meta(task['id'],datetime.now(planner.tz).date().isoformat(),LocalTask(estimate_minutes=data.estimate_minutes))
                except Exception: status='partial'
            with planner.store.connect() as db:
                db.execute('UPDATE ai_task_operations SET status=? WHERE operation_id=?',(status,data.operation_id))
            if status!='success': response.headers['X-MP-Partial']='1'
            return {'status':status,'task':task}
    @app.patch('/api/tasks/{task_id}',response_model=TaskResponse,dependencies=[Depends(auth)])
    def update_task(task_id:PositiveID,data:TaskUpdate,request:Request):
        record_fields(request,data.model_fields_set)
        if getattr(request.state,'ai_activity_id',None): record_values(request,previous=task_snapshot(planner.tasks.task(task_id)))
        result=planner.tasks.update(task_id,data)
        record_values(request,result=task_snapshot(result))
        return result
    @app.post('/api/tasks/{task_id}/complete',response_model=TaskResponse,dependencies=[Depends(auth)])
    def complete(task_id:PositiveID,request:Request):
        record_fields(request,{'done'})
        current=planner.tasks.task(task_id)
        record_values(request,previous=task_snapshot(current))
        # Do not send another upstream mutation for an already-completed task.
        result=planner.tasks.decorate(current) if current.get('done') else planner.tasks.update(task_id,TaskUpdate(done=True))
        record_values(request,result=task_snapshot(result))
        return result
    @app.patch('/api/tasks/{task_id}/local',dependencies=[Depends(auth)])
    def local(task_id:PositiveID,data:LocalTask,request:Request):
        record_fields(request,data.model_fields_set)
        planner.tasks.task(task_id)
        if getattr(request.state,'ai_activity_id',None): record_values(request,previous=planner.store.meta().get(task_id,{}))
        result=planner.store.meta(task_id,datetime.now(planner.tz).date().isoformat(),data)
        record_values(request,result=result.get(task_id,{}))
        return result
    @app.put('/api/note',dependencies=[Depends(auth)])
    def note(data:Note):
        with planner.lock: return {'text':planner.store.note(data.text)}
    @app.post('/api/ai/note',dependencies=[Depends(auth)])
    def assistant_note(data:AssistantNote,request:Request):
        record_fields(request,{'text',data.mode})
        with planner.lock:
            current=planner.store.note()
            text=data.text if data.mode=='replace' else current+('\n' if current and data.text else '')+data.text
            if len(text)>10000: raise HTTPException(422,'Resulting note exceeds 10000 characters')
            record_values(request,entity_id='note',previous={'length':len(current)})
            saved=planner.store.note(text)
            record_values(request,result={'length':len(saved)})
            return {'text':saved}
    @app.post('/api/ai/events',dependencies=[Depends(auth)])
    def create_personal_event(data:PersonalEventCreate,request:Request):
        record_fields(request,data.model_fields_set-{'operation_id'})
        record_values(request,operation_id=data.operation_id)
        result=planner.create_personal_event(data)
        record_values(request,entity_id=result['event_id'],result={k:result[k] for k in ('start','end','all_day')})
        return result
    @app.patch('/api/ai/events/{event_id}',dependencies=[Depends(auth)])
    def update_personal_event(event_id:str,data:PersonalEventUpdate,request:Request):
        record_fields(request,data.model_fields_set-{'etag'})
        result=planner.update_personal_event(event_id,data)
        record_values(request,result={k:result[k] for k in ('start','end','all_day')})
        return result
    @app.get('/api/free-time',response_model=FreeTimeResponse,dependencies=[Depends(auth)])
    def free(start:datetime,end:datetime,duration_minutes:int=Query(30,ge=5,le=480)): return planner.free(start,end,duration_minutes)
    @app.post('/api/sessions/preview',response_model=PreviewResponse,dependencies=[Depends(auth)])
    def preview(data:SessionCreate): return planner.preview(data.start,data.duration_minutes)
    @app.post('/api/sessions',response_model=SessionResponse,dependencies=[Depends(auth)])
    def schedule(data:SessionCreate,request:Request):
        record_fields(request,data.model_fields_set-{'operation_id'})
        record_values(request,operation_id=data.operation_id)
        result=planner.schedule(data)
        record_values(request,entity_id=result['session_id'],result={k:result[k] for k in ('task_id','start','end')})
        return result
    @app.post('/api/ai/sessions',response_model=SessionResponse,dependencies=[Depends(auth)])
    def assistant_schedule(data:AssistantSessionCreate,request:Request):
        check_ai_working_hours(data.start,data.duration_minutes,data.allow_outside_working_hours)
        return schedule(SessionCreate(**data.model_dump(exclude={'allow_outside_working_hours'})),request)
    @app.patch('/api/sessions/{session_id}',response_model=SessionResponse,dependencies=[Depends(auth)])
    def move(session_id:str,data:SessionMove,request:Request):
        record_fields(request,data.model_fields_set-{'etag'})
        result=planner.move(session_id,data)
        record_values(request,result={k:result[k] for k in ('task_id','start','end')})
        return result
    @app.patch('/api/ai/sessions/{session_id}',response_model=SessionResponse,dependencies=[Depends(auth)])
    def assistant_move(session_id:str,data:AssistantSessionMove,request:Request):
        check_ai_working_hours(data.start,data.duration_minutes,data.allow_outside_working_hours)
        return move(session_id,SessionMove(**data.model_dump(exclude={'allow_outside_working_hours'})),request)
    @app.delete('/api/sessions/{session_id}',dependencies=[Depends(auth)])
    def delete(session_id:str,etag:str=Query(min_length=1,max_length=200)): return planner.delete(session_id,etag)
    static=Path(s.static_path)
    if (static/'assets').exists(): app.mount('/assets',StaticFiles(directory=static/'assets'),name='assets')
    @app.get('/',dependencies=[Depends(auth)])
    def index(): return FileResponse(static/'index.html')
    def schema():
        if app.openapi_schema: return app.openapi_schema
        spec=get_openapi(title=app.title,version=app.version,description=app.description,routes=app.routes)
        spec.setdefault('components',{})['securitySchemes']={'BrowserBasic':{'type':'http','scheme':'basic'},'MachineToken':{'type':'http','scheme':'bearer'}}
        for path,methods in spec['paths'].items():
            if path.startswith('/api/'):
                for operation in methods.values(): operation['security']=[{'BrowserBasic':[]},{'MachineToken':[]}]
        app.openapi_schema=spec
        return spec
    app.openapi=schema
    return app

# Factory keeps imports usable in isolated tests without production credentials.
