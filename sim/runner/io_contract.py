"""Known-bit I/O contract for a source profile; no simulator-specific oracle."""
import re

def free_name(names,base):
    candidate=base;i=0
    while candidate in names:i+=1;candidate=base+'_'+str(i)
    return candidate

def observation_top(case):
    return case.get('observed_top') or free_name({case['top']},'gem_observed_top')

def baseline_ports(case,log):
    skipped=set(re.findall(r'skipped output for port ([A-Za-z_]\w*)(?:\[\d+\])? as it is a pass-through of input port',log))
    omitted=set(skipped&set(case['outputs']))
    for name,layout in case.get('output_layouts',{}).items():
        if layout['kind']=='event' and layout['valid_port'] in omitted:omitted.add(name)
    omitted=sorted(omitted)
    if set(omitted)&set(case.get('registered_outputs',['count_out'])):raise ValueError('upstream omitted a required registered output')
    return {n:w for n,w in case['outputs'].items() if n not in omitted},omitted

def validate_vcd_inputs(gate, vcd):
    """Check GEM's exact (name, bit-or-scalar) binding before allocating a GPU."""
    required=set();given=set()
    for line in gate.splitlines():
        if not re.match(r'\s*input\b',line):continue
        m=re.fullmatch(r'\s*input\s+(?:wire\s+)?(?:\[(\d+):(\d+)\]\s+)?(\w+)\s*;\s*',line)
        if not m:raise ValueError('unrecognized GEM netlist input declaration: '+line)
        if m[1] is None:required.add((m[3],None))
        else:required.update((m[3],i) for i in range(min(int(m[1]),int(m[2])),max(int(m[1]),int(m[2]))+1))
    for line in vcd.splitlines():
        if not line.startswith('$var '):continue
        fields=line.split();width=int(fields[2]);name=fields[4]
        if fields[5]=='$end':given.update([(name,None)] if width==1 else [(name,i) for i in range(width)])
        else:
            m=re.fullmatch(r'\[(\d+)(?::(\d+))?\]',fields[5])
            if not m:raise ValueError('unrecognized VCD range')
            lo,hi=sorted((int(m[1]),int(m[2] or m[1])));given.update((name,i) for i in range(lo,hi+1))
    if not required or not required<=given:raise ValueError('GEM VCD input binding mismatch: '+repr(required-given))

def parse_samples(text, outputs, count, *, layouts=None,radix=16,prefix='SMP'):
    rows=[]
    for line in text.splitlines():
        if not line.startswith(prefix+' '):continue
        parts=line.split()
        if int(parts[1].removeprefix('c='))!=len(rows):raise ValueError('CPU sample order')
        pairs=[p.split('=',1) for p in parts[2:]];fields=dict(pairs)
        if len(pairs)!=len(fields):raise ValueError('duplicate CPU output field')
        if set(fields)!=set(outputs):raise ValueError('CPU output fields')
        row={}
        for name,width in outputs.items():
            if radix==2 and (len(fields[name])!=width or not re.fullmatch('[01xXzZ]+',fields[name])):
                raise ValueError('CPU binary output physical width or syntax: '+name)
            if re.search('[xXzZ]',fields[name]):
                if layouts is None or radix!=2:raise ValueError('unknown CPU output: '+name)
                value=fields[name]
            else:
                value=int(fields[name],radix)
                if not 0<=value<1<<width:raise ValueError('CPU output width')
            row[name]=value
        if layouts is not None:
            from observable_bits import validate_row
            validate_row(row,layouts)
        rows.append(row)
    if len(rows)!=count:raise ValueError(f'CPU incomplete {len(rows)}/{count}')
    return rows

def vcd_samples(path, outputs, count, phase=15,*,layouts=None):
    ids={};decl={n:set() for n in outputs};known={n:0 for n in outputs};value={n:0 for n in outputs}
    rows=[];timestamp=None
    def flush():
        if timestamp is None or timestamp<phase or (timestamp-phase)%10:return
        c=(timestamp-phase)//10
        if c>=count:return
        if c!=len(rows):raise ValueError('GPU timestamp gap or duplicate')
        row={}
        for n,w in outputs.items():
            if decl[n]!=set(range(w)):raise ValueError('missing GPU output: '+n)
            if known[n]!=(1<<w)-1:
                if layouts is None:raise ValueError('unknown GPU output: '+n)
                row[n]=''.join(str((value[n]>>bit)&1) if known[n]&(1<<bit) else 'x' for bit in reversed(range(w)))
            else:row[n]=value[n]
        if layouts is not None:
            from observable_bits import validate_row
            validate_row(row,layouts)
        rows.append(row)
    with open(path,encoding='ascii') as f:
        for line in f:
            t=line.split()
            if not t:continue
            if t[0]=='$var':
                m=re.fullmatch(r'(\w+?)(?:\[(\d+)\])?',t[4])
                if not m or m[1] not in outputs:continue
                n=m[1];bit=int(m[2] or 0)
                if t[2]!='1' or bit>=outputs[n] or bit in decl[n] or t[3] in ids:
                    raise ValueError('GPU declaration mismatch')
                decl[n].add(bit);ids[t[3]]=(n,1<<bit)
            elif t[0].startswith('#'):
                flush();n=int(t[0][1:])
                if timestamp is not None and n<=timestamp:raise ValueError('non-increasing VCD timestamp')
                timestamp=n
            elif t[0][0] in '01xXzZ' and t[0][1:] in ids:
                n,mask=ids[t[0][1:]];v=t[0][0]
                if v in '01':known[n]|=mask;value[n]=(value[n]&~mask)|(mask if v=='1' else 0)
                else:known[n]&=~mask
    flush()
    if len(rows)!=count:raise ValueError(f'GPU incomplete {len(rows)}/{count}')
    return rows

