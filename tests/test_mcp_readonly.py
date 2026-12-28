import asyncio
import os
import sys
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mp import mcp_readonly as ro
from mp.mcp_server import request


def test_tools_are_read_only_and_no_write_surface():
    async def exercise():
        env={**os.environ,'MP_API_TOKEN':'test-token','MP_API_URL':'http://127.0.0.1:9','PYTHONPATH':'backend'}
        async with stdio_client(StdioServerParameters(command=sys.executable,args=['-m','mp.mcp_readonly'],env=env)) as (reader,writer):
            async with ClientSession(reader,writer) as client:
                await client.initialize()
                tools=(await client.list_tools()).tools
                assert {x.name for x in tools} == {'get_dashboard','get_agenda','get_tasks','get_task','get_projects','get_calendars','get_free_time','get_planning_note','get_planning_context','search_tasks','get_activity_history'}
                assert all(x.annotations.read_only_hint and not x.annotations.destructive_hint for x in tools)
                assert (await client.call_tool('get_planning_context',{})).is_error
    asyncio.run(exercise())

def test_opt_in_writes_have_accurate_annotations():
    async def exercise():
        env={**os.environ,'MP_API_TOKEN':'read-token','MP_API_WRITE_TOKEN':'write-token','MP_MCP_WRITES':'1','MP_API_URL':'http://127.0.0.1:9','PYTHONPATH':'backend'}
        async with stdio_client(StdioServerParameters(command=sys.executable,args=['-m','mp.mcp_readonly'],env=env)) as (reader,writer):
            async with ClientSession(reader,writer) as client:
                await client.initialize()
                tools={tool.name:tool for tool in (await client.list_tools()).tools}
                for name in ('create_project','create_task','update_task','complete_task','reopen_task','set_focus','set_estimate','schedule_session','move_session','update_planning_note','create_event','update_event'):
                    assert name in tools and not tools[name].annotations.read_only_hint
                assert tools['preview_session'].annotations.read_only_hint
                for name in ('create_project','create_task','schedule_session','create_event'):
                    assert tools[name].annotations.idempotent_hint and not tools[name].annotations.destructive_hint
                for name in ('update_task','complete_task','reopen_task','set_focus','set_estimate','move_session','update_event','update_planning_note'):
                    assert tools[name].annotations.destructive_hint and tools[name].annotations.open_world_hint
                assert not any('delete' in name for name in tools)
    asyncio.run(exercise())


def test_pagination_and_timezone(monkeypatch):
    seen=[]
    def mock(method,path,**kwargs):
        seen.append((path,kwargs))
        if path == '/api/config': return {'timezone':'America/New_York','work_start':9,'work_end':17,'buffer_minutes':10}
        return {'items':[], 'next_cursor':3}
    monkeypatch.setattr(ro,'request',mock)
    result=ro.get_tasks(cursor=2)
    assert result['data']['next_cursor']==3 and seen[-1][1]['params']['cursor']==2
    result=ro.search_tasks('assignment',completed=True,cursor=2)
    assert result['data']['next_cursor']==3 and seen[-1][1]['params']=={'search':'assignment','completed':True,'cursor':2}
    context=ro.get_planning_context()
    assert context['timezone']=='America/New_York' and context['local_time'].endswith(('-05:00','-04:00')) and context['buffer_minutes']==10

def test_compact_task_result_drops_upstream_metadata():
    task={'id':4,'title':'Fixture','project_id':2,'done':False,'due_date':None,'updated':'2026-01-01T00:00:00Z',
          'description':'<p>Read <strong>chapter</strong></p>','created_by':{'email':'private@example.invalid'},
          'labels':[{'id':1,'title':'School','created_by':{'email':'private@example.invalid'}}]}
    summary=ro.concise_task(task)
    assert 'description' not in summary and 'created_by' not in str(summary)
    assert summary['labels']==[{'id':1,'title':'School'}]
    detail=ro.concise_task(task,detail=True)
    assert detail['description']=='Read chapter' and 'email' not in str(detail)

def test_dashboard_includes_focus_estimate_and_project_name(monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    today=datetime.now(ZoneInfo('America/New_York')).date().isoformat()
    def fake(method,path,**kwargs):
        return {'timezone':'America/New_York','metadata':{'4':{'focus_day':today,'estimate':45}},
                'tasks':{'items':[{'id':4,'title':'Fixture','project_id':2,'done':False}],'next_cursor':None},
                'projects':{'items':[{'id':2,'title':'School','owner':{'email':'private@example.invalid'}}],'next_cursor':None},'focus':[]}
    monkeypatch.setattr(ro,'request',fake)
    data=ro.get_dashboard('2026-01-01T00:00:00Z','2026-01-02T00:00:00Z')['data']
    task=data['tasks']['items'][0]
    assert task['focus_today'] and task['estimate_minutes']==45 and task['project_name']=='School'
    assert 'email' not in str(data)


def test_api_error_does_not_disclose_response(monkeypatch):
    import httpx
    class FakeClient:
        def __init__(self,**kwargs): pass
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def request(self,*args,**kwargs): return httpx.Response(401,text='secret task or token')
    monkeypatch.setenv('MP_API_TOKEN','secret-token')
    monkeypatch.setattr(httpx,'Client',FakeClient)
    with pytest.raises(Exception) as exc: request('GET','/api/config')
    assert 'secret' not in str(exc.value) and '401' in str(exc.value)


def test_launcher_excludes_tunnel_credentials(monkeypatch, tmp_path):
    import runpy
    (tmp_path/'planner-read').write_text('reader-token')
    (tmp_path/'planner-url').write_text('http://127.0.0.1:8080')
    (tmp_path/'openai').write_text('runtime-secret')
    monkeypatch.setenv('CREDENTIALS_DIRECTORY',str(tmp_path))
    monkeypatch.setenv('CONTROL_PLANE_API_KEY','runtime-secret')
    def intercept(path,args,env):
        assert env['MP_API_TOKEN']=='reader-token'
        assert 'CONTROL_PLANE_API_KEY' not in env
        assert 'runtime-secret' not in repr(env)
        raise RuntimeError('intercepted')
    monkeypatch.setattr(os,'execve',intercept)
    with pytest.raises(RuntimeError,match='intercepted'):
        runpy.run_path('deploy/tunnel/mcp-launch.py',run_name='__main__')

def test_launcher_separates_write_credential(monkeypatch, tmp_path):
    import runpy
    (tmp_path/'planner-read').write_text('r'*40)
    (tmp_path/'planner-write').write_text('w'*40)
    (tmp_path/'planner-url').write_text('http://127.0.0.1:8080')
    monkeypatch.setenv('CREDENTIALS_DIRECTORY',str(tmp_path))
    def intercept(path,args,env):
        assert env['MP_API_TOKEN']=='r'*40 and env['MP_API_WRITE_TOKEN']=='w'*40
        assert env['MP_MCP_WRITES']=='1' and 'CONTROL_PLANE_API_KEY' not in env
        raise RuntimeError('intercepted')
    monkeypatch.setattr(os,'execve',intercept)
    with pytest.raises(RuntimeError,match='intercepted'):
        runpy.run_path('deploy/tunnel/mcp-launch.py',run_name='__main__')
