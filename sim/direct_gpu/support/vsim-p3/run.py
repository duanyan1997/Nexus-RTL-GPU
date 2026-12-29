"""Prepare the isolated adapter using the locked compiler sources."""
import hashlib, shutil, subprocess
from pathlib import Path
G = Path(__file__).resolve().parents[3]
E = Path(__file__).resolve().parent.parent / "vsim-p2-entry"
CANDIDATE = "fe0a422b6d44bcf5d8253b8566849748338924181665bdc2f046a05d4b94a444"

def sha(data):
    return hashlib.sha256(data).hexdigest()

def digest(f):
    return sha(f.read_bytes())

def overlay(out):
    src=G/'direct_gpu'
    dest=out/'p3'
    dest.mkdir()
    paths=[*sorted((src/'p2').glob('*.py')),src/'p3/domain.py']
    for m in (E.parent/'vsim-p2/SHA256SUMS',E/'SHA256SUMS'):
        for line in m.read_text().splitlines():
            h,k=line.split('  ',1)
            assert digest(m.parent/k)==h,k
    for f in paths:
        shutil.copyfile(f,dest/f.name)
    patch=src/'p3/entry.patch'
    subprocess.run(['git','apply','--whitespace=error',str(patch)],cwd=dest,check=True)
    return {p.name:digest(p) for p in sorted(dest.glob('*.py'))}