def compare(actual, expected, outputs,*,layouts=None):
    if layouts is not None:
        if {n:l['width'] for n,l in layouts.items()}!=outputs:raise ValueError('typed layout/physical output mismatch')
        from observable_bits import compare_rows
        return compare_rows(actual,expected,layouts)
    if not actual or len(actual)!=len(expected):raise ValueError('empty or unequal comparison')
    diffs=[]
    for c,(a,b) in enumerate(zip(actual,expected)):
        if set(a)!=set(outputs) or set(b)!=set(outputs):raise ValueError('comparison fields')
        for n in outputs:
            if a[n]!=b[n]:diffs.append(dict(cycle=c,port=n,actual=a[n],expected=b[n]))
    return diffs

def wrapper(case):
    ports={**case['inputs'],'clk':1};outputs=case['outputs']
    decl=[f'input wire '+(f'[{w-1}:0] ' if w>1 else '')+n for n,w in ports.items()]
    decl+=['input wire __gem_observe_clk']
    decl+=[f'output reg '+(f'[{w-1}:0] ' if w>1 else '')+n+f" = {w}'d0" for n,w in outputs.items()]
    decl+=['output reg __gem_observe_q']
    names=list(ports)+list(outputs)
    instance=free_name(set(names)|{'__gem_observe_clk','__gem_observe_q'},'subject')
    used=set(names)|{'__gem_observe_clk','__gem_observe_q',instance};raw={}
    for n in outputs:
        raw[n]=free_name(used,'__gem_source_'+n);used.add(raw[n])
    wires=''.join('wire '+(f'[{w-1}:0] ' if w>1 else '')+raw[n]+';\n' for n,w in outputs.items())
    connections=','.join(f'.{n}({raw.get(n,n)})' for n in names)
    captures=''.join(n+' <= '+raw[n]+';\n' for n in outputs)
    return 'module '+observation_top(case)+'('+','.join(decl)+');\n'+wires+case['top']+' '+instance+'('+connections+');\n'+\
        'always @(posedge __gem_observe_clk) begin\n'+captures+'__gem_observe_q <= reset;\nend\nendmodule\n'

def gate_input_declarations(gate):
    result={}
    for line in gate.splitlines():
        if not re.match(r'\s*input\b',line):continue
        match=re.fullmatch(r'\s*input\s+(?:wire\s+)?(?:\[(\d+):(\d+)\]\s+)?(\w+)\s*;\s*',line)
        if not match:raise ValueError('unsupported final GEM input declaration: '+line)
        high,low,name=match.groups()
        if name in result:raise ValueError('duplicate final GEM input: '+name)
        if high is not None and (int(low)!=0 or int(high)<int(low)):
            raise ValueError('final GEM input must have zero-based descending range')
        result[name]=dict(width=int(high)+1 if high is not None else 1,ranged=high is not None)
    if not result:raise ValueError('missing final GEM input declarations')
    return result

def input_vcd(case, observed, *, gate=None):
    inputs={**case['inputs'],'clk':1}
    if observed:inputs['__gem_observe_clk']=1
    declarations=gate_input_declarations(gate) if gate is not None else None
    if declarations is not None and {n:d['width'] for n,d in declarations.items()}!=inputs:
        raise ValueError('final GEM input set or physical width differs from case')
    ids={n:'v'+str(i) for i,n in enumerate(inputs)}
    lines=['$timescale 1ns $end','$scope module tb $end']
    lines += [f'$var wire {w} {ids[n]} {n}'+(' [0:0]' if declarations is not None and w==1 and declarations[n]['ranged'] else '')+' $end' for n,w in inputs.items()]
    lines+=['$upscope $end','$enddefinitions $end']
    events={0:{**case['frames'][0],'clk':0}}
    if observed:events[0]['__gem_observe_clk']=0
    if case.get('reset_warmup'):events[1]={'clk':1};events[2]={'clk':0}
    for c,row in enumerate(case['frames']):
        base=10*(c+1);events.setdefault(base,{}).update(row)
        events.setdefault(base+5,{})['clk']=1;events.setdefault(base+10,{})['clk']=0
        if observed:
            if 'expected_pre' in case:
                events.setdefault(base+2,{})['__gem_observe_clk']=1
                events.setdefault(base+3,{})['__gem_observe_clk']=0
            events.setdefault(base+7,{})['__gem_observe_clk']=1
            events.setdefault(base+8,{})['__gem_observe_clk']=0
    for t,values in sorted(events.items()):
        lines.append('#'+str(t))
        for n,v in values.items():lines.append(f'b{v:0{inputs[n]}b} {ids[n]}')
    return '\n'.join(lines)+'\n'

