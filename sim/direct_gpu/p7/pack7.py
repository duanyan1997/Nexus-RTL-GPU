"""Extend a verified P4 H100 bundle, without editing the original replay kernel."""
import json,io,sys,tarfile
from pathlib import Path
from build7 import cases,load,check,plan,sha
from verify4 import payload
HERE=Path(__file__).resolve().parent
EXTRA=b'''while IFS= read -r n; do
    if test -f "$n/split.ptx"; then
        d="$dst/$n"
        "$ptxas" -arch=sm_90 --verbose "$n/split.ptx" -o "$d/split.cubin" 2>"$d/split.log"
    fi
done < loads.txt
"$py" -B -u device7.py "$dst" "$gpu"
'''
def bundle(stage,pairs):
    roots=[root for root,_ in pairs]
    data=payload(roots,stage)
    selected={}
    for root,regions in pairs:
        identity,items=cases([root])
        record=load(regions/'regions.json')
        check(identity==record['identity'] and items.keys()==record['reports'].keys(),'input identity')
        for local,(path,c) in items.items():
            name=f'c{len(selected):03d}'
            cpu=path/'cpu'
            p,route=plan((cpu/'design.ll').read_text(),load(cpu/'runtime.json'),c,offline=True)
            r=record['reports'][local]
            check(all(r[k]==v for k,v in route.items()) and r['top']==c['top'],'routing drift')
            if p:
                b=r['build']
                check(b['ir']==sha(p.module(False).encode()) and
                      b['qualification']['split']['ir']==sha(p.module(True).encode()),'codegen drift')
                ptx=(regions/local/'device.ptx').read_bytes()
                check(sha(ptx)==b['ptx'],'ptx drift')
                data[name+'/split.ptx']=ptx
            selected[name]=r
    data['regions.json']=json.dumps(selected,sort_keys=True,indent=2).encode()
    data['device7.py']=(HERE/'device7.py').read_bytes()
    marker=b'sha256sum --quiet -c inputs.sha256\ncd "$dst"'
    check(data['job.sh'].count(marker)==1,'P4 job changed')
    data['job.sh']=data['job.sh'].replace(marker,EXTRA+marker)
    data['inputs.sha256']=''.join(f'{sha(data[k])}  {k}\n' for k in sorted(data) if k!='inputs.sha256').encode()
    return data

def package(out,stage,pairs):
    data=bundle(stage,pairs)
    with tarfile.open(out,'x:gz',format=tarfile.GNU_FORMAT) as t:
        for k,v in sorted(data.items()):
            m=tarfile.TarInfo(k)
            m.size=len(v)
            m.mode=0o755 if k=='job.sh' else 0o644
            t.addfile(m,io.BytesIO(v))
    print('P7_BUNDLE',sha(out.read_bytes()))
if __name__=='__main__':
    if not __debug__:raise RuntimeError('assertions required')
    out,stage,*paths=map(Path,sys.argv[1:])
    package(out,stage,list(zip(paths[::2],paths[1::2],strict=True)))
