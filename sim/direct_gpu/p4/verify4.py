"""Check independent source capture, typed traces and H100 receipts. Python 3.12+, no -O."""
from pathlib import Path
import io,json,sys,tarfile
HERE=Path(__file__).resolve().parent
G=HERE.parents[1]
R=G/'direct_gpu/support'
S=R/'vsim-p2-server'
T=R/'vsim-p3'
sys.path[:0] = [str(G/'direct_gpu'), str(G/'runner'), str(G/'direct_gpu/support/vsim-p2-entry')]
sys.path.insert(0,str(S))
from verify import phases,vcd,manifest,archive,sha
from source_reference import verify_captured_reference

def load(p):return json.loads(p.read_bytes())
def h(p):return sha(p.read_bytes())

def check_cpu(root):
    ref=root/'reference'
    cpu=root/'cpu'
    meta=load(root/'binding.json')
    identity=meta['identity']
    assert identity['policy']==h(root/'identity/nexus-runtime.json')=='478299a43d66d060b19d217a11b0067e94788d79f0b47bf75e6732e3f826321c'
    assert identity['vsim']=='fe0a422b6d44bcf5d8253b8566849748338924181665bdc2f046a05d4b94a444'
    assert identity['bridge']=='b14500fd5c854bebebc7684f840e94b001df8bfa64710017c85f0982c4d2940c'
    lock=load(G/'nexus-runtime.json')
    assert (identity['head'],identity['image'])==(lock['source_head'],lock['wsl_image'])
    assert b'CURRENT-NEXUS-VERIFIED' in (root/'identity.log').read_bytes()
    assert meta['inputs']=={f.relative_to(root/'user').as_posix():h(f) for f in (root/'user').rglob('*') if f.is_file()}
    for k,digest in identity['overlay'].items():
        assert h(root/'p2'/k)==digest
    assert sha(json.dumps(identity['overlay'],sort_keys=True,indent=2).encode())=='a707ea4739941771f573d2cc9088fa6cfc6206b6f55df8cb375b7bc0c4f3d41a'
    report=load(root/'result.json')
    if report['status']!='CPU_MATCH':
        raise ValueError('rejected source '+str(report.get('error')))
    for k,digest in report['cpu'].items():
        assert h(cpu/k)==digest
    case=load(ref/'case.json')
    assert load(cpu/'case.json')==case and case['top']==report['top']
    verify_captured_reference(ref,case)
    assert h(ref/'case.json')==report['case'] and h(ref/'source-reference.json')==report['reference']
    entry=load(cpu/'entry.json')
    assert entry==report['entry'] and entry['source']==h(ref/'source.circt')
    assert entry['staged']==h(cpu/'source.circt')
    assert case['reset_warmup']==1 and case['pre_sample_phase']==12 and case['gpu_sample_phase']==17
    counts=phases(case,load(cpu/'cpu-trace.json'))
    assert counts==[entry['bits'][k] for k in ('expected_pre','expected')]
    return identity,case

def cases(roots):
    entries={}
    ids=[]
    for base in roots:
        requests=load(base/'requests.json')
        assert list(sorted(requests))==[f'c{i:03d}' for i in range(len(requests))]
        for k in sorted(requests):
            root=base/k
            ident,case=check_cpu(root)
            ids.append(ident)
            entries[f'c{len(entries):03d}']=(root,case)
    assert ids and all(i==ids[0] for i in ids)
    return ids[0],entries

H100='daba837a68265cae38c832d13399b61dab811891de9b8914defddef143b849f2'
CAMPUS='6f6a701573ac9f5c2409708b3b700cb9b2a0f11b13c20468153c13b597b2d6d3'
import os, re
PY_CAMPUS=os.environ.get('NEXUS_CAMPUS_PYTHON', '/opt/edatools-eda/bin/python3')
if not re.fullmatch(r'/[a-zA-Z0-9_./-]+',PY_CAMPUS):
    raise ValueError('NEXUS_CAMPUS_PYTHON must be an absolute server path')
def campus_job(raw):
    text=raw.decode()
    for k,v in [('/usr/bin/python3',PY_CAMPUS),('cuda-13.0','cuda-13.4'),(H100,CAMPUS),('== 90','== 120'),('sm_90','sm_120')]:
        assert k in text
        text=text.replace(k,v)
    return text.encode()

