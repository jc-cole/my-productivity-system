import io
import json
import runpy
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
import urllib.request

import pytest

HELPER = Path(__file__).resolve().parents[1] / 'scripts/vikunja-token-remote.py'
NEW = 'tk_' + 'newtoken' * 5
OLD = 'tk_' + 'oldtoken' * 5


def run_rotation(tmp_path, monkeypatch, fail_recreate=False):
    env = tmp_path / '.env'
    original = f"VIKUNJA_TOKEN='{OLD}'\nAPI_READ_TOKEN=read-token\n"
    env.write_text(original)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, 'stdin', io.StringIO(json.dumps({'token': NEW})))
    calls = []

    def compose(args, **kwargs):
        calls.append(args)
        fail = fail_recreate and len(calls) == 2
        return SimpleNamespace(returncode=int(fail))

    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *args): pass

    monkeypatch.setattr(subprocess, 'run', compose)
    monkeypatch.setattr(urllib.request, 'build_opener', lambda *args: SimpleNamespace(open=lambda *a, **k: Response()))
    if fail_recreate:
        with pytest.raises(SystemExit, match='previous configuration was restored'):
            runpy.run_path(str(HELPER), run_name='__main__')
    else:
        runpy.run_path(str(HELPER), run_name='__main__')
    return env, original, calls


def test_token_rotation_installs_without_printing_secret(tmp_path, monkeypatch, capsys):
    env, _, calls = run_rotation(tmp_path, monkeypatch)
    assert f'VIKUNJA_TOKEN={NEW}' in env.read_text()
    assert env.stat().st_mode & 0o777 == 0o600
    assert not (tmp_path / '.env.vikunja-token-previous').exists()
    assert len(calls) == 2
    assert NEW not in capsys.readouterr().out


def test_token_rotation_restores_previous_configuration(tmp_path, monkeypatch):
    env, original, calls = run_rotation(tmp_path, monkeypatch, fail_recreate=True)
    assert env.read_text() == original
    assert len(calls) == 3
    assert not (tmp_path / '.env.vikunja-token-previous').exists()
