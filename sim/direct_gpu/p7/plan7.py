"""Conservative static region planner for trusted P4-generated LLVM modules."""
import hashlib, json, re, sys
from pathlib import Path
D=Path(__file__).resolve().parents[1]
P6=D.parent/'direct_gpu/support/vsim-p6'
sys.path.insert(0,str(P6))
from regions import Program,offsets
from ownership import ids,iface

class Outside(Exception):
    """A valid P4 design outside this accelerator's domain."""

def require(ok,reason):
    if not ok:raise Outside(reason)

def key(data):return hashlib.sha256(data).hexdigest()

class Graph:
    def __init__(self):
        self.parent={}
    def root(self,node):
        p=self.parent
        p.setdefault(node,node)
        while p[node]!=node:
            p[node]=p[p[node]]
            node=p[node]
        return node
    def edge(self,a,b):
        x,y=self.root(a),self.root(b)
        if x!=y:self.parent[y]=x

PURE=re.compile(r'  %\d+ = (?:'
 r'(?:add|sub|mul|and|or|xor) i\d+ (?:%\d+|-?\d+|true|false), (?:%\d+|-?\d+|true|false)|'
 r'(?:trunc|zext|sext) i\d+ %\d+ to i\d+|'
 r'icmp (?:eq|ne|[us](?:lt|gt|le|ge)) i\d+ (?:%\d+|-?\d+|true|false), (?:%\d+|-?\d+|true|false)|'
 r'select i1 %\d+, i\d+ (?:%\d+|-?\d+|true|false), i\d+ (?:%\d+|-?\d+|true|false)|'
 r'(?:shl|lshr|ashr) i(\d+) %\d+, (\d+)|'
 r'insertvalue \[\d+ x i\d+\] (?:undef|%\d+), i\d+ (?:%\d+|-?\d+|true|false), \d+)')

def parse(lines,types,outwidths,arity,step):
    defs={};loads={};writes={};outputs=[];read=set();chain='undef'
    struct='{ '+', '.join('i%d'%w for w in types)+' }'
    ret='{ '+', '.join('i%d'%w for w in outwidths)+' }'
    require(lines and lines[-1].startswith('  ret '),'control flow')
    for line in lines[:-1]:
        ns=ids(line)
        if ' = load ' in line or line.startswith('  store '):
            require(len(ns)==1 and 'ptr @vsim.memory_layout' in line,'indirect memory')
            m=re.search(r'ptr @vsim\.memory_layout(?:, i32 0, i32 (\d+)\))?, align \d+$',line)
            require(m,'address form')
            i=int(m[1] or 0)
            require(i<len(types),'field index')
            address='@vsim.memory_layout'
            if m[1] is not None:address=f'getelementptr inbounds ({struct}, ptr {address}, i32 0, i32 {i})'
            base=line.rsplit(', align ',1)[0]
            v=ns[0]
            if ' = load ' in line:
                require(base==f'  %{v} = load i{types[i]}, ptr {address}','noncanonical load')
                require(i not in read and i not in writes,'old-state ordering')
                read.add(i);loads[v]=i
            else:
                require(base==f'  store i{types[i]} %{v}, ptr {address}','noncanonical store')
                require(step and i in read and i not in writes,'write ownership')
                writes[i]=v
        elif ' = insertvalue {' in line:
            idx=len(outputs)
            require(idx<len(outwidths) and len(ns)>=2,'partial result tuple')
            require(line==f'  %{ns[0]} = insertvalue {ret} {chain}, i{outwidths[idx]} %{ns[-1]}, {idx}','return chain')
            chain=f'%{ns[0]}';outputs.append(ns[-1])
        else:
            match=PURE.fullmatch(line)
            require(match is not None,'operation: '+line.strip().split(' = ')[-1].split()[0])
            if match[1]:require(int(match[2])<int(match[1]),'unsafe shift')
            defs[ns[0]]=line
    require(lines[-1]==f'  ret {ret} {chain}' and len(outputs)==len(outwidths),'output coverage')
    require(read==set(range(len(types))) and len(writes)==(len(types) if step else 0),'state coverage')
    # P4 generated and verified the SSA. Check use closure independently for the properties used by slicing.
    known=set(range(arity))|set(loads)
    for v,line in defs.items():
        require(v not in known and set(ids(line)[1:])<=known,'SSA closure')
        known.add(v)
    require((set(outputs)|set(writes.values()))<=known,'result sources')
    return defs,loads,writes,outputs

def connect(graph,parts,ni,reset):
    defs,loads,writes,outputs=parts
    for kind,roots in [('s',writes.items()),('o',enumerate(outputs))]:
        for index,root in roots:
            sink=(kind,index);graph.root(sink)
            todo=[root];seen=set()
            while todo:
                v=todo.pop()
                if v in seen:continue
                seen.add(v)
                if v<ni:
                    if v!=reset:graph.edge(sink,('i',v))
                elif v in loads:graph.edge(sink,('s',loads[v]))
                else:todo.extend(ids(defs[v])[1:])

