"""Pre-optimization checks for compiling a trusted source case for CPU differential testing.
The surrounding loader must bind compiler-owned layouts and the source reference. No GPU claim.
"""
import hashlib, json, re
from collections import Counter
from pathlib import Path
from nexus._mlir import ir
from nexus._mlir.dialects import hw,toir
from observable_bits import validate_row
from prepare_rtl import require,resolve_invalid,prepare
from . import consumption, candidate
from .signed_unit import owner

OPS=set("""builtin.module hw.module hw.instance hw.output hw.type_scope hw.typedecl hw.constant
hw.aggregate_constant hw.array_concat hw.array_create hw.array_get hw.array_slice hw.bitcast
hw.struct_create hw.struct_extract comb.add comb.and comb.concat comb.divs comb.divu comb.extract
comb.icmp comb.mods comb.modu comb.mul comb.mux comb.or comb.parity comb.replicate comb.shl
comb.shrs comb.shru comb.sub comb.xor seq.compreg seq.initial seq.yield seq.firmem
seq.firmem.write_port seq.firmem.read_port sv.constantX""".split())
ATTR={
'hw.module':'module_type parameters result_locs sym_name','hw.instance':'argNames instanceName moduleName parameters resultNames',
'hw.constant':'value','hw.aggregate_constant':'fields','hw.type_scope':'sym_name','hw.typedecl':'sym_name type',
'hw.struct_extract':'fieldIndex','comb.icmp':'predicate','comb.extract':'lowBit',
'seq.compreg':'inner_sym name nexus.retiming nexus.suspension_slot operandSegmentSizes',
'seq.firmem':'init name readLatency writeLatency ruw wuw','seq.firmem.write_port':'operandSegmentSizes'}
ARITH={'comb.divs','comb.mods','comb.divu','comb.modu'}

def digest(data):
    return hashlib.sha256(data).hexdigest()

def controls(case,resources,images):
    require(case.get('top') and case.get('output_layouts'),'NO_TYPED_REFERENCE')
    require(case.get('reset_warmup') is True,'WARMUP')
    layouts=case['output_layouts']
    require({n:v['width'] for n,v in layouts.items()}==case['outputs'],'OUTPUT_WIDTH')
    for name,v in layouts.items():
        if v['kind']=='event':
            ctrl=v['valid_port']
            require(ctrl==name+'_valid' and ctrl in layouts and layouts[ctrl].get('source_type')=='Event.valid',
                    'EVENT_CONTROL '+name)
    require(set(resources)=={x['path'] for x in images},'RESOURCE_SET')
    for x in images:
        key=x['path']
        require(re.fullmatch(r'memory-init/[0-9a-f]{64}\.(bin|hex)',key) and
                digest(resources[key])==x['sha256']==Path(key).stem and len(resources[key])==x['bytes'],
                'RESOURCE_DIGEST '+key)
    frames=case['frames']
    require(len(frames)>0 and len(frames)==len(case['expected_pre'])==len(case['expected'])
            and frames[0].get('reset')==1,'MISSING_PHASE_OR_CYCLE')
    if 'target_cycles' in case:
        target=case['target_cycles']
        require(type(target) is int and target>0 and len(frames)>=target+2,'MISSING_DRAIN')
    widths=case['inputs']
    for i,f in enumerate(frames):
        require(set(f)==set(widths) and all(type(v) is int and 0<=v<1<<widths[k] for k,v in f.items()),f'FRAME {i}')
    bits={}
    for phase in ('expected_pre','expected'):
        count=0
        for i,row in enumerate(case[phase]):
            try:
                require(all(v is not None for v in row.values()),'missing lane')
                _,masks=validate_row(row,layouts)
            except ValueError as exc:
                raise ValueError(f'REFERENCE {phase} {i} {exc}') from exc
            count+=sum(m.bit_count() for m in masks.values())
        require(count,'NO_DEFINED_BITS '+phase)
        bits[phase]=count
    return bits

