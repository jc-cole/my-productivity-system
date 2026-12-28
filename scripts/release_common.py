"""Small, testable release safety rules shared with the VM helper."""
from pathlib import Path
import hashlib
import json
import re

SERVICES = ('vikunja', 'radicale', 'planner')
# These files can affect schema compatibility. Changes to upstream images are
# checked independently. This is deliberately conservative, not a migration detector.
STATE_FILES = ('backend/mp/store.py', 'deploy/radicale.conf', 'requirements.lock', 'deploy/state-version')

def digest_files(root, names):
    h = hashlib.sha256()
    for name in names:
        p = Path(root) / name
        h.update(name.encode() + b'\0')
        h.update(p.read_bytes())
        h.update(b'\0')
    return h.hexdigest()

def render_images(source, images):
    """Replace only each service's image line; retain Compose interpolation."""
    section = None
    found = set()
    output = []
    for line in source.splitlines(keepends=True):
        m = re.match(r'^  ([a-z][a-z0-9_-]*):\s*$', line.rstrip('\n'))
        if m: section = m.group(1)
        if section in images and re.match(r'^    image:\s+', line):
            if section in found: raise ValueError('Duplicate image for ' + section)
            line = '    image: ' + images[section] + '\n'
            found.add(section)
        output.append(line)
    if found != set(images): raise ValueError('Expected exactly one image per application service')
    return ''.join(output)

def schema_safe(previous, candidate):
    """False means backup required and image-only rollback cannot be assumed safe."""
    return (not candidate.get('force_state_change', False)
            and previous.get('state_hash') is not None
            and previous.get('state_hash') == candidate.get('state_hash')
            and previous.get('images', {}).get('vikunja') == candidate['images']['vikunja']
            and previous.get('images', {}).get('radicale') == candidate['images']['radicale'])

def validate_release_id(value):
    if not re.fullmatch(r'[0-9]{8}T[0-9]{6}Z-[0-9a-f]{12}', value):
        raise ValueError('Invalid release ID')
    return value

def atomic_json(path, value):
    path = Path(path); temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(value, indent=2, sort_keys=True) + '\n')
    temp.chmod(0o600); temp.replace(path)
