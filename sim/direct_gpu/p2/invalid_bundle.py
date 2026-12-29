"""Prove that a direct sv.constantX stays within the data field of an invalid Maybe."""
from nexus._mlir import ir
from nexus._mlir.dialects import hw,toir
from .signed_unit import require,owner

def shape(layout):
    width=layout['width']
    require(type(width) is int and width>0,'bad width')
    kind=layout['kind']
    if kind=='bits':
        return f'i{width}'
    if kind=='struct':
        fields=[]
        offset=width
        for field in layout['fields']:
            offset-=field['layout']['width']
            require(field['offset']==offset,'struct offset')
            fields.append(field['name']+': '+shape(field['layout']))
        require(offset==0,'struct width')
        return '!hw.struct<'+', '.join(fields)+'>'
    if kind=='vec':
        element=layout['element']
        size=element['width']
        require(layout['length']*size==width and layout['element_offsets']==list(range(0,width,size)),
                'vector offsets')
        return f'!hw.array<{layout["length"]}x{shape(element)}>'
    raise ValueError('unsupported invalid payload '+kind)

def trace(value,names,layouts,where):
    pending=[value]
    seen=set()
    outputs=set()
    while pending:
        v=pending.pop()
        if v in seen:
            continue
        seen.add(v)
        uses=list(v.uses)
        require(uses,where+' dangling bundle')
        for ref in uses:
            op,pos=ref.owner.operation,ref.operand_number
            if op.name=='hw.output':
                name=names[pos]
                event=layouts[name]
                require(event['kind']=='event' and event['valid_port']==name+'_valid'
                        and name+'_valid' in names,where+' untyped output '+name)
                control=layouts[name+'_valid']
                require(control['kind']=='bits' and control['source_type']=='Event.valid'
                        and control['width']==1 and str(op.operands[list(names).index(name+'_valid')].type)=='i1',
                        where+' untyped control '+name)
                maybe=event['payload']
                require(maybe['kind']=='maybe',where+' ordinary payload '+name)
                payload=maybe['payload']
                require(event['width']==maybe['width']==payload['width']+1 and
                        maybe['valid_bit']==payload['width'],where+' invalid layout '+name)
                fields=hw.StructType(v.type).get_fields()
                require([(k,str(t)) for k,t in fields]==[('valid','i1'),('data',shape(payload))],
                        where+' payload type '+name)
                outputs.add(name)
            elif ((op.name=='comb.mux' and pos in (1,2)) or (op.name=='seq.compreg' and pos==0)):
                require(op.result.type==v.type,where+' changed bundle')
                pending.append(op.result)
            else:
                raise ValueError(f'{where} exposed by {op.name} operand {pos}')
    require(outputs,where+' no typed sink')
    return outputs

def rewrite(source,case,ones=False):
    """Requires source-derived trusted layouts and typed observations, including feedback."""
    with ir.Context() as context,ir.Location.unknown():
        toir.register_dialect(context)
        module=ir.Module.parse(source,context=context)
        require(module.operation.verify(),'invalid CIRCT')
        stack=[module.operation]
        targets=[]
        while stack:
            op=stack.pop()
            stack.extend(x.operation for region in op.regions for block in region.blocks for x in block.operations)
            if op.name!='sv.constantX':
                continue
            uses=list(op.result.uses)
            # Existing mux-only handling must still run for the other X values.
            if uses and all(u.owner.operation.name=='comb.mux' and u.operand_number==2 for u in uses):
                continue
            parent=op.parent
            where=f'{case["top"]} {op.result}'
            require(parent.name=='hw.module' and parent.attributes['sym_name'].value==case['top'],
                    where+' outside root')
            names=list(hw.ModuleType(parent.attributes['module_type'].value).output_names)
            layouts=case['output_layouts']
            require(len(names)==len(layouts) and set(names)==set(layouts),where+' output set')
            sinks=set()
            for u in uses:
                pack=u.owner.operation
                require(pack.name=='hw.struct_create' and u.operand_number==1 and len(pack.operands)==2,
                        where+' exposed by '+pack.name)
                flag=owner(pack.operands[0])
                require(flag is not None and flag.name=='hw.constant' and
                        ir.IntegerAttr(flag.attributes['value']).value==0,where+' not statically invalid')
                sinks.update(trace(pack.result,names,layouts,where))
            require(sinks,where+' unreachable')
            widths={layouts[name]['payload']['valid_bit'] for name in sinks}
            require(len(widths)==1,where+' width mismatch')
            targets.append((op,widths.pop(),sorted(sinks)))
        proofs=[]
        for op,width,sinks in targets:
            proofs.append(dict(type=str(op.result.type),width=width,outputs=sinks))
            with ir.InsertionPoint(op):
                bits=ir.IntegerType.get_signless(width)
                v=hw.ConstantOp(ir.IntegerAttr.get(bits,-1 if ones else 0)).result
                if v.type!=op.result.type:
                    cast=ir.Operation.create('hw.bitcast',results=[op.result.type],operands=[v])
                    v=cast.result
            op.result.replace_all_uses_with(v)
            op.erase()
        require(module.operation.verify(),'invalid bundle specialization')
        return (str(module) if targets else source),proofs