def testbench(case, top, observed, *, source_waveform=False):
    inputs=case['inputs'];outputs=case['outputs'];rows=case['frames'];lines=['`timescale 1ns/1ps','module tb;reg clk=0;']
    if source_waveform:
        lines.append('initial begin $dumpfile("reference-source.vcd"); $dumpvars(1,tb); end')
    lines += [f'reg [{w-1}:0] {n};' for n,w in inputs.items()]
    lines += [f'wire [{w-1}:0] {n};' for n,w in outputs.items()]
    if observed:lines+=['reg __gem_observe_clk=0;wire __gem_observe_q;']
    names=['clk',*inputs,*outputs]+(['__gem_observe_clk','__gem_observe_q'] if observed else [])
    instance=free_name(set(names),'dut')
    lines += [top+' '+instance+'('+','.join(f'.{n}({n})' for n in names)+');','initial begin']
    for n,v in rows[0].items():lines.append(f'{n}={inputs[n]}\'d{v};')
    lines.append('#1;clk=1;#1;clk=0;#8;' if case.get('reset_warmup') else '#10;')
    fmt=' '.join(n+('=%b' if case.get('trace_radix')==2 else '=%h') for n in outputs)
    for c,row in enumerate(rows):
        for n,v in row.items():lines.append(f'{n}={inputs[n]}\'d{v};')
        if 'expected_pre' in case:
            display=f'$display("PRE c={c} {fmt}",'+','.join(outputs)+');'
            if observed:lines+=['#2;__gem_observe_clk=1;#1;',display,'__gem_observe_clk=0;#2;clk=1;#1;']
            else:lines+=['#1;',display,'#4;clk=1;#1;']
        else:lines+=['#5;clk=1;#1;']
        if observed:lines+=['#1;__gem_observe_clk=1;#1;']
        lines+=[f'$display("SMP c={c} {fmt}",'+','.join(outputs)+');']
        lines += ['__gem_observe_clk=0;#2;clk=0;'] if observed else ['#4;clk=0;']
    lines+=['$finish;end endmodule']
    return '\n'.join(lines)+'\n'


def compact_testbench(case,top,observed):
    """Same fixed sample schedule with one runtime loop for large SV references."""
    inputs=case['inputs'];outputs=case['outputs'];rows=case['frames']
    names=['clk',*inputs,*outputs]+(['__gem_observe_clk','__gem_observe_q'] if observed else [])
    used=set(names);instance=free_name(used,'dut');used.add(instance)
    storage=free_name(used,'__gem_frames');used.add(storage)
    cycle=free_name(used,'__gem_cycle')
    width=sum(inputs.values());packed='{'+','.join(inputs)+'}'
    lines=['`timescale 1ns/1ps','module tb;reg clk=0;']
    lines += [f'reg [{w-1}:0] {n};' for n,w in inputs.items()]
    lines += [f'wire [{w-1}:0] {n};' for n,w in outputs.items()]
    if observed:lines+=['reg __gem_observe_clk=0;wire __gem_observe_q;']
    lines += [f'reg [{width-1}:0] {storage}[0:{len(rows)-1}];',f'integer {cycle};']
    lines += [top+' '+instance+'('+','.join(f'.{n}({n})' for n in names)+');','initial begin']
    for c,row in enumerate(rows):
        value=0
        for n,w in inputs.items():value=(value<<w)|row[n]
        lines.append(f"{storage}[{c}]={width}'d{value};")
    lines.append(f'{packed}={storage}[0];')
    lines.append('#1;clk=1;#1;clk=0;#8;' if case.get('reset_warmup') else '#10;')
    lines.append(f'for({cycle}=0;{cycle}<{len(rows)};{cycle}={cycle}+1) begin {packed}={storage}[{cycle}];')
    fmt=' '.join(n+('=%b' if case.get('trace_radix')==2 else '=%h') for n in outputs)
    display=lambda prefix:f'$display("{prefix} c=%0d {fmt}",{cycle},'+','.join(outputs)+');'
    if 'expected_pre' in case:
        if observed:lines+=['#2;__gem_observe_clk=1;#1;',display('PRE'),'__gem_observe_clk=0;#2;clk=1;#1;']
        else:lines+=['#1;',display('PRE'),'#4;clk=1;#1;']
    else:lines+=['#5;clk=1;#1;']
    if observed:lines+=['#1;__gem_observe_clk=1;#1;']
    lines+=[display('SMP')]
    lines+=['__gem_observe_clk=0;#2;clk=0;'] if observed else ['#4;clk=0;']
    lines+=['end $finish;end endmodule']
    return '\n'.join(lines)+'\n'
