"""Fixed TPU input and independent arithmetic reference; row-major signed int8."""
import argparse
import hashlib
import json
from pathlib import Path
import random
import struct

def identity(n):return [int(r==c) for r in range(n) for c in range(n)]
def matmul(a,b,n):return [sum(a[r*n+k]*b[k*n+c] for k in range(n)) for r in range(n) for c in range(n)]
def pack(values):return [sum((x&255)<<(8*j) for j,x in enumerate(values[i:i+4])) for i in range(0,len(values),4)]
def transactions(n,count,*,seed=20261112):
    if n not in (4,8) or count<2:raise ValueError('size 4/8 and at least two transactions required')
    rng=random.Random(seed)
    pairs=[([i%9-4 for i in range(n*n)],[(2*i)%7-3 for i in range(n*n)]),
           (identity(n),[(3*i)%11-5 for i in range(n*n)])]
    pairs += [([rng.randint(-128,127) for _ in range(n*n)],[rng.randint(-128,127) for _ in range(n*n)]) for _ in range(count-2)]
    return pairs

def generate(directory,n,count,*,seed=20261112):
    directory.mkdir(parents=True,exist_ok=True)
    pairs=transactions(n,count,seed=seed);words=n*n//4;zero=(0,)*(2+2*words)
    frames=[(1,)+zero[1:]]*4
    for a,b in pairs:frames += [(0,1,*pack(a),*pack(b))]+[zero]*(5*n-1)
    frames += [zero]*2
    with (directory/'input.bin').open('wb') as f:
        f.write(b'TPB1'+struct.pack('<IQ',n,len(frames)))
        for row in frames:f.write(struct.pack('<%dI'%len(row),*row))
    with (directory/'input.vcd').open('w',encoding='ascii',newline='\n') as f:
        f.write('$timescale 1ns $end\n$scope module tb $end\n$var wire 1 A clk $end\n$var wire 1 B reset $end\n$var wire 1 C start $end\n')
        f.write(f'$var wire {n*n*8} D matrix_a $end\n$var wire {n*n*8} E matrix_b $end\n$upscope $end\n$enddefinitions $end\n#0\n0A\n1B\n0C\n')
        f.write(f'b{0:0{n*n*8}b} D\nb{0:0{n*n*8}b} E\n')
        for c,row in enumerate(frames):
            av=sum(x<<(32*i) for i,x in enumerate(row[2:2+words]));bv=sum(x<<(32*i) for i,x in enumerate(row[2+words:]))
            t=10*(c+1)
            f.write(f'#{t}\n{row[0]}B\n{row[1]}C\nb{av:0{n*n*8}b} D\nb{bv:0{n*n*8}b} E\n#{t+5}\n1A\n#{t+10}\n0A\n')
    expected=[matmul(a,b,n) for a,b in pairs]
    (directory/'expected.json').write_text(json.dumps(expected))
    info=dict(size=n,transactions=count,seed=seed,target_cycles=len(frames)-2,simulated_cycles=len(frames),
              period=5*n,observation='NEXT_INPUT_SETTLED',sha256={name:hashlib.sha256((directory/name).read_bytes()).hexdigest() for name in ('input.bin','input.vcd','expected.json')})
    (directory/'workload.json').write_text(json.dumps(info,indent=2));return info

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('directory',type=Path);p.add_argument('size',type=int);p.add_argument('transactions',type=int)
    a=p.parse_args();print(json.dumps(generate(a.directory,a.size,a.transactions)))
