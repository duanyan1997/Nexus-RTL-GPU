"""CPU qualification helpers and compiler pins."""
from pathlib import Path
from regions import check, sha, json, HERE

def helpers(p):
    lines=['%layout = type { '+', '.join(f'i{w}' for w in p.types)+' }']
    for name in ('restore','snapshot'):
        lines.append('define void @'+name+'(ptr %buf) {')
        for i,w in enumerate(p.types):
            b=8*((w+7)//8)
            lines.append(f'%a{i} = getelementptr %layout, ptr @vsim.memory_layout, i32 0, i32 {i}')
            lines.append(f'%b{i} = getelementptr i8, ptr %buf, i32 {p.state[i]}')
            restore=name=='restore'
            src,dst=('b','a') if restore else ('a','b')
            x,y=(b,w) if restore else (w,b)
            lines.append(f'%x{i} = load i{x}, ptr %{src}{i}, align 1')
            val=f'%x{i}'
            if x!=y:
                op='trunc' if restore else 'zext'
                lines.append(f'%y{i} = {op} i{x} %x{i} to i{y}')
                val=f'%y{i}'
            lines.append(f'store i{y} {val}, ptr %{dst}{i}, align 1')
        lines.append('ret void\n}')
    return '\n'.join(lines)+'\n'

def tools():
    raw=(HERE.parents[2]/'direct_gpu/compiler.json').read_bytes()
    check(sha(raw)=='84ecf34408191c3945055acc992c17e118e003108c7cc9879974a7ac2ecc41de','compiler lock')
    from build import LLVM
    spec=json.loads(raw)
    for key in ('llc','opt'):
        spec[key][0]=str(LLVM/key)
        check(sha(Path(spec[key][0]).read_bytes())==spec['tools'][key],key)
    return spec