def layout_type(layout):
    k,w=layout['kind'],layout['width']
    require(type(w) is int and w>0,'LAYOUT_WIDTH')
    if k=='bits':
        return 'i'+str(w)
    if k in ('event','maybe'):
        inner=layout_type(layout['payload'])
        require(layout['payload']['width']+(k=='maybe')==w,'PAYLOAD_WIDTH')
        if k=='event':
            return inner
        require(layout['valid_bit']==w-1,'VALID_BIT')
        return '!hw.struct<valid: i1, data: '+inner+'>'
    if k=='vec':
        element=layout['element']
        size=element['width']
        require(size*layout['length']==w and layout['element_offsets']==list(range(0,w,size)),'ELEMENT_OFFSETS')
        item=layout_type(element)
        if item.startswith('!hw.array<'):
            item=item.removeprefix('!hw.')
        return f'!hw.array<{layout["length"]}x{item}>'
    require(k=='struct','LAYOUT_KIND')
    fields=[]
    for field in layout['fields']:
        w-=field['layout']['width']
        require(field['offset']==w,'FIELD_OFFSET')
        fields.append(field['name']+': '+layout_type(field['layout']))
    require(not w,'STRUCT_WIDTH')
    return '!hw.struct<'+', '.join(fields)+'>'

def width(ty):
    s=str(ty)
    if re.fullmatch(r'i[0-9]+',s):
        return ir.IntegerType(ty).width
    if s.startswith('!hw.struct<'):
        return sum(width(t) for _,t in hw.StructType(ty).get_fields())
    if s.startswith('!hw.array<'):
        arr=hw.ArrayType(ty)
        return arr.size*width(arr.element_type)
    raise ValueError('UNSUPPORTED_TYPE '+str(ty))

def interface(op,case):
    mt=hw.ModuleType(op.attributes['module_type'].value)
    ins=dict(zip(mt.input_names,mt.input_types,strict=True))
    outs=dict(zip(mt.output_names,mt.output_types,strict=True))
    require(len(ins)==len(mt.input_names) and len(outs)==len(mt.output_names),'DUPLICATE_PORT')
    require(str(ins.pop('clk',None))=='!seq.clock' and {n:width(t) for n,t in ins.items()}==case['inputs'],
            'INPUT_SIGNATURE')
    require({n:width(t) for n,t in outs.items()}==case['outputs'],'OUTPUT_SIGNATURE')
    for n,t in outs.items():
        require(str(t)==layout_type(case['output_layouts'][n]),'OUTPUT_LAYOUT '+n+' '+str(t)[:120])
    for n,v in case.get('input_layouts',{}).items():
        require(n in ins and str(ins[n])==layout_type(v),'INPUT_LAYOUT '+n)

def constant(v):
    node=owner(v)
    if node is not None and node.name=='hw.constant':
        return ir.IntegerAttr(node.attributes['value']).value % (1<<width(v.type))

def arithmetic(op):
    a,b=op.operands
    w=width(op.result.type)
    signed=op.name in ('comb.divs','comb.mods')
    if w==1 and signed:
        return 'signed_unit'
    divisor=constant(b)
    if divisor is not None and divisor!=0 and not (signed and divisor==(1<<w)-1):
        return 'safe_literal'
    uses=list(op.result.uses)
    require(len(uses)==1 and uses[0].operand_number==1 and uses[0].owner.operation.name=='comb.mux',
            'UNGUARDED_ARITHMETIC')
    guard=uses[0].owner.operation
    x=owner(guard.operands[2])
    require(x is not None and x.name=='sv.constantX','MISSING_INVALID_ARM')
    valid=guard.operands[0]
    if signed and divisor is None:
        require(2<=w<=8,'UNPROVED_SIGNED_WIDTH')
        consumption.check_domain(valid,op,w)
    else:
        cmp=owner(valid)
        require(cmp is not None and cmp.name=='comb.icmp' and ir.IntegerAttr(cmp.attributes['predicate']).value==1
                and cmp.operands[0]==(a if signed else b)
                and constant(cmp.operands[1])==((1<<(w-1)) if signed else 0)
                and (not signed or divisor==(1<<w)-1),'WRONG_ARITHMETIC_DOMAIN')
    return 'typed' if all(u.owner.operation.name=='hw.struct_create' for u in guard.result.uses) else 'consumed'

