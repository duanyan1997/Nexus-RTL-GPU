"""Run only in an allocated job after verifying the single CUDA device."""
import ctypes as c
import hashlib,json,os,sys,time
from pathlib import Path
from replay_gpu import Driver,PTR,U64,SIZE,pack_frames,unpack_output,checked,write_wave

def sha(data):return hashlib.sha256(data).hexdigest()

class Regional(Driver):
    """Reuse the exact replay ABI. Override grid size only for a qualified kernel."""
    blocks=None
    def call(self,name,types,*args):
        if name=='cuLaunchKernel' and self.blocks is not None:
            if args[1:5]!=(1,1,1,32):raise ValueError('unexpected launch')
            args=(args[0],self.blocks,*args[2:])
        return super().call(name,types,*args)

    def attach(self,path):
        self.base=self.kernel
        self.split,self.alt=PTR(),PTR()
        self.call('cuModuleLoad',[PTR,c.c_char_p],c.byref(self.split),os.fsencode(path))
        self.call('cuModuleGetFunction',[PTR,PTR,c.c_char_p],c.byref(self.alt),self.split,b'vsim_replay')

    def one(self,data,size,count,grid):
        self.blocks=grid
        self.kernel=self.alt if grid is not None else self.base
        start=time.perf_counter_ns()
        raw,stats=self.replay(data,size,count,1,True)
        stats.update(wall_ns=time.perf_counter_ns()-start,physical=sha(raw),blocks=grid or 1)
        return raw,stats

def load(path):return json.loads(path.read_bytes())

def experiment(d,meta,uuid):
    case=load(d/'case.json')
    rt=load(d/'runtime.json')
    frames=case['frames']
    count=len(frames)+1
    data=pack_frames([frames[0]]+frames,rt['inputs'])
    size=count*2*sum(p['bytes'] for p in rt['outputs'])
    ref=meta['build']['qualification']['tests']['original_trace']
    if ref['count']!=count or ref['input']!=sha(data):raise ValueError('stimulus drift')
    grids=dict(original=None,serial=1,parallel=meta['groups'])
    device=Regional(d/'device.cubin')
    if device.uuid!=uuid:raise ValueError('wrong GPU')
    device.attach(d/'split.cubin')
    samples=[]
    try:
        for i in range(14):
            order=list(grids)
            j=i%3
            order=order[j:]+order[:j]
            if i%2:order.reverse()
            for tag in order:
                raw,stats=device.one(data,size,count,grids[tag])
                if stats['physical']!=ref['outputs']:raise ValueError(f'physical mismatch {tag} {i}')
                samples.append(dict(stats,round=i,mode=tag))
                if i==13 and tag=='parallel':
                    trace,=unpack_output(raw,rt['outputs'],1,count,1,True)
                    checked(trace,dict(before=case['expected_pre'],after=case['expected']),case['output_layouts'])
                    write_wave(d/'split.vcd',case,trace)
                    (d/'split.raw').write_bytes(raw)
    finally:
        device.call('cuModuleUnload',[PTR],device.split)
        device.close()
    (d/'samples.json').write_text(json.dumps(dict(gpu=uuid,frames=count,samples=samples),indent=2))
    print('REGION_PASS',d.name,meta['groups'],len(samples))

if __name__=='__main__':
    dest,uuid=sys.argv[1:]
    for n,meta in load(Path('regions.json')).items():
        if meta['route']=='candidate':experiment(Path(dest)/n,meta,uuid)
