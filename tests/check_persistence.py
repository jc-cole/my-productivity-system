"""Verify the known fixture after recreation or an isolated backup restore."""
import json
import os
from pathlib import Path
import httpx
from dotenv import dotenv_values
root=Path(os.environ['MP_TEST_ROOT']);fixture=Path(os.environ.get('MP_FIXTURE_ROOT',str(root)))
s=dotenv_values(root/'.env');e=json.loads((fixture/'test-expected.json').read_text())
c=httpx.Client(base_url=s['PUBLIC_ORIGIN'],headers={'Authorization':'Bearer '+s['API_READ_TOKEN']},timeout=30)
r=c.get('/api/dashboard',params={'start':'2026-11-01T00:00:00Z','end':'2026-11-10T00:00:00Z'});assert r.is_success,r.text
d=r.json();assert d['note']==e['note'], 'note lost'
assert d['agenda']['complete'], d['agenda']['errors']
assert any(row['uid']=='dst-test' for row in d['agenda']['events']), 'calendar recurrence lost'
u=httpx.get(s['VIKUNJA_PUBLIC_URL']+f"/api/v1/tasks/{e['task_id']}",headers={'Authorization':'Bearer '+s['VIKUNJA_TOKEN']});assert u.json()['done'],'task completion lost'
print('PASS persisted Vikunja task, Radicale events, planning note, and credentials')
