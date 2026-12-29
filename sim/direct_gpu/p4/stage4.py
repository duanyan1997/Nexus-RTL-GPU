"""Build all PTX from current CPU-qualified inputs. No historical PTX required."""
from verify4 import cases,payload,h,load,sha,archive,G,T,S,R,Path
from device import compile_new
import json,io,tarfile,sys

def compile_current(stage,new,cpu):
    lock=G/'direct_gpu/compiler.json'
    assert h(lock)=='84ecf34408191c3945055acc992c17e118e003108c7cc9879974a7ac2ecc41de', 'compiler lock mismatch'
    info=load(lock)
    tools={k:info['tools'][k] for k in ('opt','llc','lower_device.cpp')}
    assert tools['lower_device.cpp']==h(G/'direct_gpu/lower_device.cpp')
    compile_new(stage,new,cpu,tools,info['image'])

def stage(roots,dest):
    ident,entries=cases(roots)
    dest.mkdir(exist_ok=False)
    cpu,new,mapping={},{},{}
    for n,(root,c) in entries.items():
        d=root/'cpu'
        key=h(d/'design.ll')+'-'+h(d/'runtime.json')
        source='current'
        new[n]=key
        for f in ('runtime.json','design.ll'):cpu[n+'/'+f]=(d/f).read_bytes()
        mapping[n]=dict(key=key,origin=source)
    if new:compile_current(dest,sorted(new),cpu)
    for n in entries:mapping[n]['digest']=h(dest/n/'device.ptx')
    report=dict(mapping=mapping,new=load(dest/'compiler.json') if new else None)
    (dest/'lowering.json').write_text(json.dumps(report,sort_keys=True,indent=2),encoding='utf8')
    data=payload(roots,dest)
    path=dest/'inputs.tar.gz'
    with tarfile.open(path,'x:gz',format=tarfile.GNU_FORMAT) as t:
        for k,v in sorted(data.items()):
            m=tarfile.TarInfo(k)
            m.size=len(v)
            m.mode=0o755 if k=='job.sh' else 0o644
            t.addfile(m,io.BytesIO(v))
    print('P4_STAGE_OK',len(entries),'new',len(new),'reused',len(entries)-len(new),h(path))

if __name__=='__main__':
    if not __debug__:raise RuntimeError('assertions required')
    dest,*roots=(Path(p).resolve() for p in sys.argv[1:])
    stage(roots,dest)
