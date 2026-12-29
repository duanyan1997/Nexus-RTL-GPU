"""Verify the parent job, selected payload, physical outputs and waveform."""
import io,json,math
from stage8 import bundle,archive,sha
from verify4 import manifest,phases,vcd,PY_CAMPUS,CAMPUS,H100
from replay_gpu import pack_frames,unpack_output

def review(roots,stage,receipt,intent):
    if not __debug__:raise RuntimeError('assertions required')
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
    assert sha(r['inputs.tar.gz'])==intent['bundle']
    assert campus==intent['run'].startswith('nexus-p2-')
    sent=archive(io.BytesIO(r['inputs.tar.gz']))
    assert sent==bundle(roots,stage,campus)
    assert manifest(sent,sent['inputs.sha256'])==set(sent)-{'inputs.sha256'}
    assert manifest(r,r[base+'SHA256SUMS'],base)=={k[len(base):] for k in r if k.startswith(base)}-{'console.log','SHA256SUMS'}
    for k in ('build.json','loads.txt','inputs.sha256'):
        assert r[base+k]==sent[k]
    log=r['slurm-'+j+'.log'].decode().splitlines()
    names=sent['loads.txt'].decode().splitlines()
    meta=json.loads(sent['build.json'])['compiler']
    routes=meta['routes']
    assert log[-1]=='P8_REPLAY_DONE' and names==list(routes)
    assert [l for l in log if l.startswith('P8_PASS ')]==['P8_PASS '+n+' '+routes[n]['route'] for n in names]
    results={}
    for n in names:
        d=base+n+'/'
        for k in ('case.json','runtime.json'):assert r[d+k]==sent[n+'/'+k]
        arch='sm_120' if campus else 'sm_90'
        assert f"'vsim_replay' for '{arch}'".encode() in r[d+'ptxas.log'] and r[d+'device.cubin'].startswith(b'\x7fELF')
        c=json.loads(r[d+'case.json'])
        rt=json.loads(r[d+'runtime.json'])
        report=json.loads(r[d+'result.json'])
        route=routes[n]
        frames=c['frames']
        count=len(frames)+1
        assert report['uuid']==uuid and report['frames']==count and report['blocks']==route.get('groups',1)
        assert report['input']==sha(pack_frames([frames[0]]+frames,rt['inputs']))
        raw=r[d+'output.raw']
        assert len(report['samples'])==meta['repeats']
        for s in report['samples']:
            assert all(math.isfinite(s[k]) and s[k]>0 for k in ('wall_ns','kernel_ms'))
            if route['route']=='candidate':
                ref=route['build']['qualification']['tests']['original_trace']
                assert ref['input']==report['input'] and s['physical']==ref['outputs']
        assert report['samples'][-1]['physical']==sha(raw)
        tr,=unpack_output(raw,rt['outputs'],1,count,1,True)
        bits=phases(c,tr)
        assert min(bits)>0
        wave=r[d+'trace.vcd']
        vcd(wave,c,tr)
        results[n]=dict(top=c['top'],bits=bits,wave=wave,route=route['route'])
    print('P8_GPU_OK',j,gpu,uuid,len(names))
    return results