def inspect(raw,case):
    counts=Counter()
    guards=Counter()
    types=set()
    attrs=set()
    roots=0
    with ir.Context() as ctx,ir.Location.unknown():
        toir.register_dialect(ctx)
        module=ir.Module.parse(raw,context=ctx)
        require(module.operation.verify(),'INVALID_IR')
        stack=[module.operation]
        while stack:
            op=stack.pop()
            k=op.name
            counts[k]+=1
            loc=f'{k} #{counts[k]}'
            require(k in OPS,'UNSUPPORTED_OPERATION '+loc)
            keys=set(op.attributes)
            bad=keys-set(ATTR.get(k,'').split())-{'sv.namehint'}
            require(not bad,'UNKNOWN_ATTRIBUTE '+loc+' '+str(sorted(bad)))
            attrs.update((k,a) for a in keys)
            for v in op.results:
                ty=str(v.type)
                if ty not in types:
                    if re.fullmatch('i[0-9]+',ty):
                        require(1<=width(v.type)<=256,'UNREVIEWED_WIDTH '+loc+' '+ty)
                    elif not re.fullmatch(r'!seq\.(?:immutable<i\d+>|firmem<\d+ x \d+>)',ty):
                        require(ty.startswith(('!hw.struct<','!hw.array<')) and width(v.type)>0,
                                'UNREVIEWED_TYPE '+loc+' '+ty)
                    types.add(ty)
            if k in ('hw.module','hw.instance'):
                require(str(op.attributes['parameters'])=='[]','PARAMETERS '+loc)
                if k=='hw.module' and op.attributes['sym_name'].value==case['top']:
                    interface(op,case)
                    roots+=1
            elif k in ARITH:
                try:
                    guards[arithmetic(op)]+=1
                except ValueError as err:
                    raise ValueError(loc+' '+str(err)) from err
            elif k=='comb.icmp':
                require(0<=ir.IntegerAttr(op.attributes['predicate']).value<10,'PREDICATE '+loc)
            elif k=='seq.firmem':
                mode=[ir.IntegerAttr(op.attributes[n]).value for n in ('readLatency','writeLatency','ruw','wuw')]
                require(mode==[0,1,1,1],'MEMORY_MODE '+loc+' '+str(mode))
            elif k=='seq.compreg' and 'nexus.retiming' in keys:
                require(str(op.attributes['nexus.retiming']) in ('"fixed"','"movable"'),'RETIME '+loc)
            stack.extend(child.operation for r in op.regions for block in r.blocks for child in block.operations)
    require(roots==1,'ROOT_COUNT')
    return dict(ops=dict(counts),arithmetic=dict(guards),types=sorted(types),attributes=sorted(attrs))

def qualify(src,case,images,resources,ones=False):
    """Produce one CPU test candidate. Never retry under a weaker rule."""
    require(case.get('top') and case.get('output_layouts'),'NO_TYPED_REFERENCE')
    text=src.decode()
    record=inspect(text,case)
    record['bits']=controls(case,resources,images)
    if 'consumed' in record['arithmetic']:
        text,proofs=consumption.rewrite(text,case,ones)
        record['proofs']={'consumed':proofs}
    elif 'signed_unit' in record['arithmetic'] or record['ops'].get('sv.constantX'):
        text,record['proofs']=candidate.specialize(text,case,ones)
    checked,outputs=resolve_invalid(text,case,ones,images)
    require('sv.constantX' not in checked,'UNRESOLVED_X')
    record.update(source=digest(src),staged=digest(text.encode()),checked=digest(checked.encode()),
                  typed_outputs=outputs,cycles=len(case['frames']))
    return text,record

def execute(dest,text,case,images,resources,record,ones=False):
    dest.mkdir()
    (dest/'source.circt').write_bytes(text.encode())
    for fn,obj in [('case',case),('memory-images',images),('entry',record)]:
        (dest/(fn+'.json')).write_text(json.dumps(obj,sort_keys=True)+'\n')
    for rel,data in resources.items():
        p=dest/rel
        p.parent.mkdir(exist_ok=True)
        p.write_bytes(data)
    prepare(dest,ones)
    actual=dest/'specialized.mlir'
    require(digest((actual if actual.exists() else dest/'source.circt').read_bytes())==record['checked'],
            'STAGED_INPUT_DRIFT')
