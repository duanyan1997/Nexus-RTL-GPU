"""Atomic download acceptance and restart-safe artifact extraction."""
import hashlib
import json
from pathlib import Path
import tarfile
import uuid

def digest(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()

def accept_download(destination, expected, fetch):
    destination=Path(destination)
    if destination.exists() and digest(destination)==expected:return destination
    partial=destination.with_suffix(destination.suffix+'.download')
    fetch(partial)
    if digest(partial)!=expected:raise ValueError('downloaded archive SHA mismatch')
    partial.replace(destination)
    return destination

def verify_files(directory):
    directory=Path(directory).resolve()
    for row in json.loads((directory/'archive-manifest.json').read_text()):
        p=(directory/row['path']).resolve()
        if not p.is_relative_to(directory) or not p.is_file() or p.stat().st_size!=row['bytes'] or digest(p)!=row['sha256']:
            raise ValueError('artifact changed: '+row['path'])

def extract_verified(archive,destination,expected):
    archive=Path(archive);destination=Path(destination)
    if digest(archive)!=expected:raise ValueError('archive SHA mismatch before extraction')
    marker=destination/'EXTRACTION.json'
    try:completed=json.loads(marker.read_text()) if marker.is_file() else {}
    except (json.JSONDecodeError,UnicodeDecodeError):completed={}
    if isinstance(completed,dict) and completed.get('sha256')==expected:
        verify_files(destination);return destination
    # A partial old directory is preserved. A fresh sibling avoids trusting it.
    if destination.exists():destination=destination.with_name(destination.name+'-'+uuid.uuid4().hex[:8])
    destination.mkdir(parents=True,exist_ok=False)
    with tarfile.open(archive) as t:t.extractall(destination,filter='data')
    verify_files(destination)
    temp=destination/'EXTRACTION.tmp'
    temp.write_text(json.dumps(dict(sha256=expected)))
    temp.replace(destination/'EXTRACTION.json')
    return destination
def successful_parent(accounting, job):
    rows = [line.split('|') for line in accounting.splitlines()]
    parent = [fields for fields in rows if fields[0] == job]
    if len(parent) != 1 or parent[0][1:3] != ['COMPLETED', '0:0']:
        raise ValueError(f'Slurm parent job {job} lacks a unique COMPLETED 0:0 receipt')
    return parent[0]

