"""Linux or Windows/WSL P8. Prepare validated RTL, then use Slurm only for explicit new runs."""
import argparse,re,sys,time,json
from pathlib import Path
from stage8 import HERE,D,h,load,package,bundle,archive
from verify8 import review
from flow import linux,windows,write,command,client,destination
from verify4 import T,S,G

def sources():
    deps=[D/'compiler.json',*HERE.glob('*.py'),*(D/'p7').glob('*.py'),*(D/'p4').glob('*.py'),
          *(D/'p2').glob('*.py'),D/'p3/entry.patch',D/'p3/domain.py',
          D/'prepare_rtl.py',D/'replay_gpu.py',D/'build.py',D/'lower_device.cpp',
          G/'nexus-runtime.json',G/'runner/observable_bits.py',G/'benchmarks/capture.py',
          S/'verify.py',S/'submit.ps1',S/'collect.ps1',T/'job.sh',T/'h100.ps1',T/'run.py']
    for name in ('ownership','regions','qualify','audit6','device','source_reference'):
        deps.append(Path(sys.modules[name].__file__).resolve())
    for directory in (D/'support', G/'runner', G/'experiments/current-nexus', G/'runtime-variants'):
        deps.extend(f for f in directory.rglob('*') if f.is_file() and
                    (f.suffix in ('.py','.ps1','.sh','.json') or f.name=='SHA256SUMS'))
    variant=load(G/'runtime-variants/d7d225c-minfix-scc2.json')
    deps.extend([G/variant['patch_path'],G/variant['build_receipt_path']])
    return {f.relative_to(G).as_posix():h(f) for f in sorted(set(deps))}

def main():
    if not __debug__:raise RuntimeError('assertions required')
    arg=argparse.ArgumentParser(description=__doc__)
    arg.add_argument('--work',required=True)
    act=arg.add_mutually_exclusive_group(required=True)
    act.add_argument('--stimulus',nargs='+')
    act.add_argument('--prepared',nargs='+')
    for k in ('send','resume','verify'):act.add_argument('--'+k,action='store_true')
    arg.add_argument('--backend',choices=['original','auto'])
    arg.add_argument('--repeats',type=int)
    arg.add_argument('--run')
    a=arg.parse_args()
    if a.run and (not re.fullmatch(r'nexus-p[23]-[a-z0-9-]{1,52}',a.run) or a.resume or a.verify):
        arg.error('only new submissions take --run')
    if a.send and not a.run:arg.error('--send requires --run')
    if not (a.prepared or a.stimulus) and (a.backend or a.repeats is not None):
        arg.error('parameters already frozen')
    if a.repeats is not None and not 1<=a.repeats<=1000:arg.error('invalid repeats')
    base=linux(a.work)
    root=windows(base)
    stage=root/'stage'
    if a.stimulus or a.prepared:
        root.mkdir(exist_ok=False)
        identity=sources()
        py=[sys.executable,'-B'] if sys.platform=='linux' else ['wsl.exe','-d','Ubuntu','-e','python3','-B']
        if a.stimulus:
            paths=[base+'/cpu']
            command(py+[linux(str(D/'p4/prepare.py')),'--out',paths[0],'--stimulus',*map(linux,a.stimulus)])
        else:paths=list(map(linux,a.prepared))
        command(py+[linux(str(HERE/'stage8.py')),base+'/stage',a.backend or 'original',str(a.repeats or 1),*paths])
        assert identity==sources()
        write(root/'ready.json',dict(roots=paths,lowering=h(stage/'lowering.json'),sources=identity))
        print('P8_READY',root,flush=True)
        if not a.run:return
    state=load(root/'ready.json')
    assert state['sources']==sources() and h(stage/'lowering.json')==state['lowering']
    roots=list(map(windows,state['roots']))
    ready=h(root/'ready.json')
    if a.run:
        package_path=root/'inputs.tar.gz'
        package(package_path,bundle(roots,stage,a.run.startswith('nexus-p2-')))
        write(root/'intent.json',dict(run=a.run,host=destination(a.run),bundle=h(package_path),ready=ready))
        cp=client('submit',a.run,package_path)
        if cp.returncode:raise SystemExit('submission unknown, inspect the same run')
        match=re.search(r'(?m)^(?:P2_SUBMITTED )?(\d+)\s*$',cp.stdout)
        if not match:raise SystemExit('missing job receipt, inspect the same run')
        write(root/'job.json',dict(job=match[1]))
    intent=load(root/'intent.json')
    if not a.verify and intent['host']!=destination(intent['run']):raise ValueError('SSH alias changed')
    assert ready==intent['ready'] and intent['bundle']==h(root/'inputs.tar.gz')
    if not a.verify:
        for _ in range(60):
            cp=client('collect',intent['run'],root)
            if not cp.returncode:break
            if not re.search(r'PARENT \d+\|(?:RUNNING|PENDING|COMPLETING|CONFIGURING)\|',cp.stdout):
                raise SystemExit('receipt unconfirmed, retain this work directory')
            time.sleep(12)
        else:raise SystemExit('pending, use --resume')
    receipt,=root.glob('receipt-*.tgz')
    if (root/'job.json').is_file():assert receipt.name=='receipt-'+load(root/'job.json')['job']+'.tgz'
    results=review(roots,stage,receipt,intent)
    for n,r in results.items():
        path=root/(n+'.vcd')
        if not path.exists():
            with path.open('xb') as f:f.write(r['wave'])
        assert path.read_bytes()==r['wave']
        print(n,r['top'],r['route'],r['bits'],path)
    print('P8_VERIFIED',receipt)
if __name__=='__main__':main()
