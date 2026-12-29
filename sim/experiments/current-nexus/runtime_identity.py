"""Check the mapped Nexus-native files, not just files sitting on disk."""
import hashlib
from pathlib import Path

def check_loaded(root, expected, mappings, require_all=False):
    root=Path(root).resolve()
    wanted={(root/name).resolve():sha for name,sha in expected.items()}
    names={p.name for p in wanted};found={}
    for line in mappings.splitlines():
        parts=line.split(maxsplit=5)
        if len(parts)<6:continue
        name=parts[5]
        if name.endswith(' (deleted)'):
            if Path(name.removesuffix(' (deleted)')).name in names:raise RuntimeError('mapped Nexus library was deleted')
            continue
        p=Path(name)
        if p.name not in names:continue
        p=p.resolve()
        if p not in wanted:raise RuntimeError('Nexus library loaded from another build: '+str(p))
        actual=hashlib.sha256(p.read_bytes()).hexdigest()
        if actual!=wanted[p]:raise RuntimeError('mapped Nexus library SHA differs: '+str(p))
        found[str(p)]=actual
    if require_all and set(map(Path,found))!=set(wanted):raise RuntimeError('not all pinned Nexus libraries are mapped')
    return found
