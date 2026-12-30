"""Windows front door. WSL stages CPU inputs, H100 Slurm alone executes device code."""
import argparse,json,re,subprocess,sys,time,tarfile,os
from pathlib import Path,PurePosixPath
from verify4 import HERE,G,T,load,h,payload,review,archive

def linux(s):
    if sys.platform=='linux':return str(Path(s).resolve())
    if s.startswith('/'):
        return str(PurePosixPath(s))
    p=Path(s).resolve()
    if p.drive.lower().startswith('\\\\wsl.localhost\\ubuntu'):
        return '/'+PurePosixPath(*p.parts[1:]).as_posix()
    if len(p.drive)!=2:raise ValueError('expected a Windows drive or Ubuntu path')
    return '/mnt/'+p.drive[0].lower()+'/'+PurePosixPath(*p.parts[1:]).as_posix()

def windows(s):
    p=PurePosixPath(s)
    if not p.is_absolute() or '..' in p.parts:raise ValueError('expected absolute Linux path')
    if sys.platform=='linux':return Path(s)
    if len(p.parts)>2 and p.parts[1]=='mnt' and len(p.parts[2])==1:
        return Path(p.parts[2]+':/',*p.parts[3:])
    return Path(r'\\wsl.localhost\Ubuntu',*p.parts[1:])

def write(path,data):
    with path.open('x',encoding='utf8') as f:json.dump(data,f,indent=2)

def command(args):
    print('EXEC',subprocess.list2cmdline(list(map(str,args))),flush=True)
    cp=subprocess.run(args)
    if cp.returncode:raise SystemExit(cp.returncode)

def destination(run):
    host=(os.environ.get('NEXUS_CAMPUS_HOST','nexus-campus') if run.startswith('nexus-p2-')
          else os.environ.get('NEXUS_H100_HOST','h100'))
    if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]*',host):
        raise ValueError('expected SSH config alias')
    return host

def client(action,run,path):
    cmd=[T/'h100.ps1',action,run,path,destination(run)]
    cp=subprocess.run(['pwsh','-NoProfile','-File',*cmd],
        stdout=subprocess.PIPE,stderr=subprocess.STDOUT,encoding='utf8',errors='replace')
    print(cp.stdout.strip(),flush=True)
    return cp

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--work',required=True)
    action=p.add_mutually_exclusive_group(required=True)
    action.add_argument('--stimulus',nargs='+')
    action.add_argument('--prepared',nargs='+')
    for x in ('send','resume','verify'):action.add_argument('--'+x,action='store_true')
    p.add_argument('--run',help='New H100 Slurm run ID, omitted for CPU-only preparation')
    a=p.parse_args()
    if a.run and (not re.fullmatch(r'nexus-p[23]-[a-z0-9-]{1,52}',a.run) or a.resume or a.verify):
        p.error('only an explicit new run may submit')
    if a.send and not a.run:p.error('send needs --run')
    base=linux(a.work)
    root=windows(base)
    stage=root/'stage'
    if a.stimulus or a.prepared:
        root.mkdir(exist_ok=False)
        py=[sys.executable,'-B'] if sys.platform=='linux' else ['wsl.exe','-d','Ubuntu','-e','python3','-B']
        app=linux(str(HERE))
        if a.stimulus:
            paths=[base+'/cpu']
            command(py+[app+'/prepare.py','--out',paths[0],'--stimulus',*map(linux,a.stimulus)])
        else:
            paths=list(map(linux,a.prepared))
        command(py+[app+'/stage4.py',base+'/stage',*paths])
        write(root/'ready.json',dict(roots=paths,bundle=h(stage/'inputs.tar.gz')))
        if not a.run:return
    state=load(root/'ready.json')
    roots=[windows(s) for s in state['roots']]
    bundle=stage/'inputs.tar.gz'
    if a.run:
        if state['bundle']!=h(bundle):raise ValueError('changed submission')
        with bundle.open('rb') as f:
            if archive(f)!=payload(roots,stage):raise ValueError('invalid input binding')
        if a.run.startswith('nexus-p2-'):
            import io
            alternate=root/'campus.tar.gz'
            data=payload(roots,stage,True)
            with tarfile.open(alternate,'x:gz',format=tarfile.GNU_FORMAT) as t:
                for k,v in sorted(data.items()):
                    m=tarfile.TarInfo(k)
                    m.size=len(v)
                    m.mode=0o755 if k=='job.sh' else 0o644
                    t.addfile(m,io.BytesIO(v))
            with bundle.open('rb') as f:original=archive(f)
            assert original.keys()==data.keys() and {k for k in data if data[k]!=original[k]}=={'inputs.sha256','job.sh'}
            bundle=alternate
        # Only the original invocation can create the intent. Resume never calls sbatch.
        write(root/'intent.json',dict(run=a.run,host=destination(a.run),bundle=h(bundle),original=state['bundle']))
        cp=client('submit',a.run,bundle)
        if cp.returncode:raise SystemExit('submission state unknown, only --resume is safe')
        match=re.search(r'(?m)^(?:P2_SUBMITTED )?(\d+)\s*$',cp.stdout)
        if not match:raise SystemExit('no job number, inspect original run')
        write(root/'job.json',dict(job=match[1]))
    intent=load(root/'intent.json')
    if not a.verify and intent['host']!=destination(intent['run']):raise ValueError('SSH alias changed')
    assert intent['original']==state['bundle']
    if not a.verify:
        for i in range(60):
            cp=client('collect',intent['run'],root)
            if not cp.returncode:break
            if not re.search(r'PARENT \d+\|(?:RUNNING|PENDING|COMPLETING|CONFIGURING)\|',cp.stdout):
                raise SystemExit('receipt not confirmed, retain this work directory')
            time.sleep(12)
        else:raise SystemExit('pending, continue with --resume')
    receipt,=root.glob('receipt-*.tgz')
    if (root/'job.json').is_file():
        assert receipt.name=='receipt-'+load(root/'job.json')['job']+'.tgz'
    with tarfile.open(receipt) as t:
        import hashlib
        assert hashlib.sha256(t.extractfile('inputs.tar.gz').read()).hexdigest()==intent['bundle']
    results=review(roots,stage,receipt)
    for key,(case,tr,bits,wave) in results.items():
        f=root/(key+'.vcd')
        if not f.exists():
            with f.open('xb') as stream:stream.write(wave)
        assert f.read_bytes()==wave
        print(key,case['top'],bits,f)
    print('P4_VERIFIED',receipt)
if __name__=='__main__':
    if not __debug__:raise RuntimeError('assertions required')
    main()
