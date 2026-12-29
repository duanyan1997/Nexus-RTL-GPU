"""Derive port layouts and bind them to the exported Verilog ports."""
import copy
import re


def type_layout(value_type):
    from nexus.ir.types import HDLType,IndexType,EnumType,MaybeType,StructType,VecType
    from nexus.ir.temporal import StreamType
    from nexus.simulation.codec import type_width
    if isinstance(value_type,StreamType):return type_layout(value_type.type)
    width=type_width(value_type)
    if isinstance(value_type,(HDLType,IndexType,EnumType)):
        return dict(kind='bits',width=width,source_type=repr(value_type))
    if isinstance(value_type,MaybeType):
        payload=type_layout(value_type.element_type)
        if payload['width']+1!=width:raise ValueError('Maybe layout disagrees with Nexus codec')
        return dict(kind='maybe',width=width,valid_bit=payload['width'],payload=payload)
    if isinstance(value_type,VecType):
        element=type_layout(value_type.element_type)
        if value_type.length*element['width']!=width:raise ValueError('Vec layout disagrees with Nexus codec')
        return dict(kind='vec',width=width,length=value_type.length,element=element,
                    element_offsets=[i*element['width'] for i in range(value_type.length)])
    if isinstance(value_type,StructType):
        offset=width;fields=[]
        for name,field_type in value_type.fields:
            layout=type_layout(field_type);offset-=layout['width']
            fields.append(dict(name=name,offset=offset,layout=layout))
        if offset:raise ValueError('Struct layout disagrees with Nexus codec')
        return dict(kind='struct',width=width,fields=fields)
    raise TypeError('unsupported current Nexus port type: '+repr(value_type))

def output_layouts(declaration):
    layouts={}
    def put(name,layout):
        if name in layouts:raise ValueError('expanded Nexus port collision: '+name)
        layouts[name]=layout
    for port in declaration.outputs:
        if port.contract=='event':
            if port.type is not None:
                payload=type_layout(port.type)
                put(port.name,dict(kind='event',width=payload['width'],valid_port=port.name+'_valid',payload=payload))
            put(port.name+'_valid',dict(kind='bits',width=1,source_type='Event.valid'))
        elif port.contract=='stream':put(port.name,type_layout(port.type))
        else:raise ValueError('unsupported output port contract: '+str(port.contract))
    for port in declaration.inputs:
        if port.contract=='event':put(port.name+'_ready',dict(kind='bits',width=1,source_type='Event.ready'))
    return layouts


def bind_ports(case,order,ports):
    result=copy.deepcopy(case);mapping={};ids=[p['port_id'] for p in ports.values()]
    if sorted(ids)!=list(range(1,len(ids)+1)):raise ValueError('exported port IDs are not unique contiguous')
    for direction,key in [('input','inputs'),('output','outputs')]:
        expected={**case[key],**({'clk':1} if direction=='input' else {})}
        logical=order[direction]
        if len(logical)!=len(set(logical)) or set(logical)!=set(expected):raise ValueError('compiler port order differs from contract')
        actual=sorted(((n,p) for n,p in ports.items() if p['direction']==direction),key=lambda item:item[1]['port_id'])
        if len(actual)!=len(logical):raise ValueError('exported port count differs')
        for name,(physical,port) in zip(logical,actual):
            if not re.fullmatch(r'[A-Za-z_]\w*',physical,re.ASCII) or len(port['bits'])!=expected[name]:raise ValueError('exported port width/name differs')
            mapping[name]=physical
    if len(mapping)!=len(ports) or len(set(mapping.values()))!=len(mapping):raise ValueError('port binding is not bijective')
    if mapping.get('clk')!='clk' or mapping.get('reset')!='reset':raise ValueError('clock/reset ABI changed')
    def keys(row):return {mapping[n]:v for n,v in row.items()}
    for key in ('inputs','outputs'):result[key]=keys(case[key])
    for key in ('frames','expected','expected_pre'):
        if key in case:result[key]=[keys(row) for row in case[key]]
    result['registered_outputs']=[mapping[n] for n in case.get('registered_outputs',[])]
    layouts=keys(result['output_layouts'])
    for layout in layouts.values():
        if 'valid_port' in layout:layout['valid_port']=mapping[layout['valid_port']]
    result['output_layouts']=layouts
    if 'input_layouts' in case:
        layouts=keys(result['input_layouts'])
        for layout in layouts.values():
            for field in ('valid_port','ready_port'):
                if field in layout:layout[field]=mapping[layout[field]]
        result['input_layouts']=layouts
    return result,dict(schema=1,authority='CIRCT hw.ModuleType order and Yosys port_id; width and direction checked',logical_to_physical=mapping,compiler_order=order)


def ports_from_rtlil(ports,text,top):
    blocks=re.findall(r'^module \\'+re.escape(top)+r'\s*\n(.*?)^end\s*$',text,re.M|re.S)
    if len(blocks)!=1:raise ValueError('unique RTLIL root module required')
    found={}
    for line in blocks[0].splitlines():
        if not re.match(r'\s+wire\b',line) or not re.search(r'\b(input|output)\s+\d+',line):continue
        match=re.fullmatch(r'\s+wire(?: width (\d+))?(?: upto)?(?: offset -?\d+)?(?: signed)? (input|output) (\d+) \\(\S+)\s*',line)
        if not match:raise ValueError('unsupported RTLIL port wire: '+line)
        width,direction,idx,name=match.groups();width=int(width or 1)
        if name in found or name not in ports or ports[name]['direction']!=direction or len(ports[name]['bits'])!=width:raise ValueError('RTLIL/JSON port mismatch')
        found[name]={**ports[name],'port_id':int(idx)}
    if set(found)!=set(ports):raise ValueError('RTLIL ports missing from JSON contract')
    return found
