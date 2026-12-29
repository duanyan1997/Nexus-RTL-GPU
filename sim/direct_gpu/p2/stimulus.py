"""Trusted project stimulus -> original locked Nexus, raw SV and isolated P2 CPU differential check."""
import argparse,json,os,sys,subprocess,shutil
from pathlib import Path
G=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(G/k) for k in ('direct_gpu','runner','experiments/current-nexus','benchmarks')]
from reference_tool import sha,verify_package
from case_contract import load_stimulus
from command_process import run_checked,atomic

def inside():
    import nexus
    import capture
    from design_files import load_design
    from p2.entry import qualify,execute
    from source_reference import verify_captured_reference
    root=Path('/out')
    user=root/'user'
    phase='load'
    try:
        request,files=load_stimulus(user/'stimulus.json')
        before={path:sha(f) for f,path in files}
        os.chdir(user)
        top=getattr(load_design(user,request['source']),request['entry'])
        drive=getattr(load_design(user,request['stimulus_source']),request['stimulus_entry'])
        phase='compile'
        design=nexus.build(top)
        folder=root/'reference'
        folder.mkdir()
        phase='source_reference'
        case=capture.source(folder,top,design,list(drive()),request=request)
        if (folder/'stock').exists():
            raise ValueError('raw SV failed; alternative named-wire reference not admitted by P2')
        if before!={path:sha(f) for f,path in files}:
            raise ValueError('source or stimulus changed during capture')
        verify_captured_reference(folder,case)
        atomic(folder/'case.json',case)
        phase='admission'
        src=(folder/'source.circt').read_bytes()
        if str(design.circt).encode()!=src:
            raise ValueError('raw IR drift')
        images=json.loads((folder/'memory-images.json').read_bytes())
        resources={x['path']:(folder/x['path']).read_bytes() for x in images}
        text,record=qualify(src,case,images,resources)
        phase='cpu'
        execute(root/'cpu',text,case,images,resources,record)
        atomic(root/'result.json',dict(status='CPU_MATCH',source_files=before,top=case['top'],
             reference=sha(folder/'source-reference.json'),case=sha(folder/'case.json'),entry=record,
             cpu={p.name:sha(p) for p in (root/'cpu').iterdir() if p.is_file() and p.suffix!='.so'}))
        print('STIMULUS_CPU_MATCH',case['top'],record['cycles'],record['bits'])
    except Exception as exc:
        atomic(root/'result.json',dict(status='STOP',phase=phase,error=repr(exc)))
        raise

def host(stimulus,work):
    import build as b
    request,files=load_stimulus(stimulus)
    pin=json.loads((G/'runner/iverilog-tool.json').read_bytes())
    tools=verify_package(Path('/root/gpu-sim-tools/iverilog-v13-wide-div/deployment-package'),pin)
    if b.digest(b.BIN/'vsim-tool')!='fe0a422b6d44bcf5d8253b8566849748338924181665bdc2f046a05d4b94a444':
        raise RuntimeError('candidate drift')
    if b.digest(b.BIN/'bridge_nexus_seq.py')!='b14500fd5c854bebebc7684f840e94b001df8bfa64710017c85f0982c4d2940c':
        raise RuntimeError('bridge drift')
    work.mkdir(parents=True,exist_ok=False)
    user=work/'user'
    user.mkdir()
    shutil.copyfile(stimulus,user/'stimulus.json')
    for f,path in files:
        dst=user/path
        dst.parent.mkdir(parents=True,exist_ok=True)
        with dst.open('xb') as stream:
            stream.write(f.read_bytes())
    roots=[(G,'/study'),(Path(b.LOCK['wsl_root']),'/workspace'),(tools,pin['container_prefix']),
           (b.PIN,'/pin'),(b.BIN,'/vsim')]
    args=['docker','run','--rm','--network=none','--user','0','--ulimit','core=0']
    for path,mount in roots:
        args.extend(['-v',f'{path}:{mount}:ro'])
    args+=['-v',f'{work}:/out','-w','/out','-e','PYTHONDONTWRITEBYTECODE=1',
           '-e','PYTHONPATH=/workspace:/workspace/mlir/build/tools:/study/runner:/study/experiments/current-nexus',
           '-e','LD_LIBRARY_PATH=/workspace/mlir/build/lib:/workspace/mlir/build/tools/nexus/_mlir/_mlir_libs:/opt/nexus-toolchain/lib',
           b.LOCK['wsl_image'],'bash','-euc','''
           export PATH=/workspace/.venv-new/bin:$PATH
           python /study/experiments/current-nexus/verify_runtime.py > identity.log
           python -B /study/direct_gpu/p2/stimulus.py --inside
           ''']
    inputs={f.relative_to(user).as_posix():sha(f) for f in user.rglob('*') if f.is_file()}
    sources=[*Path(__file__).parent.glob('*.py'),G/'direct_gpu/prepare_rtl.py',G/'benchmarks/capture.py',
             G/'runner/observable_bits.py',G/'runner/iverilog-tool.json',G/'runner/source_reference.py']
    atomic(work/'tools.json',dict(head=b.LOCK['source_head'],image=b.LOCK['wsl_image'],inputs=inputs,
        scripts={f.relative_to(G).as_posix():sha(f) for f in sources},vsim=sha(b.BIN/'vsim-tool'),bridge=sha(b.BIN/'bridge_nexus_seq.py')))
    with (work/'execution.log').open('xb') as log:
        cp=run_checked(args,work=work,receipt_name='capture',timeout=3600,stdout=log,stderr=subprocess.STDOUT)
    if inputs!={f.relative_to(user).as_posix():sha(f) for f in user.rglob('*') if f.is_file()}:
        raise RuntimeError('stimulus changed')
    result=json.loads((work/'result.json').read_bytes()) if (work/'result.json').exists() else {}
    if cp.returncode or result.get('status')!='CPU_MATCH':
        print('P2_STOP',result.get('phase'),str(result.get('error'))[:256],work/'execution.log',file=sys.stderr)
        return 2
    print('P2_STIMULUS_CPU_MATCH',result['top'],result['entry']['cycles'],result['entry']['bits'])
    return 0

if __name__=='__main__':
    if not __debug__:
        raise RuntimeError('assertions required')
    if sys.argv[1:]==['--inside']:
        inside()
    else:
        parser=argparse.ArgumentParser()
        parser.add_argument('--stimulus',type=Path,required=True)
        parser.add_argument('--out',type=Path,required=True)
        a=parser.parse_args()
        sys.exit(host(a.stimulus.resolve(),a.out.resolve()))
