"""Dual-phase replay of exactly one selected backend per input, under Slurm."""
import sys,json
from pathlib import Path
from device7 import Regional,load,sha
from replay_gpu import checked,pack_frames,unpack_output,write_wave

def run(d,route,gpu,repeats):
    c=load(d/'case.json')
    rt=load(d/'runtime.json')
    assert c['reset_warmup']==1 and repeats>0
    frames=c['frames']
    data=pack_frames([frames[0]]+frames,rt['inputs'])
    count=len(frames)+1
    size=2*count*sum(p['bytes'] for p in rt['outputs'])
    expected=dict(before=c['expected_pre'],after=c['expected'])
    device=Regional(d/'device.cubin')
    samples=[]
    try:
        assert device.uuid==gpu
        if route['route']=='candidate':
            device.blocks=route['groups']
            assert device.blocks>1
            ref=route['build']['qualification']['tests']['original_trace']
            assert (ref['input'],ref['count'])==(sha(data),count)
        else:assert route['route']=='original'
        import time
        for i in range(repeats):
            start=time.perf_counter_ns()
            raw,s=device.replay(data,size,count,1,True)
            s.update(wall_ns=time.perf_counter_ns()-start,physical=sha(raw))
            if device.blocks:assert s['physical']==ref['outputs']
            tr,=unpack_output(raw,rt['outputs'],1,count,1,True)
            checked(tr,expected,c['output_layouts'])
            samples.append(s)
        write_wave(d/'trace.vcd',c,tr)
        (d/'output.raw').write_bytes(raw)
        (d/'result.json').write_text(json.dumps(dict(uuid=gpu,blocks=device.blocks or 1,
            frames=count,input=sha(data),samples=samples),indent=2))
    finally:device.close()

if __name__=='__main__':
    if not __debug__:raise RuntimeError('assertions required')
    dst,gpu=sys.argv[1:]
    meta=load(Path('build.json'))['compiler']
    for n in Path('loads.txt').read_text().splitlines():
        route=meta['routes'][n]
        run(Path(dst)/n,route,gpu,meta['repeats'])
        print('P8_PASS',n,route['route'])