def payload(roots,stage,campus=False):
    ident,entries=cases(roots)
    data={p.name:p.read_bytes() for p in (T/'job.sh',G/'direct_gpu/replay_gpu.py',G/'runner/observable_bits.py')}
    if campus:data['job.sh']=campus_job(data['job.sh'])
    meta={'identity':ident,'cases':{},'compiler':load(stage/'lowering.json')}
    assert set(meta['compiler']['mapping'])==set(entries)
    for n,(root,c) in entries.items():
        d=root/'cpu'
        key=h(d/'design.ll')+'-'+h(d/'runtime.json')
        rec=meta['compiler']['mapping'][n]
        assert key==rec['key']
        ptx=(stage/n/'device.ptx').read_bytes()
        assert b'.entry vsim_replay' in ptx and sha(ptx)==rec['digest']
        data[n+'/device.ptx']=ptx
        meta['cases'][n]=dict(top=c['top'],binding=h(root/'binding.json'),result=h(root/'result.json'))
        for k in ('case.json','runtime.json','cpu-replay.json'):
            data[n+'/'+k]=(d/k).read_bytes()
    data['loads.txt']=('\n'.join(sorted(entries))+'\n').encode()
    data['build.json']=json.dumps(meta,sort_keys=True,indent=2).encode()
    data['inputs.sha256']=''.join(f'{sha(data[k])}  {k}\n' for k in sorted(data)).encode()
    return data

def review(roots,stage,receipt):
    with receipt.open('rb') as f:r=archive(f)
    j=r['submitted.job'].decode().strip()
    assert j.isdigit() and receipt.name=='receipt-'+j+'.tgz'
    base='result-'+j+'/'
    parent=r['parent-'+j+'.psv'].decode().strip().split('|')
    assert parent[:3]==[j,'COMPLETED','0:0'] and int(parent[3])>0 and 'gres/gpu=1' in parent[4]
    alloc=r[base+'allocation.log'].decode()
    assert all(k in alloc for k in ('JobId='+j+' ','JobState=RUNNING','NodeList='+parent[5]+' '))
    gpu,uuid,driver,cc=r[base+'gpu.txt'].decode().strip().split(', ')
    campus=cc=='12.0' and 'RTX PRO 6000' in gpu
    assert (campus or ('H100' in gpu and cc=='9.0')) and uuid.startswith('GPU-')
    assert r[base+'tools.sha256'].decode().splitlines()==([
        '92fdb4fc8152c0c930bc1581cad72a4a99f29caa4c2511e4ffb659b6f1d84a5f  '+PY_CAMPUS,
        CAMPUS+'  /usr/local/cuda-13.4/bin/ptxas'] if campus else [
        'e50d468e8b0adfb05733f5b87b3cff34829c4a8c1aea50c865aa8bdfe4bb150f  /usr/bin/python3',
        H100+'  /usr/local/cuda-13.0/bin/ptxas'])
    sent=archive(io.BytesIO(r['inputs.tar.gz']))
    assert sent==payload(roots,stage,campus)
    assert manifest(sent,sent['inputs.sha256'])==set(sent)-{'inputs.sha256'}
    assert manifest(r,r[base+'SHA256SUMS'],base)=={k[len(base):] for k in r if k.startswith(base)}-{'console.log','SHA256SUMS'}
    for k in ('build.json','loads.txt','inputs.sha256'):
        assert r[base+k]==sent[k]
    log=r['slurm-'+j+'.log'].decode()
    names=sent['loads.txt'].decode().splitlines()
    assert 'P3_REPLAY_DONE' in log and 'FAIL ' not in log
    assert [l[5:] for l in log.splitlines() if l.startswith('PASS ')]==names
    results={}
    for n in names:
        d=base+n+'/'
        for k in ('case.json','runtime.json'):
            assert r[d+k]==sent[n+'/'+k]
        arch='sm_120' if campus else 'sm_90'
        assert f"'vsim_replay' for '{arch}'".encode() in r[d+'ptxas.log'] and r[d+'device.cubin'].startswith(b'\x7fELF')
        c=json.loads(r[d+'case.json'])
        rec=json.loads(r[d+'verified/result.json'])
        tr,=json.loads(r[d+'verified/traces.json'])
        assert rec['replica_pattern']=='SINGLE' and rec['gpu_uuid']==uuid and rec['compared_instances']==1
        count=len(c['frames'])
        assert rec['input_samples']==count and rec['reset_warmup']==1
        assert [s['record_both'] for s in rec['samples']]==[False,True]
        assert all(s['instances']==1 and s['physical_frames']==count+1 for s in rec['samples'])
        bits=phases(c,tr)
        wave=r[d+'verified/trace.vcd']
        vcd(wave,c,tr)
        results[n]=(c,tr,bits,wave)
    print('P4_GPU_OK',j,gpu,uuid,'waves',len(names),'cycles',sum(len(c['frames']) for c,_,_,_ in results.values()))
    return results

if __name__=='__main__':
    if not __debug__:raise RuntimeError('assertions required')
    stage,receipt,*roots=map(Path,sys.argv[1:])
    review(roots,stage,receipt)
