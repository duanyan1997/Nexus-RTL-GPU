"""Resolve port ownership from real LLVM dependencies."""
import re
from audit6 import check

def ids(line):
    return list(map(int,re.findall(r'%(\d+)',line)))

def iface(lines,name,rt):
    args=rt['inputs'];outs=rt['outputs']
    src={};dst={};call=None;writes=set()
    for line in lines:
        nums=ids(line)
        if ' = load ' in line:
            result,arg=nums
            check(arg<len(args) and 'load i%d,'%(8*args[arg]['bytes']) in line,'wrong input size')
            src[result]=arg
        elif ' = trunc ' in line:
            result,v=nums;src[result]=src[v]
        elif ' = call ' in line:
            check(call is None and '@'+name+'(' in line,'unexpected call')
            call=nums[0]
            check([src[i] for i in nums[1:]]==list(range(len(args))),'input permutation')
        elif ' = extractvalue ' in line:
            result,v=nums;check(v==call,'wrong return')
            dst[result]=int(line.rsplit(' ',1)[1])
        elif ' = zext ' in line:
            result,v=nums;dst[result]=dst[v]
        elif line.startswith('  store '):
            v,ptr=nums
            i=ptr-len(args)
            check(i==dst[v] and i not in writes and 'store i%d '%(8*outs[i]['bytes']) in line,'output placement')
            writes.add(i)
        else:check(line=='  ret void','unknown ABI operation')
    check(writes==set(range(len(outs))),'output coverage')
