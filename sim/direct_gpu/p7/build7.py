"""CPU qualification adapted from frozen P6 qualify.py. No GPU or driver calls."""
import ctypes as C, subprocess, time, sys, random, platform, json
from pathlib import Path
from plan7 import D,plan,key as sha
from qualify import tools,helpers
from audit6 import check,fail_test
sys.path.insert(0,str(D/'p4'))
from verify4 import cases,load
from replay_gpu import pack_frames

def qualify(p,root):
    compiler=tools()
    meta=dict(inputs=p.ni,outputs=p.no,state_bytes=p.ns,groups=p.groups,
              ll=sha(p.ll.encode()),compiler=compiler['tools'],python=platform.python_version(),
              gcc=subprocess.check_output(['gcc','-dumpfullversion'],text=True).strip())
    def compile_cpu(name,s):
        start=time.perf_counter_ns()
        (root/(name+'.ll')).write_text(s)
        subprocess.run([compiler['llc'][0],'-O2','-filetype=obj','-relocation-model=pic',name+'.ll','-o',name+'.o'],cwd=root,check=True,timeout=180)
        subprocess.run(['gcc','-shared','-o',name+'.so',name+'.o'],cwd=root,check=True)
        meta[name]=dict(ir=sha(s.encode()),elapsed_ns=time.perf_counter_ns()-start)
        print('COMPILED',name,flush=True)
        return C.CDLL(str(root/(name+'.so')))
    original=compile_cpu('original',p.ll+'\n'+helpers(p))
    split=compile_cpu('split',p.module(True))
    compare_modules(p, original, split, meta)
    (root/'cpu.json').write_text(json.dumps(meta,indent=2)+'\n')
    return compiler,meta

def compare_modules(p, original, split, meta):
    step=getattr(original,'vsim_ciface_'+p.case['top'])
    evaluate=getattr(original,'vsim_ciface_'+p.case['top']+'_vsim_eval')
    for f in (step,evaluate,original.restore,original.snapshot,split.run):f.restype=None
    def snapshot():
        state=C.create_string_buffer(p.ns)
        original.snapshot(state)
        return state.raw
    zero=bytes(p.ns)
    check(snapshot()==zero,'initial state')
    rng=random.Random(628)
    seed=b''.join(rng.getrandbits(w).to_bytes((w+7)//8,'little') for w in p.types)
    frames=[p.case['frames'][0]]+p.case['frames']
    tests=[('original_trace',zero,frames),('off_contract_nonzero',seed,[
        {i['name']:(int(t in (3,7)) if i['name']=='reset' else rng.getrandbits(i['width'])) for i in p.rt['inputs']} for t in range(10)])]
    meta['tests']={}
    for name,initial,rows in tests:
        count=len(rows)
        packed=pack_frames(rows,p.rt['inputs'])
        src=C.create_string_buffer(packed)
        start=C.create_string_buffer(initial)
        original.restore(start)
        check(snapshot()==initial,'seed')
        logs=[];expected=[]
        for t in range(count):
            out=C.create_string_buffer(b'\xa5'*(2*p.no),2*p.no)
            args=[C.byref(src,t*p.ni+i) for i in p.io]
            step(*args,*(C.byref(out,i) for i in p.oo))
            old=snapshot()
            evaluate(*args,*(C.byref(out,p.no+i) for i in p.oo))
            check(snapshot()==old,'eval side effect')
            logs.append(old);expected.append(out.raw)
        check(src.raw[:-1]==packed,'input drift')
        if name=='original_trace':
            source=b''.join(pack_frames(pair,p.rt['outputs']) for pair in zip(p.case['expected_pre'],p.case['expected'],strict=True))
            check(source==b''.join(expected[1:]),'original vs source')
        dst=C.create_string_buffer(b'\x5a'*(count*2*p.no),count*2*p.no)
        history=C.create_string_buffer(b'\x5a'*(count*p.ns),count*p.ns)
        split.run(src,dst,start,history,count)
        check(src.raw[:-1]==packed and start.raw[:-1]==initial,'split input drift')
        def compare(actual,ref):
            check(len(actual)==len(ref),'size')
            if actual!=ref:raise ValueError(f'{name}: first byte mismatch {next(i for i,(x,y) in enumerate(zip(actual,ref)) if x!=y)}')
        for raw,ref in [(dst.raw,b''.join(expected)),(history.raw,b''.join(logs))]:
            compare(raw,ref)
            if raw[1:]+raw[:1]!=raw:fail_test(compare,raw[1:]+raw[:1],ref)
            fail_test(compare,raw[:-1]+bytes([raw[-1]^1]),ref)
        meta['tests'][name]=dict(count=count,outputs=sha(dst.raw),state=sha(history.raw),input=sha(packed),seed=sha(initial))
        print('CPU_STATE_OUTPUT_MATCH',name,count,len(p.types),flush=True)

def build(root,p):
    compiler,meta=qualify(p,root)
    start=time.perf_counter_ns()
    s=p.module(False)
    (root/'device.ll').write_text(s)
    opt=[compiler['opt'][0],'-passes=default<O2>','-S','device.ll','-o','optimized.ll']
    llc=[*compiler['llc'][:-3],'optimized.ll','-o','device.ptx']
    for command in (opt,llc):
        subprocess.run(command,cwd=root,timeout=300,check=True)
    ptx=(root/'device.ptx').read_bytes()
    check(ptx.count(b'.entry vsim_replay(')==1 and b'.target sm_90' in ptx,'wrong kernel')
    return dict(ir=sha(s.encode()),opt=opt,llc=llc,ptx=sha(ptx),size=len(ptx),
                elapsed_ns=time.perf_counter_ns()-start,qualification=meta)

def prepare(out,roots):
    identity,entries=cases(roots)
    out.mkdir()
    reports={}
    for k,(root,case) in entries.items():
        cpu=root/'cpu'
        begin=time.perf_counter_ns()
        p,r=plan((cpu/'design.ll').read_text(),load(cpu/'runtime.json'),case,offline=True)
        r.update(top=case['top'],plan_ns=time.perf_counter_ns()-begin)
        print(k,r['top'],r['route'],r.get('reason',r.get('groups')),flush=True)
        if p:
            work=out/k
            work.mkdir()
            r['build']=build(work,p)
        reports[k]=r
    (out/'regions.json').write_text(json.dumps(dict(identity=identity,reports=reports),indent=2)+'\n')
    print('P7_BUILD_OK',len(reports))

if __name__=='__main__':
    if not __debug__:raise RuntimeError('assertions required')
    prepare(Path(sys.argv[1]).resolve(),[Path(i).resolve() for i in sys.argv[2:]])
