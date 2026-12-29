"""Stage trusted project manifests under one registered SCC2 policy. WSL CPU only."""
from pathlib import Path
import argparse,sys,shutil,subprocess,json,hashlib
HERE=Path(__file__).resolve().parent
G=HERE.parents[1]
T=G/'direct_gpu/support/vsim-p3'
sys.path[:0] = [str(G/'direct_gpu'), str(G/'runner'), str(G/'direct_gpu/support/vsim-p2-entry')]
sys.path.insert(0,str(T))
from run import overlay,CANDIDATE
import build as b
from case_contract import load_stimulus
from command_process import atomic

VARIANT='d7d225c-minfix-scc2'
POLICY='478299a43d66d060b19d217a11b0067e94788d79f0b47bf75e6732e3f826321c'
BRIDGE='b14500fd5c854bebebc7684f840e94b001df8bfa64710017c85f0982c4d2940c'
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def read(p):return json.loads(p.read_bytes())
def capture(path,dst):
    request,files=load_stimulus(path)
    dst.mkdir()
    user=dst/'user'
    user.mkdir()
    for f,k in [(path,'stimulus.json'),*files]:
        target=user/k
        target.parent.mkdir(exist_ok=True,parents=True)
        with target.open('xb') as out:out.write(f.read_bytes())
    def inputs():
        return {f.relative_to(user).as_posix():digest(f) for f in user.rglob('*') if f.is_file()}
    before=inputs()
    scripts=overlay(dst)
    (dst/'p3').rename(dst/'p2')
    (dst/'p2/__init__.py').touch()
    assert digest(b.BIN/'vsim-tool')==CANDIDATE and digest(b.BIN/'bridge_nexus_seq.py')==BRIDGE
    meta=dict(compiler=VARIANT,policy=POLICY,head=b.LOCK['source_head'],image=b.LOCK['wsl_image'],
              vsim=CANDIDATE,bridge=BRIDGE,overlay=scripts)
    atomic(dst/'binding.json',dict(inputs=before,identity=meta))
    try:
        b.container(dst,'capture',"""
          py=/workspace/.venv-new/bin/python
          "$py" /study/experiments/current-nexus/verify_runtime.py > identity.log
          "$py" -B - > execution.log 2>&1 <<'PY'
import sys,runpy
from pathlib import Path
sys.path.insert(0,'/out')
import p2
api=runpy.run_path('/study/direct_gpu/p2/stimulus.py')
import p2.entry
assert Path(p2.entry.__file__).resolve()==Path('/out/p2/entry.py')
api['inside']()
PY
        """,[],variant=VARIANT)
    except subprocess.CalledProcessError:
        if not (dst/'result.json').is_file() or read(dst/'result.json').get('status')!='STOP':
            raise
    assert before==inputs() and digest(dst/'identity/nexus-runtime.json')==POLICY
    assert b'CURRENT-NEXUS-VERIFIED' in (dst/'identity.log').read_bytes()
    assert all(digest(dst/'p2'/k)==v for k,v in scripts.items())
    return read(dst/'result.json')

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--stimulus',type=Path,nargs='+',required=True)
    parser.add_argument('--out',type=Path,required=True)
    opt=parser.parse_args()
    out=opt.out.resolve()
    out.mkdir(exist_ok=False)
    names=[f'c{i:03d}' for i in range(len(opt.stimulus))]
    atomic(out/'requests.json',dict(zip(names,[str(p.resolve()) for p in opt.stimulus],strict=True)))
    ok=True
    for n,path in zip(names,opt.stimulus,strict=True):
        result=capture(path.resolve(),out/n)
        print(n,result['status'],result.get('top',result.get('phase')),result.get('error','')[:170],flush=True)
        ok &= result['status']=='CPU_MATCH'
    return 0 if ok else 2
if __name__=='__main__':
    if not __debug__:raise RuntimeError('assertions required')
    sys.exit(main())
