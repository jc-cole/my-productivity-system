import base64
import hmac
from datetime import datetime
from pathlib import Path
import bcrypt
import httpx
from fastapi import FastAPI, Depends, HTTPException, Request, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.openapi.utils import get_openapi
from .config import Settings
from .models import TaskCreate, TaskUpdate, SessionCreate, SessionMove, LocalTask, Note, PositiveID, AgendaResponse, TaskResponse, TaskPage, FreeTimeResponse, PreviewResponse, SessionResponse
from .service import Planner


def create_app(settings=None):
    s=settings or Settings(); planner=Planner(s)
    app=FastAPI(docs_url=None,redoc_url=None,title='Making Progress planning API',version='1.0.0',description='Single-user tasks and CalDAV planning. All ranges ≤31 days; pages ≤100 tasks. Bearer read/write tokens or browser HTTP Basic. Writes with Basic require the configured Origin.')
    app.state.planner=planner
    @app.middleware('http')
    async def security(request,call_next):
        response=await call_next(request)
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
        elif header.startswith('Basic '):
            try:
                user,password=base64.b64decode(header[6:],validate=True).decode().split(':',1)
                if hmac.compare_digest(user,s.dashboard_user) and len(password.encode())<=72 and bcrypt.checkpw(password.encode(),s.dashboard_password_hash.encode()): role='write'
            except (ValueError,UnicodeError): pass
            if role and request.method not in ('GET','HEAD','OPTIONS') and request.headers.get('origin')!=s.public_origin:
                raise HTTPException(403,'Browser writes require the configured PUBLIC_ORIGIN')
        if not role: raise HTTPException(401,'Authentication required',headers={'WWW-Authenticate':'Basic realm="Making Progress", charset="UTF-8"'})
        if request.method not in ('GET','HEAD','OPTIONS') and role!='write': raise HTTPException(403,'Read-only credential cannot write')
        return role
    @app.exception_handler(httpx.RequestError)
    async def network_error(request,exc): return JSONResponse(status_code=503,content={'detail':'Upstream unreachable or timed out. No availability assumptions can be made.'})
    @app.get('/healthz')
    def health(): return {'status':'ok'}
    @app.get('/api/config',dependencies=[Depends(auth)])
    def config(): return {'timezone':s.timezone,'vikunja_url':s.vikunja_public_url,'work_start':s.work_start,'work_end':s.work_end}
    @app.get('/api/agenda',response_model=AgendaResponse,dependencies=[Depends(auth)])
    def agenda(start:datetime,end:datetime): return planner.agenda(start,end)
    @app.get('/api/dashboard',dependencies=[Depends(auth)])
    def dashboard(start:datetime,end:datetime): return planner.dashboard(start,end)
    @app.get('/api/calendars',dependencies=[Depends(auth)])
    def calendars(): return planner.cal.list()
    @app.get('/api/projects',dependencies=[Depends(auth)])
    def projects(cursor:int=Query(1,ge=1,le=10000)): return planner.tasks.projects(cursor)
    @app.get('/api/tasks',response_model=TaskPage,dependencies=[Depends(auth)])
    def tasks(project:int|None=Query(None,gt=0),due_before:datetime|None=None,completed:bool=False,cursor:int=Query(1,ge=1,le=10000)):
        if due_before is not None and due_before.tzinfo is None: raise HTTPException(422,'Use timezone-aware due_before')
        return planner.tasks.tasks(project,due_before,completed,cursor)
    @app.post('/api/tasks',response_model=TaskResponse,dependencies=[Depends(auth)])
    def create_task(data:TaskCreate): return planner.tasks.create(data)
    @app.patch('/api/tasks/{task_id}',response_model=TaskResponse,dependencies=[Depends(auth)])
    def update_task(task_id:PositiveID,data:TaskUpdate): return planner.tasks.update(task_id,data)
    @app.post('/api/tasks/{task_id}/complete',response_model=TaskResponse,dependencies=[Depends(auth)])
    def complete(task_id:PositiveID): return planner.tasks.update(task_id,TaskUpdate(done=True))
    @app.patch('/api/tasks/{task_id}/local',dependencies=[Depends(auth)])
    def local(task_id:PositiveID,data:LocalTask):
        planner.tasks.task(task_id)
        return planner.store.meta(task_id,datetime.now(planner.tz).date().isoformat(),data)
    @app.put('/api/note',dependencies=[Depends(auth)])
    def note(data:Note): return {'text':planner.store.note(data.text)}
    @app.get('/api/free-time',response_model=FreeTimeResponse,dependencies=[Depends(auth)])
    def free(start:datetime,end:datetime,duration_minutes:int=Query(30,ge=5,le=480)): return planner.free(start,end,duration_minutes)
    @app.post('/api/sessions/preview',response_model=PreviewResponse,dependencies=[Depends(auth)])
    def preview(data:SessionCreate): return planner.preview(data.start,data.duration_minutes)
    @app.post('/api/sessions',response_model=SessionResponse,dependencies=[Depends(auth)])
    def schedule(data:SessionCreate): return planner.schedule(data)
    @app.patch('/api/sessions/{session_id}',response_model=SessionResponse,dependencies=[Depends(auth)])
    def move(session_id:str,data:SessionMove): return planner.move(session_id,data)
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
