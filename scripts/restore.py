#!/usr/bin/env python3
"""Restore only into a new, isolated destination. Never touches a running stack."""
import argparse
import os
from pathlib import Path
import tarfile
parser=argparse.ArgumentParser();parser.add_argument('archive',type=Path);parser.add_argument('destination',type=Path);args=parser.parse_args()
os.umask(0o077)
if args.destination.exists():parser.error('Destination already exists. Choose a NEW directory; live data will not be overwritten.')
with tarfile.open(args.archive,'r:gz') as archive:
    for item in archive.getmembers():
        if item.issym() or item.islnk() or item.isdev() or Path(item.name).is_absolute() or '..' in Path(item.name).parts:
            raise SystemExit('Unsafe archive entry rejected: '+item.name)
    args.destination.mkdir(parents=True,mode=0o700)
    archive.extractall(args.destination,filter='data')
print('Restored to '+str(args.destination)+'. Set a NEW Compose project name and unused loopback ports in its .env before starting. See docs/operations.md.')
