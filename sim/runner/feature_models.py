"""Independent source-level schedule models, fixed before running RTL/GPU."""
import random

PORTS={
 'future_join':({'reset':1,'value':8},{'out':8}),
 'memory_multiport':({'reset':1,'address0':4,'address1':4,'data':8},{'out0':8,'out1':8}),
 'memory_validity':({'reset':1,'address':4,'data':8},{'out':8,'valid':1}),
 'event_forward':({'reset':1,'source':8,'source_valid':1,'out_ready':1},{'out':8,'out_valid':1,'source_ready':1}),
}
def oracle(name,frames):
    rows=[];phase='BOOT';pending=None;write=None;q={n:0 for n in PORTS[name][1]}
    memory=[(i*13+7)&255 for i in range(16)] if name=='memory_multiport' else [None]*16
    for f in frames:
        if name=='event_forward':
            rows.append(dict(out=f['source'],out_valid=f['source_valid'],source_ready=f['out_ready']));continue
        # A write accepted on a prior cycle reaches the memory even if control resets now.
        if write is not None:memory[write[0]]=write[1];write=None
        if f['reset']:phase='BOOT';q={n:0 for n in q};pending=None
        elif phase=='BOOT':phase='ISSUE'
        elif phase=='ISSUE':
            if name=='future_join':pending=(2*f['value']+11)&255;phase='DELAY'
            elif name=='memory_multiport':pending=[memory[f['address0']],memory[f['address1']]];phase='COMMIT'
            else:pending=memory[f['address']];phase='COMMIT'
        elif phase=='DELAY':phase='COMMIT'
        elif phase=='COMMIT':
            if name=='future_join':q=dict(out=pending);phase='ISSUE'
            else:
                q=dict(out0=pending[0],out1=pending[1]) if name=='memory_multiport' else dict(out=pending or 0,valid=int(pending is not None))
                write=(f['address0'] if name=='memory_multiport' else f['address'],f['data']);phase='WRITE_COMPLETE'
        elif phase=='WRITE_COMPLETE':phase='ISSUE'
        rows.append(dict(q))
    return rows

def case(name):
    inputs,outputs=PORTS[name];rng=random.Random(20261114);frames=[];pending=None
    for c in range(258):
        f={n:rng.randrange(1<<w) for n,w in inputs.items()};f['reset']=int(c<4)
        if name=='memory_validity':f['address']=(c//16)%16
        if name=='event_forward':
            if f['reset']:pending=None
            elif pending is None and c<256 and rng.randrange(3):pending=rng.randrange(256)
            f['source_valid']=int(pending is not None)
            if pending is not None:f['source']=pending
            if c>=256:f['out_ready']=1
            if f['source_valid'] and f['out_ready']:pending=None
        frames.append(f)
    return dict(profile=name,top=name,inputs=inputs,outputs=outputs,frames=frames,expected=oracle(name,frames),
                target_cycles=256,registered_outputs=[] if name=='event_forward' else list(outputs),
                observation='POST_EDGE_SETTLED',scope='current language feature; status determined by workflow evidence')