class AutoProgram(Program):
    def __init__(self,ll,rt,case):
        self.ll=ll;self.rt=rt;self.case=case
        self.iw,self.ow=([p['width'] for p in rt[k]] for k in ('inputs','outputs'))
        self.ib,self.ob=([8*p['bytes'] for p in rt[k]] for k in ('inputs','outputs'))
        self.io,self.ni=offsets(self.ib);self.oo,self.no=offsets(self.ob)
        for k in ('inputs','outputs'):
            if (len(rt[k])!=len(case[k]) or {p['name']:p['width'] for p in rt[k]}!=case[k] or
                any(p['width']<=0 or p['width']>p['bytes']*8 for p in rt[k])):
                raise ValueError('P4 ABI drift')
        require(len(self.ow)>=2,'single output')
        require(case.get('reset_warmup')==1 and case['frames'][0]['reset']==1,'initial protocol')
        require(case['profile']=='stimulus' and case['inputs'].get('reset')==1,'protocol')
        from observable_bits import validate_row
        for label,streams in [('inputs',['frames']),('outputs',['expected_pre','expected'])]:
            layouts=case[label[:-1]+'_layouts']
            if {n:l['width'] for n,l in layouts.items()}!=case[label]:
                raise ValueError('P4 layout drift')
            def plain(l):
                if l['kind']=='vec':return plain(l['element'])
                if l['kind']=='struct':return all(plain(f['layout']) for f in l['fields'])
                return l['kind']=='bits'
            require(all(plain(l) for l in layouts.values()),'validity domain')
            full={n:(1<<w)-1 for n,w in case[label].items()}
            for k in streams:
                if len(case[k])!=len(case['frames']):raise ValueError('frame count drift')
                for row in case[k]:
                    require(validate_row(row,layouts)[1]==full,'partial observation')
                    require(all(type(v) is int for v in row.values()),'four-state result')
        require('seq.firmem' not in ll and not re.search(r'^\s*%.* = (?:getelementptr|call .*@llvm\.)',ll,re.M),'memory or intrinsic')
        m=re.search(r'^@vsim.memory_layout = internal global \{ (i\d+(?:, i\d+)*) \} zeroinitializer$',ll,re.M)
        require(m and len(re.findall('^@',ll,re.M))==1,'non-scalar, nonzero or missing layout')
        self.types=[int(t[1:]) for t in m[1].split(', ')]
        self.state,self.ns=offsets(self.types)
        functions={}
        for chunk in ll.split('\ndefine ')[1:]:
            desc,*lines=chunk.split('\n}')[0].splitlines()
            functions[desc.split('@')[1].split('(')[0]]=desc,lines
        top=case['top']
        if rt['version']!=1 or rt['step']!='vsim_ciface_'+top or rt['eval']!=rt['step']+'_vsim_eval':
            raise ValueError('P4 ABI identity')
        require(set(functions)=={top,top+'_vsim_eval',rt['step'],rt['eval']},'ABI form')
        reset=[p['name'] for p in rt['inputs']].index('reset')
        g=Graph();self.steps=[]
        for name in (top,top+'_vsim_eval'):
            iface(functions['vsim_ciface_'+name][1],name,rt)
            desc,lines=functions[name]
            args=', '.join(f'i{w} %{i}' for i,w in enumerate(self.iw))
            ret=', '.join('i%d'%w for w in self.ow)
            require(desc=='{ '+ret+' } @'+name+'('+args+') {','function signature')
            parts=parse(lines,self.types,self.ow,len(self.iw),name==top)
            connect(g,parts,len(self.iw),reset)
            self.steps.append(parts)
        labels={}
        for i in range(len(self.ow)):
            labels.setdefault(g.root(('o',i)),len(labels))
        require(len(labels)>1,'one dependency component')
        require(all(g.root(('s',i)) in labels for i in range(len(self.types))),'unobserved state component')
        self.groups=len(labels)
        self.owners=[labels[g.root(('s',i))] for i in range(len(self.types))]
        self.outgroups=[labels[g.root(('o',i))] for i in range(len(self.ow))]
        for i in range(self.groups):self.slice(i)

    def report(self):
        return dict(route='candidate',groups=self.groups,states=len(self.types),outputs=len(self.ow),
                    fields=self.owners,ports=self.outgroups,source=key(self.ll.encode()))

def plan(ll,rt,case,*,offline,instances=1):
    if not offline or instances!=1:return None,dict(route='original',reason='online feedback or multiple instances')
    try:p=AutoProgram(ll,rt,case)
    except Outside as e:return None,dict(route='original',reason=str(e))
    return p,p.report()
