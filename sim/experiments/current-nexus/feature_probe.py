"""Compile current features without a GPU claim; preserve every failure verbatim."""
import argparse
import hashlib
import json
from pathlib import Path
import traceback
import sys
import nexus
for parent in Path(__file__).resolve().parents:
    if (parent/'runner/design_files.py').is_file():
        sys.path.insert(0,str(parent/'runner'));break
from design_files import relocate

@nexus.operation
async def delayed(value:nexus.U[8])->nexus.U[8]:
    await nexus.cycle(2)
    return value+3

@nexus.module
async def future_join(value:nexus.In[nexus.Stream[nexus.U[8]]],*,out:nexus.Out[nexus.Stream[nexus.U[8]]])->None:
    result:nexus.U[8]=0
    out.drive(nexus.live(result))
    while True:
        first=delayed(value.observe())
        second=delayed(value.observe()+5)
        a,b=await (first,second)
        result=a+b
        await nexus.cycle()

@nexus.module
async def memory_multiport(address0:nexus.In[nexus.Stream[nexus.U[4]]],address1:nexus.In[nexus.Stream[nexus.U[4]]],
                           data:nexus.In[nexus.Stream[nexus.U[8]]],*,out0:nexus.Out[nexus.Stream[nexus.U[8]]],
                           out1:nexus.Out[nexus.Stream[nexus.U[8]]])->None:
    q0:nexus.U[8]=0
    q1:nexus.U[8]=0
    out0.drive(nexus.live(q0))
    out1.drive(nexus.live(q1))
    memory=nexus.Memory(nexus.U[8],depth=16,init_file='probe-memory.hex',read_ports=2,write_ports=1)
    while True:
        first=memory.read_port(0).read(nexus.Index[16](address0.observe()))
        second=memory.read_port(1).read(nexus.Index[16](address1.observe()))
        a,b=await (first,second)
        q0=a
        q1=b
        await memory.write_port(0).write(nexus.Index[16](address0.observe()),data.observe())
        await nexus.cycle()

@nexus.module
async def memory_validity(address:nexus.In[nexus.Stream[nexus.U[4]]],data:nexus.In[nexus.Stream[nexus.U[8]]],
                          *,out:nexus.Out[nexus.Stream[nexus.U[8]]],valid:nexus.Out[nexus.Stream[nexus.Bool]])->None:
    q:nexus.U[8]=0
    known:nexus.Bool=False
    out.drive(nexus.live(q))
    valid.drive(nexus.live(known))
    memory=nexus.Memory(nexus.U[8],depth=16)
    while True:
        value=await memory.read(nexus.Index[16](address.observe()))
        match value:
            case nexus.Valid(payload):
                q=payload
                known=True
            case nexus.DontCare():
                q=data.observe() & 0
                known=False
        await memory.write(nexus.Index[16](address.observe()),data.observe())
        await nexus.cycle()

@nexus.module
async def event_forward(source:nexus.In[nexus.Event[nexus.U[8]]],*,out:nexus.Out[nexus.Event[nexus.U[8]]])->None:
    out.forward(source)

@nexus.module
async def event_future(source:nexus.In[nexus.Event[nexus.U[8]]],*,out:nexus.Out[nexus.Event[nexus.U[8]]])->None:
    while True:
        value=await source
        result=await delayed(value)
        yield out(result)
        await nexus.cycle()

def main():
    p=argparse.ArgumentParser();p.add_argument('--out',required=True);a=p.parse_args()
    out=Path(a.out);out.mkdir(parents=True,exist_ok=False)
    # Initialization paths are resolved relative to this source file by Nexus.
    image=Path(__file__).with_name('probe-memory.hex')
    expected=' '.join(f'{(i*13+7)&255:02x}' for i in range(16))+'\n'
    if image.read_text()!=expected:raise ValueError('memory image differs')
    results={}
    for declaration in (future_join,memory_multiport,memory_validity,event_forward,event_future):
        name=declaration.name;folder=out/name;folder.mkdir()
        try:
            build=nexus.build(declaration)
            for filename,text in [('source.toir',str(build.toir)),('source.circt',str(build.circt)),('raw.sv',build.verilog)]:
                (folder/filename).write_text(text)
            from nexus.backend.verilog import VerilogBackend
            text,images=relocate(VerilogBackend().emit(build.circt,simulation=True),folder)
            (folder/'simulation.sv').write_text(text)
            (folder/'memory-images.json').write_text(json.dumps(images,indent=2))
            results[name]=dict(status='EMIT_ONLY_NOT_GPU_PASS',sv_sha256=hashlib.sha256((folder/'raw.sv').read_bytes()).hexdigest())
        except Exception as e:
            (folder/'error.txt').write_text(traceback.format_exc());results[name]=dict(status='EMIT_FAILED',error=str(e))
    (out/'results.json').write_text(json.dumps(results,indent=2));print(json.dumps(results),flush=True)
    from runtime_identity import check_loaded
    policy=json.loads(Path('/study/nexus-runtime.json').read_text())
    loaded=check_loaded('/workspace',policy['native_sha256'],Path('/proc/self/maps').read_text(),require_all=True)
    (out/'runtime.json').write_text(json.dumps(dict(source_head=policy['source_head'],loaded_native_sha256=loaded),indent=2))

if __name__=='__main__':main()
