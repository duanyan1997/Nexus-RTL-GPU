"""Offline verification of a P7 Slurm receipt against its qualified sources."""
import io,sys,json,math,statistics
from pathlib import Path
from pack7 import bundle,sha
from verify4 import archive,manifest,vcd,phases,H100
from replay_gpu import unpack_output,pack_frames

def validate_samples(item,rec,uuid,frames):
    rows=item['samples']
    assert (item['gpu'],item['frames'],len(rows))==(uuid,frames,42)
    modes=['original','serial','parallel']
    for t in range(14):
        order=modes[t%3:]+modes[:t%3]
        if t%2:order.reverse()
        for mode,s in zip(order,rows[3*t:3*t+3],strict=True):
            assert (s['round'],s['mode'],s['blocks'])==(t,mode,rec['groups'] if mode=='parallel' else 1)
            assert s['physical']==rec['build']['qualification']['tests']['original_trace']['outputs']
            assert all(math.isfinite(s[x]) and s[x]>0 for x in ('wall_ns','upload_ns','download_ns','kernel_ms'))
    def series(m,k,scale):return [r[k]*scale for r in rows[6:] if r['mode']==m]
    def summary(k,scale):
        orig,serial,parallel=[series(m,k,scale) for m in modes]
        return dict(zip(modes,map(statistics.median,(orig,serial,parallel))),
                    paired=statistics.median(a/b for a,b in zip(orig,parallel,strict=True)),
                    wins=sum(a>b for a,b in zip(orig,parallel,strict=True)))
    return dict(kernel_us=summary('kernel_ms',1000),wall_us=summary('wall_ns',.001))

def review(stage,pairs,receipt):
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
    assert 'H100' in gpu and cc=='9.0' and uuid.startswith('GPU-')
    assert r[base+'tools.sha256'].decode().splitlines()==[
        'e50d468e8b0adfb05733f5b87b3cff34829c4a8c1aea50c865aa8bdfe4bb150f  /usr/bin/python3',
        H100+'  /usr/local/cuda-13.0/bin/ptxas']
    sent=archive(io.BytesIO(r['inputs.tar.gz']))
    assert sent==bundle(stage,pairs)
    assert manifest(sent,sent['inputs.sha256'])==set(sent)-{'inputs.sha256'}
    assert manifest(r,r[base+'SHA256SUMS'],base)=={k[len(base):] for k in r if k.startswith(base)}-{'console.log','SHA256SUMS'}
    for k in ('build.json','loads.txt','inputs.sha256'):assert r[base+k]==sent[k]
    log=r['slurm-'+j+'.log'].decode().splitlines()
    names=sent['loads.txt'].decode().splitlines()
    regions=json.loads(sent['regions.json'])
    assert log[-1]=='P3_REPLAY_DONE' and names==list(regions)
    assert [l[5:] for l in log if l.startswith('PASS ')]==names
    assert [l for l in log if l.startswith('REGION_PASS ')]==[
        f"REGION_PASS {n} {rec['groups']} 42" for n,rec in regions.items() if rec['route']=='candidate']
    results={}
    for n,rec in regions.items():
        d=base+n+'/'
        for k in ('case.json','runtime.json'):assert r[d+k]==sent[n+'/'+k]
        c=json.loads(r[d+'case.json'])
        rt=json.loads(r[d+'runtime.json'])
        count=len(c['frames'])
        report=json.loads(r[d+'verified/result.json'])
        assert report['replica_pattern']=='SINGLE' and report['gpu_uuid']==uuid and report['compared_instances']==1
        assert report['input_samples']==count and report['reset_warmup']==1
        assert [s['record_both'] for s in report['samples']]==[False,True]
        assert all(s['instances']==1 and s['physical_frames']==count+1 for s in report['samples'])
        tr,=json.loads(r[d+'verified/traces.json'])
        bits=phases(c,tr)
        vcd(r[d+'verified/trace.vcd'],c,tr)
        assert b"'vsim_replay' for 'sm_90'" in r[d+'ptxas.log'] and r[d+'device.cubin'].startswith(b'\x7fELF')
        metrics=dict(top=c['top'],bits=bits,groups=rec.get('groups'))
        if rec['route']=='candidate':
            assert b"'vsim_replay' for 'sm_90'" in r[d+'split.log'] and r[d+'split.cubin'].startswith(b'\x7fELF')
            raw=r[d+'split.raw']
            ref=rec['build']['qualification']['tests']['original_trace']
            assert sha(raw)==ref['outputs'] and count+1==ref['count']
            assert sha(pack_frames([c['frames'][0]]+c['frames'],rt['inputs']))==ref['input']
            assert unpack_output(raw,rt['outputs'],1,count+1,1,True)==[tr]
            vcd(r[d+'split.vcd'],c,tr)
            metrics.update(validate_samples(json.loads(r[d+'samples.json']),rec,uuid,count+1))
        else:
            assert not any(k.startswith(d+'split.') or k==d+'samples.json' for k in r)
        results[n]=metrics
        print(n,metrics['top'],metrics['groups'],*[f"{metrics[k]['paired']:.3f}x/{metrics[k]['wins']}" for k in ('kernel_us','wall_us') if k in metrics])
    print('P7_GPU_OK',j,uuid,len(results))
    return dict(job=j,uuid=uuid,gpu=gpu,driver=driver,cases=results)

if __name__=='__main__':
    stage,receipt,*paths=map(Path,sys.argv[1:])
    review(stage,list(zip(paths[::2],paths[1::2],strict=True)),receipt)
