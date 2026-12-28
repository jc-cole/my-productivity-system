#!/usr/bin/env python3
"""Isolated, persistent development stack; never reads the production .env."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
DEV = ROOT / '.dev'
def run(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)

def main():
    if len(sys.argv) > 1 and sys.argv[1] == 'down':
        if (DEV / '.env').exists():
            run('docker', 'compose', '-f', 'compose.yaml', '-f', '../compose.dev.yaml', 'down', cwd=DEV)
        return
    DEV.mkdir(mode=0o700, exist_ok=True)
    for name in ('compose.yaml', 'Dockerfile', 'requirements.lock', 'requirements-radicale.lock', '.env.example', '.dockerignore'):
        shutil.copy2(ROOT / name, DEV / name)
    for name in ('backend', 'frontend', 'deploy', 'scripts'):
        shutil.copytree(ROOT / name, DEV / name, dirs_exist_ok=True, ignore=shutil.ignore_patterns('node_modules', 'dist', '__pycache__'))
    python = ROOT / '.venv/bin/python'
    if not python.exists():
        run('python3', '-m', 'venv', str(ROOT / '.venv'))
    try:
        run(str(python), '-c', 'import bcrypt, caldav, httpx, dotenv', stdout=subprocess.DEVNULL)
    except subprocess.CalledProcessError:
        run(str(python), '-m', 'pip', 'install', '-r', str(ROOT / 'requirements.lock'))
    envfile = DEV / '.env'
    if not envfile.exists():
        run(str(python), str(DEV / 'scripts/bootstrap.py'), '--configure-only', cwd=DEV)
        # Use the venv interpreter to update generated values without exposing them.
        code = """from dotenv import dotenv_values
from pathlib import Path
p=Path('.env'); v=dict(dotenv_values(p)); v.update(COMPOSE_PROJECT_NAME='making-progress-dev', DASHBOARD_PORT='18080', TASKS_PORT='18081', CALENDAR_PORT='18082', PUBLIC_ORIGIN='http://localhost:5173', VIKUNJA_PUBLIC_URL='http://localhost:18081'); p.write_text(''.join(f\"{k}='{x}'\\n\" for k,x in v.items())); p.chmod(0o600)
"""
        run(str(python), '-c', code, cwd=DEV)
    run(str(python), str(DEV / 'scripts/bootstrap.py'), cwd=DEV)
    run('docker', 'compose', '-f', 'compose.yaml', '-f', '../compose.dev.yaml', 'up', '-d', cwd=DEV)
    print('Development dashboard: http://localhost:5173')
    print('Development credentials: .dev/runtime/secrets/first-login.json; calendar credentials: .dev/.env')

if __name__ == '__main__':
    main()
