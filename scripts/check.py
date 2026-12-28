#!/usr/bin/env python3
"""Fast checks, using isolated temporary Compose configuration."""
from pathlib import Path
import subprocess
import tempfile
import shutil
import sys
import os
ROOT = Path(__file__).resolve().parents[1]
def run(*args, **kwargs):
    print('+', ' '.join(args), flush=True)
    subprocess.run(args, check=True, cwd=ROOT, **kwargs)
python = ROOT / '.venv/bin/python'
if not python.exists():
    run('python3', '-m', 'venv', str(ROOT / '.venv'))
run(str(python), '-m', 'pip', 'install', '-q', '-r', 'requirements.lock')
run(str(python), '-m', 'pytest', '-q')
with tempfile.TemporaryDirectory(prefix='mp-frontend-') as tmp:
    shutil.copytree(ROOT / 'frontend', Path(tmp) / 'frontend', ignore=shutil.ignore_patterns('node_modules', 'dist'))
    run('docker', 'run', '--rm', '--user', f'{os.getuid()}:{os.getgid()}', '-e', 'HOME=/tmp', '-v', f'{tmp}/frontend:/app', '-w', '/app', 'node:24.11.1-alpine@sha256:682368d8253e0c3364b803956085c456a612d738bd635926d73fa24db3ce53d7', 'sh', '-c', 'npm ci && npm run build')
with tempfile.TemporaryDirectory(prefix='mp-compose-') as tmp:
    for name in ('compose.yaml', '.env.example'):
        shutil.copy(ROOT / name, Path(tmp) / ('.env' if name == '.env.example' else name))
    subprocess.run(['docker', 'compose', 'config', '--quiet'], cwd=tmp, check=True)
