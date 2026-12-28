import importlib.util
from pathlib import Path
import pytest
spec=importlib.util.spec_from_file_location('release_common',Path('scripts/release_common.py'))
mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)

def test_image_rewrite_is_scoped_and_preserves_compose_interpolation():
    source=Path('compose.yaml').read_text()
    result=mod.render_images(source,{'vikunja':'img:v','radicale':'img:r','planner':'img:p'})
    assert result.count('    image: img:')==3
    assert '${DASHBOARD_PORT:-8080}' in result and '${VIKUNJA_JWT_SECRET:' in result
    with pytest.raises(ValueError): mod.render_images(source,{'unknown':'img:x'})

def test_rollback_safety_requires_known_unchanged_state_and_upstreams():
    current={'state_hash':'a','images':{'vikunja':'v','radicale':'r'}}
    candidate={'state_hash':'a','images':{'vikunja':'v','radicale':'r'}}
    assert mod.schema_safe(current,candidate)
    assert not mod.schema_safe({},candidate)
    assert not mod.schema_safe(current,{**candidate,'state_hash':'b'})
    assert not mod.schema_safe(current,{**candidate,'images':{'vikunja':'new','radicale':'r'}})

def test_release_id_rejects_paths():
    assert mod.validate_release_id('20261228T123456Z-012345abcdef')
    with pytest.raises(ValueError): mod.validate_release_id('../runtime')

def test_explicit_state_change_blocks_automatic_image_rollback():
    old={'state_hash':'x','images':{'vikunja':'v','radicale':'r'}}
    new={'state_hash':'x','images':{'vikunja':'v','radicale':'r'},'force_state_change':True}
    assert not mod.schema_safe(old,new)

def test_compose_rejects_public_ports_and_mount_changes(monkeypatch,tmp_path):
    import copy,sys
    sys.path.insert(0,str(Path('scripts').resolve()))
    spec=importlib.util.spec_from_file_location('release_remote',Path('scripts/release_remote.py'))
    helper=importlib.util.module_from_spec(spec);spec.loader.exec_module(helper)
    monkeypatch.setattr(helper,'ROOT',tmp_path)
    mount={'type':'bind','source':str(tmp_path/'runtime/planner'),'target':'/data'}
    services={name:{'ports':[{'host_ip':'127.0.0.1'}],'volumes':[]} for name in mod.SERVICES}
    services['planner']['volumes']=[mount]
    current={'name':'fixture','services':services}
    helper.validate_config(copy.deepcopy(current),current)
    changed=copy.deepcopy(current);changed['services']['planner']['ports'][0]['host_ip']='0.0.0.0'
    with pytest.raises(RuntimeError,match='Non-loopback'): helper.validate_config(changed,current)
    changed=copy.deepcopy(current);changed['services']['planner']['ports']=[]
    with pytest.raises(RuntimeError,match='Published ports changed'): helper.validate_config(changed,current)
    changed=copy.deepcopy(current);changed['services']['planner']['volumes'][0]['read_only']=True
    with pytest.raises(RuntimeError,match='Persistent bind'): helper.validate_config(changed,current)
    changed=copy.deepcopy(current);changed['name']='other'
    with pytest.raises(RuntimeError,match='project name'):helper.validate_config(changed,current)

def test_tunnel_files_update_without_starting_disabled_service(monkeypatch,tmp_path):
    import sys
    sys.path.insert(0,str(Path('scripts').resolve()))
    spec=importlib.util.spec_from_file_location('release_remote_disabled',Path('scripts/release_remote.py'))
    helper=importlib.util.module_from_spec(spec);spec.loader.exec_module(helper)
    calls=[]
    monkeypatch.setattr(helper,'changed_tunnel',lambda stage:['mcp-launch.py'])
    monkeypatch.setattr(helper,'tunnel_active',lambda:False)
    monkeypatch.setattr(helper,'run',lambda *args,**kw:calls.append(args))
    assert helper.install_tunnel(tmp_path)
    assert any('install' in call for call in calls)
    assert not any('restart' in call for call in calls)

@pytest.mark.parametrize('failure,should_restore',[('application',True),('upstream',False)])
def test_activation_rolls_back_only_known_safe_application_failure(monkeypatch,tmp_path,failure,should_restore):
    import json,sys
    sys.path.insert(0,str(Path('scripts').resolve()))
    spec=importlib.util.spec_from_file_location('release_remote_failure',Path('scripts/release_remote.py'))
    helper=importlib.util.module_from_spec(spec);spec.loader.exec_module(helper)
    root=tmp_path;releases=root/'.releases';stage=releases/'staging';previous=releases/'before'
    for directory in (root/'deploy',stage/'deploy',previous/'deploy'):directory.mkdir(parents=True,exist_ok=True)
    for directory in (root,previous):
        (directory/'compose.yaml').write_text('old')
        (directory/'deploy/radicale.conf').write_text('same')
    (stage/'compose.yaml').write_text('new')
    (stage/'deploy/radicale.conf').write_text('same')
    (stage/'metadata.json').write_text(json.dumps({'id':'candidate','previous':'before','rollback_safe':True,'tunnel':False}))
    monkeypatch.setattr(helper,'ROOT',root);monkeypatch.setattr(helper,'RELEASES',releases)
    monkeypatch.setattr(helper,'FILES',('compose.yaml','deploy/radicale.conf'))
    monkeypatch.setattr(helper,'changed_tunnel',lambda stage:[])
    monkeypatch.setattr(helper,'compose',lambda *args,**kwargs:None)
    monkeypatch.setattr(helper,'install_tunnel',lambda stage:None)
    results=iter([(failure,'failure'),('ok','restored')])
    monkeypatch.setattr(helper,'local_health',lambda *args:next(results))
    with pytest.raises(RuntimeError):helper.activate(stage,1)
    assert (root/'compose.yaml').read_text()==('old' if should_restore else 'new')
    assert (releases/'pending.json').exists() is (not should_restore)
