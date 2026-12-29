"""Lower the current LLVM inputs with the pinned toolchain."""
import json, subprocess

def dump(path, obj):
    path.write_text(json.dumps(obj, sort_keys=True, indent=1) + '\n')

def compile_new(work,new,cpu,tools,image):
    import build as b
    assert image==b.LOWER_IMAGE
    assert all(b.digest(b.LLVM/k)==tools[k] for k in ('opt','llc'))
    for n in new:
        d=work/n
        d.mkdir()
        for fn in ['design.ll','runtime.json']:
            (d/fn).write_bytes(cpu[n+'/'+fn])
    b.container(work,'lower',r'''
      tools=/opt/nexus-toolchain/bin
      "$tools/clang++" $("$tools/llvm-config" --cxxflags) /study/direct_gpu/lower_device.cpp -o lower_device \
        $("$tools/llvm-config" --ldflags --libs core irreader transformutils support --system-libs)
      for n; do (cd "$n"; ../lower_device design.ll runtime.json > device.ll); done
    ''',new,True)
    opt=[str(b.LLVM/'opt'),'-passes=always-inline,globaldce,default<O2>','-S','device.ll','-o','optimized.ll']
    llc=[str(b.LLVM/'llc'),'--expand-div-rem-bits=64','-mtriple=nvptx64-nvidia-cuda','-mcpu=sm_90',
         '-O3','aligned.ll','-o','device.ptx']
    for n in new:
        subprocess.run(opt,cwd=work/n,check=True,timeout=300)
    b.container(work,'legalize','for n; do (cd "$n"; ../lower_device optimized.ll --legalize-stores > aligned.ll); done',new,True)
    for n in new:
        assert b'vsim.memory_layout' not in (work/n/'aligned.ll').read_bytes()
        subprocess.run(llc,cwd=work/n,check=True,timeout=300)
    dump(work/'compiler.json',dict(image=image,tools=tools,opt=opt,llc=llc,new=new))
