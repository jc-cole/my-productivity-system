"""Local MCP stdio adapter. Authorization remains at the planning API boundary."""
import os
import logging
from urllib.parse import urlsplit
import httpx
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from mcp.server.mcpserver.exceptions import ToolError
logging.getLogger('httpx').setLevel(logging.WARNING)

server=MCPServer('Making Progress',instructions='Retrieve fresh tasks and calendars before planning. Present proposed changes and apply only when the user asks. An incomplete agenda does not establish availability. Task deadlines and work sessions are separate.')
READ=ToolAnnotations(readOnlyHint=True,destructiveHint=False,openWorldHint=True)
WRITE=ToolAnnotations(readOnlyHint=False,destructiveHint=False,openWorldHint=True)
DELETE=ToolAnnotations(readOnlyHint=False,destructiveHint=True,openWorldHint=True)

def request(method,path,**kwargs):
    write = kwargs.pop('_write', False)
    return_conflict = kwargs.pop('_return_conflict', False)
    token=os.environ.get('MP_API_WRITE_TOKEN') if write else os.environ.get('MP_API_TOKEN')
    if not token: raise ValueError('MP_API_TOKEN is required; use a separate read or write token')
    url=os.environ.get('MP_API_URL','http://localhost:8080').rstrip('/')
    parsed=urlsplit(url)
    if parsed.username or parsed.password or not (parsed.scheme=='https' or (parsed.scheme=='http' and parsed.hostname in ('localhost','127.0.0.1','::1'))):
        raise ValueError('Use HTTPS except for loopback')
    with httpx.Client(base_url=url,headers={'Authorization':'Bearer '+token},timeout=60) as client:
        try: response=client.request(method,path,**kwargs)
        except httpx.RequestError: raise ToolError('Planning API unavailable or timed out.') from None
        if response.status_code==409 and return_conflict:
            try: detail=response.json().get('detail')
            except (ValueError,AttributeError): detail=None
            if isinstance(detail,dict):
                conflicts=detail.get('conflicts',[])
                if not isinstance(conflicts,list): conflicts=[]
                candidates=detail.get('candidates',[])
                if not isinstance(candidates,list): candidates=[]
                return {'_conflict':{'message':str(detail.get('message','Conflict'))[:300],
                        'conflicts':[{k:e[k] for k in ('uid','event_id','title','start','end') if k in e} for e in conflicts[:20] if isinstance(e,dict)],
                        'candidates':[{k:e[k] for k in ('id','title','parent_project_id') if k in e} for e in candidates[:20] if isinstance(e,dict)],
                        'truncated':len(conflicts)>20 or len(candidates)>20}}
            return {'_conflict':{'message':str(detail or 'Conflict; refresh before retrying')[:300]}}
        if response.status_code==422:
            raise ToolError('Planning API HTTP 422; input is invalid or outside working hours without explicit permission.')
        if response.is_error: raise ToolError(f'Planning API HTTP {response.status_code}; request failed or data is unavailable.')
        return response.json()

@server.tool(annotations=READ)
def get_agenda(start:str,end:str)->dict:
    """Read events within a positive range of at most 31 days. Check complete/errors."""
    return request('GET','/api/agenda',params={'start':start,'end':end})
@server.tool(annotations=READ)
def list_tasks(project:int|None=None,due_before:str|None=None,completed:bool=False,cursor:int=1)->dict:
    """Read one page of up to 100 tasks; follow next_cursor."""
    return request('GET','/api/tasks',params={k:v for k,v in locals().items() if v is not None})
@server.tool(annotations=READ)
def list_projects(cursor:int=1)->dict:
    """Read available task projects, including Inbox."""
    return request('GET','/api/projects',params={'cursor':cursor})
@server.tool(annotations=READ)
def list_calendars()->list:
    """List calendars and configured selection used for availability."""
    return request('GET','/api/calendars')
@server.tool(annotations=WRITE)
def create_task(title:str,project:int|None=None,due_date:str|None=None,description:str='')->dict:
    """Create a task; missing project uses Inbox. Dates must include a timezone."""
    return request('POST','/api/tasks',json=locals())
@server.tool(annotations=WRITE)
def update_task(task_id:int,title:str|None=None,description:str|None=None,due_date:str|None=None,clear_due_date:bool=False)->dict:
    """Edit basic task fields. clear_due_date explicitly removes its deadline."""
    data={k:v for k,v in {'title':title,'description':description,'due_date':due_date}.items() if v is not None}
    if clear_due_date: data['due_date']=None
    return request('PATCH',f'/api/tasks/{task_id}',json=data)
@server.tool(annotations=WRITE)
def complete_task(task_id:int)->dict:
    """Complete a task without deleting its work sessions."""
    return request('POST',f'/api/tasks/{task_id}/complete')
@server.tool(annotations=READ)
def find_free_time(start:str,end:str,duration_minutes:int=30)->dict:
    """Find windows in configured daily working hours. Fails if a selected calendar is unavailable."""
    return request('GET','/api/free-time',params=locals())
@server.tool(annotations=WRITE)
def schedule_task(task_id:int,start:str,duration_minutes:int,operation_id:str)->dict:
    """Create one linked session after checking conflicts. Reuse exactly the same operation_id and payload when retrying."""
    return request('POST','/api/sessions',json=locals())
@server.tool(annotations=WRITE)
def move_work_session(session_id:str,start:str,duration_minutes:int,etag:str)->dict:
    """Move an ordinary session using the ETag from a fresh agenda; recurring edits are rejected."""
    return request('PATCH',f'/api/sessions/{session_id}',json={'start':start,'duration_minutes':duration_minutes,'etag':etag})
@server.tool(annotations=DELETE)
def delete_work_session(session_id:str,etag:str)->dict:
    """Delete an ordinary session using its fresh ETag. Task is retained."""
    return request('DELETE',f'/api/sessions/{session_id}',params={'etag':etag})

if __name__=='__main__': server.run(transport='stdio')
