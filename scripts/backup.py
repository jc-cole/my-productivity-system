#!/usr/bin/env python3
"""Stop writers for a consistent backup. Run from this repository with Docker access."""
import argparse
from datetime import datetime, timezone
import os
import json
import re
from pathlib import Path
import subprocess
import tarfile

ROOT=Path(__file__).resolve().parents[1]
parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,default=ROOT/'backups');parser.add_argument('--keep',type=int,default=14);args=parser.parse_args()
if args.keep<1:parser.error('--keep must be positive')
os.chdir(ROOT);os.umask(0o077)
compose=['docker','compose']
if args.output.resolve().is_relative_to((ROOT/'runtime').resolve()):parser.error('Backup output cannot be inside runtime')
args.output.mkdir(parents=True,exist_ok=True);args.output.chmod(0o700)
backup=args.output/('making-progress-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.tar.gz')
# Remember exactly which services were running, so a backup does not start stopped services.
running=subprocess.check_output(compose+['ps','--services','--status','running'],text=True).split()
if running:subprocess.run(compose+['stop',*running],check=True)
try:
    with tarfile.open(backup.with_suffix('.partial'),'w:gz') as archive:
        for name in ['runtime','.env','compose.yaml','deploy']:
            archive.add(ROOT/name,arcname=name,recursive=True)
        # Release snapshots contain configuration and image IDs, not tunnel credentials.
        pointer=ROOT/'.releases/current.json'
        if pointer.exists():
            state=json.loads(pointer.read_text())
            archive.add(pointer,arcname='.releases/current.json')
            for name in {state.get('current'),state.get('previous')} - {None}:
                if name!='baseline' and not re.fullmatch(r'[0-9]{8}T[0-9]{6}Z-[0-9a-f]{12}',name):
                    raise ValueError('Invalid saved release ID')
                path=ROOT/'.releases'/name
                if not path.is_dir(): raise ValueError('Saved release directory missing')
                archive.add(path,arcname='.releases/'+name,recursive=True)
    backup.with_suffix('.partial').replace(backup)
finally:
    if running:subprocess.run(compose+['start',*running],check=True)
for old in sorted(args.output.glob('making-progress-*.tar.gz'),reverse=True)[args.keep:]:old.unlink()
print(backup)
