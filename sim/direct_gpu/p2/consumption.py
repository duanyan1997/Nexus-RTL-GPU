"""Prove combinational non-observation of an unpacked partial arithmetic result."""
from nexus._mlir import ir
from nexus._mlir.dialects import comb,hw,toir
from .signed_unit import owner,require

def check_domain(valid,op,width):
    """Build the guard from the source SSA. Evaluate all inputs before using it as a safety guard."""
    a,b=op.operands
    args=list(op.parent.regions[0].blocks[0].arguments)
    require(a in args and b in args and a!=b,'domain needs two distinct input arguments')
    n=1<<width
    cache={}
    def expr(v,depth=0):
        if v in cache:
            return cache[v]
        node=owner(v)
        require(node is not None and depth<10 and str(v.type)=='i1','unsupported guard')
        if node.name=='comb.icmp':
            pred=ir.IntegerAttr(node.attributes['predicate']).value
            lhs,rhs=node.operands
            c=owner(rhs)
            require(pred in (0,1) and lhs in (a,b) and c is not None and c.name=='hw.constant',
                    'unsupported arithmetic comparison')
            constant=ir.IntegerAttr(c.attributes['value']).value % n
            index=int(lhs==b)
            test=lambda pair:(pair[index]==constant) ^ bool(pred)
        elif node.name=='hw.constant':
            flag=bool(ir.IntegerAttr(node.attributes['value']).value)
            test=lambda pair:flag
        else:
            require(node.name in ('comb.and','comb.xor','comb.or') and len(node.operands)==2,'unsupported arithmetic gate')
            l,r=[expr(x,depth+1) for x in node.operands]
            fn={'comb.and':bool.__and__,'comb.or':bool.__or__,'comb.xor':bool.__xor__}[node.name]
            test=lambda pair:fn(l(pair),r(pair))
        cache[v]=test
        return test
    test=expr(valid)
    for i in range(n):
        for j in range(n):
            require(test((i,j))==(j!=0 and (i,j)!=(n//2,n-1)),'wrong arithmetic domain')
    return n*n

def check_paths(mux,case):
    """Overapproximate all control leaves as independent, shared by SSA value."""
    outputs=list(hw.ModuleType(mux.parent.attributes['module_type'].value).output_names)
    layouts=case['output_layouts']
    require(set(outputs)==set(layouts) and len(outputs)==len(layouts),'output schema')
    targets=[]
    visits=0
    def visit(value,path):
        nonlocal visits
        visits+=1
        require(len(path)<=32 and visits<=256,'path bound')
        uses=list(value.uses)
        require(uses,'unused partial data')
        for use in uses:
            node,pos=use.owner.operation,use.operand_number
            if node.name=='comb.mux' and pos in (1,2):
                visit(node.result,path+[(node.operands[0],pos==1)])
            elif node.name=='seq.compreg' and pos==0:
                targets.append(('state write',path))
            elif node.name=='hw.output':
                name=outputs[pos]
                event=layouts[name]
                require(event['kind']=='event' and event['valid_port']==name+'_valid'
                        and name+'_valid' in outputs and event['payload']['kind']=='bits' and
                        event['width']==event['payload']['width']==ir.IntegerType(value.type).width,
                        'untyped output')
                ctrl=layouts[name+'_valid']
                require(ctrl['kind']=='bits' and ctrl['width']==1 and ctrl['source_type']=='Event.valid','event control')
                enable=node.operands[outputs.index(name+'_valid')]
                targets.append(('valid output '+name,path+[(enable,True)]))
            else:
                raise ValueError('unprotected partial data use '+node.name)
    visit(mux.result,[(mux.operands[0],False)])
    require(any(tag.startswith('valid output') for tag,_ in targets),'no visible sink')
    leaves={}
    cached={}
    def expression(v,depth=0):
        if v in cached:
            return cached[v]
        require(depth<=32 and str(v.type)=='i1','control bound')
        node=owner(v)
        if node is not None and node.name in ('comb.and','comb.or','comb.xor'):
            parts=[expression(x,depth+1) for x in node.operands]
            combine={'comb.and':int.__and__,'comb.or':int.__or__,'comb.xor':int.__xor__}[node.name]
            def fn(bits):
                value=parts[0](bits)
                for part in parts[1:]:
                    value=combine(value,part(bits))
                return value
        elif node is not None and node.name=='hw.constant':
            constant=int(bool(ir.IntegerAttr(node.attributes['value']).value))
            fn=lambda bits:constant
        else:
            i=leaves.setdefault(v,len(leaves))
            require(i<12,'control leaf bound')
            fn=lambda bits:(bits>>i)&1
        cached[v]=fn
        return fn
    paths=[(tag,[(expression(v),want) for v,want in path]) for tag,path in targets]
    for tag,terms in paths:
        for bits in range(1<<len(leaves)):
            require(not all(f(bits)==want for f,want in terms),'invalid data reaches '+tag)
    return dict(sinks=[tag for tag,_ in paths],control_assignments=1<<len(leaves))

def rewrite(source,case,ones=False):
    with ir.Context() as context,ir.Location.unknown():
        toir.register_dialect(context)
        module=ir.Module.parse(source,context=context)
        require(module.operation.verify(),'invalid consumed source')
        stack=[module.operation]
        pairs=[]
        while stack:
            x=stack.pop()
            stack.extend(child.operation for region in x.regions for block in region.blocks for child in block.operations)
            if x.name!='sv.constantX':
                continue
            refs=list(x.result.uses)
            require(len(refs)==1,'shared or unused X')
            mux=refs[0].owner.operation
            require(mux.name=='comb.mux' and refs[0].operand_number==2,'unprotected X')
            op=owner(mux.operands[1])
            require(op is not None and op.name in ('comb.mods','comb.divs') and
                    mux.parent.name=='hw.module' and mux.parent.attributes['sym_name'].value==case['top'],
                    'unrecognized arithmetic root')
            require(len(list(op.result.uses))==1,'shared partial operation')
            width=ir.IntegerType(op.result.type).width
            require(2<=width<=8,'arithmetic width bound')
            proof=dict(pairs=check_domain(mux.operands[0],op,width),op=op.name,width=width)
            proof.update(check_paths(mux,case))
            pairs.append((x,mux,op,proof))
        require(pairs,'no partial operation')
        for x,mux,op,_ in pairs:
            with ir.InsertionPoint(op):
                b=op.operands[1]
                one=hw.ConstantOp(ir.IntegerAttr.get(b.type,1)).result
                op.operands[1]=comb.MuxOp(mux.operands[0],b,one,results=[b.type]).result
            with ir.InsertionPoint(x):
                fill=hw.ConstantOp(ir.IntegerAttr.get(x.result.type,-1 if ones else 0)).result
            x.result.replace_all_uses_with(fill)
            x.erase()
        require(module.operation.verify(),'invalid protected source')
        return str(module),[p for _,_,_,p in pairs]
