"""P8 CPU qualification and selected-only lowering. Uses P4 controls and P7 region IR."""
import io,sys,json,tarfile,time
from pathlib import Path
HERE=Path(__file__).resolve().parent
D=HERE.parent
sys.path.insert(0,str(D/'p7'))
from build7 import plan,build,check
from stage4 import cases,payload,h,load,sha,compile_current
from verify4 import archive

def route(cpu,c,backend):
    if backend not in ('auto','original'):raise ValueError('bad backend')
    if backend=='original':return None,dict(route='original',reason='default')
    return plan((cpu/'design.ll').read_text(),load(cpu/'runtime.json'),c,offline=True)

def generate(roots,stage,backend,repeats):
    if not 1<=repeats<=1000:raise ValueError('invalid repeat count')
    identity,entries=cases(roots)
    stage.mkdir()
    mapping={};routes={};new=[];cpu={}
    for n,(root,c) in entries.items():
        d=root/'cpu'
        k=h(d/'design.ll')+'-'+h(d/'runtime.json')
        start=time.perf_counter_ns()
        p,r=route(d,c,backend)
        r['plan_ns']=time.perf_counter_ns()-start
        print(n,c['top'],r['route'],r.get('reason',r.get('groups')),flush=True)
        if p:
            origin='regional'
            (stage/n).mkdir()
            r['build']=build(stage/n,p)
        else:
            origin='current'
            new.append(n)
            for f in ('runtime.json','design.ll'):cpu[n+'/'+f]=(d/f).read_bytes()
        routes[n]=r
        mapping[n]=dict(key=k,origin=origin)
    if new:compile_current(stage,new,cpu)
    for n in entries:mapping[n]['digest']=h(stage/n/'device.ptx')
    meta=dict(mapping=mapping,routes=routes,backend=backend,repeats=repeats,new=load(stage/'compiler.json') if new else None)
    (stage/'lowering.json').write_text(json.dumps(meta,sort_keys=True,indent=2))
    print('P8_STAGE_OK',len(routes),len(new))

def bundle(roots,stage,campus=False):
    data=payload(roots,stage,campus)
    meta=json.loads(data['build.json'])['compiler']
    entries=cases(roots)[1]
    assert entries.keys()==meta['routes'].keys() and 1<=meta['repeats']<=1000
    for n,(root,c) in entries.items():
        p,r=route(root/'cpu',c,meta['backend'])
        recorded=meta['routes'][n]
        assert all(recorded[k]==v for k,v in r.items())
        assert bool(p)==(meta['mapping'][n]['origin']=='regional')
        if p:
            b=recorded['build']
            assert b['ir']==sha(p.module(False).encode()) and b['qualification']['split']['ir']==sha(p.module(True).encode())
            assert b['ptx']==sha(data[n+'/device.ptx'])
    data['device7.py']=(D/'p7/device7.py').read_bytes()
    data['device8.py']=(HERE/'device8.py').read_bytes()
    job=data['job.sh']
    head,rest=job.split(b'"$py" -B -u - "$dst"')
    body,tail=rest.split(b'\nPY\n')
    assert b'from replay_gpu import run' in body and b'P3_REPLAY_DONE' in tail
    data['job.sh']=head+b'"$py" -B -u device8.py "$dst" "$gpu"\n'+tail.replace(b'P3_REPLAY_DONE',b'P8_REPLAY_DONE')
    data['inputs.sha256']=''.join(f'{sha(data[k])}  {k}\n' for k in sorted(data) if k!='inputs.sha256').encode()
    return data

def package(path,data):
    with tarfile.open(path,'x:gz',format=tarfile.GNU_FORMAT) as t:
        for k,v in sorted(data.items()):
            m=tarfile.TarInfo(k)
            m.size=len(v)
            m.mode=0o755 if k=='job.sh' else 0o644
            t.addfile(m,io.BytesIO(v))
    with path.open('rb') as f:assert archive(f)==data

if __name__=='__main__':
    if not __debug__:raise RuntimeError('assertions required')
    out,backend,count,*args=sys.argv[1:]
    generate([Path(i).resolve() for i in args],Path(out).resolve(),backend,int(count))
