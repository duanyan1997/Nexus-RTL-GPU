"""SSA slicing and region code generation for AutoProgram."""
import hashlib, json, re
import ownership
from audit6 import HERE, check
def sha(b):return hashlib.sha256(b).hexdigest()
def offsets(widths):
    out=[];n=0
    for w in widths:
        out.append(n)
        n+=(w+7)//8
    return out,n

def slot(line):
    m=re.search(r'ptr @vsim\.memory_layout(?:, i32 0, i32 (\d+)\))?, align \d+$',line)
    check(m,'nonconstant address')
    return int(m[1] or 0)

class Program:
    def slice(self,g):
        state=[i for i,v in enumerate(self.owners) if v==g]
        ports=[i for i,v in enumerate(self.outgroups) if v==g]
        inputs=set();phases=[]
        for phase,(defs,loads,writes,outputs) in enumerate(self.steps):
            todo=[outputs[o] for o in ports]
            if not phase:todo.extend(writes[s] for s in state)
            needed=set()
            while todo:
                v=todo.pop()
                if v in needed:continue
                needed.add(v)
                if v<len(self.iw):inputs.add(v)
                elif v in loads:check(loads[v] in state,'read across owners')
                else:todo.extend(ownership.ids(defs[v])[1:])
            phases.append([line for v,line in defs.items() if v in needed])
        return state,ports,sorted(inputs),phases

    def region(self,g,trace):
        states,ports,inputs,ops=self.slice(g)
        prefix='ptr %src, ptr %dst'+(', ptr %seed, ptr %log' if trace else '')+', i32 %n'
        code=[f'define internal void @part{g}({prefix}) noinline {{','entry:']
        emit=code.append
        def read(tag,base,offset,w,bits=None):
            bits=bits or (w+7)//8*8
            emit(f'%addr{tag} = getelementptr i8, ptr %{base}, i64 {offset}')
            emit(f'%raw{tag} = load i{bits}, ptr %addr{tag}, align 1')
            if bits==w:return '%raw'+tag
            emit(f'%val{tag} = trunc i{bits} %raw{tag} to i{w}')
            return '%val'+tag
        def save(tag,base,offset,w,value,bits=None):
            bits=bits or (w+7)//8*8
            if bits!=w:
                emit(f'%ext{tag} = zext i{w} {value} to i{bits}')
                value='%ext'+tag
            emit(f'%dst{tag} = getelementptr i8, ptr %{base}, i64 {offset}')
            emit(f'store i{bits} {value}, ptr %dst{tag}, align 1')
        initial={s:read('seed'+str(s),'seed',self.state[s],self.types[s]) if trace else '0' for s in states}
        def ref(p,v):
            if v<len(self.iw):return invals[v]
            loads=self.steps[p][1]
            if v in loads:return old[loads[v]] if not p else new[loads[v]]
            return f'%p{p}v{v}'
        old={s:f'%s{s}' for s in states}
        invals={v:('%rawi' if self.iw[v]==self.ib[v] else '%vali')+str(v) for v in inputs}
        new={s:ref(0,self.steps[0][2][s]) for s in states}
        emit('br label %frame\nframe:\n%t = phi i32 [ 0, %entry ], [ %next, %frame ]')
        for s in states:
            emit(f'%s{s} = phi i{self.types[s]} [ {initial[s]}, %entry ], [ {new[s]}, %frame ]')
        emit('%idx = zext i32 %t to i64')
        for tag,base,stride in [('input','src',self.ni),('output','dst',2*self.no)]+([('snapshot','log',self.ns)] if trace else []):
            emit(f'%off{tag} = mul i64 %idx, {stride}')
            emit(f'%{tag} = getelementptr i8, ptr %{base}, i64 %off{tag}')
        for v in inputs:check(read('i'+str(v),'input',self.io[v],self.iw[v],self.ib[v])==invals[v],'read slot')
        for phase in (0,1):
            for line in ops[phase]:
                emit(re.sub(r'%(\d+)',lambda m:ref(phase,int(m[1])),line))
            for o in ports:
                save(f'o{phase}_{o}','output',phase*self.no+self.oo[o],self.ow[o],ref(phase,self.steps[phase][3][o]),self.ob[o])
        if trace:
            for s in states:save('st'+str(s),'snapshot',self.state[s],self.types[s],new[s])
        emit('%next = add i32 %t, 1\n%more = icmp ult i32 %next, %n\nbr i1 %more, label %frame, label %exit\nexit:\nret void\n}')
        return '\n'.join(code)

    def module(self,trace):
        code=[self.region(i,trace) for i in range(self.groups)]
        if trace:
            args='ptr %src, ptr %dst, ptr %seed, ptr %log, i32 %n'
            code.append(f'define void @run({args}) {{')
            code.extend(f'call void @part{i}({args})' for i in range(self.groups))
            code.append('ret void\n}')
        else:
            code+=['declare i32 @llvm.nvvm.read.ptx.sreg.'+reg+'()' for reg in ['ctaid.x','nctaid.x','tid.x']]
            code.append('''define ptx_kernel void @vsim_replay(ptr %src, ptr %dst, i32 %n, i32 %instances, i32 %both) {
entry:
%bid = call i32 @llvm.nvvm.read.ptx.sreg.ctaid.x()
%grid = call i32 @llvm.nvvm.read.ptx.sreg.nctaid.x()
%tid = call i32 @llvm.nvvm.read.ptx.sreg.tid.x()
%lane = icmp eq i32 %tid, 0
%one = icmp eq i32 %instances, 1
%dual = icmp eq i32 %both, 1
%hasdata = icmp ne i32 %n, 0
%a = and i1 %lane, %one
%b = and i1 %dual, %hasdata
%ok = and i1 %a, %b
br i1 %ok, label %dispatch, label %exit
dispatch:
%i = phi i32 [ %bid, %entry ], [ %next, %advance ]
switch i32 %i, label %exit [''')
            code.extend(f'i32 {i}, label %call{i}' for i in range(self.groups))
            code.append(']')
            code.extend(f'call{i}:\ncall void @part{i}(ptr %src, ptr %dst, i32 %n)\nbr label %advance' for i in range(self.groups))
            code.append('%s'%('advance:\n%next = add i32 %i, %grid\nbr label %dispatch\nexit:\nret void\n}'))
        return '\n'.join(code)+'\n'
