"""Specialize only proven valid-domain signed i1 division and remainder at the CIRCT boundary."""

from nexus._mlir import ir
from nexus._mlir.dialects import hw, toir

def require(ok,detail):
    if not ok:
        raise ValueError(detail)

def owner(value):
    return getattr(value.owner,'operation',None)

def predicate(valid,a,b,where):
    # Truth vectors in order 00,01,10,11. Reject new forms until independently checked.
    values={a:0b1100,b:0b1010}
    def visit(v,depth):
        if v in values:
            return values[v]
        op=owner(v)
        require(depth<=8 and op is not None and str(v.type)=='i1',where+' unknown guard')
        if op.name=='hw.constant':
            result=15 if ir.IntegerAttr(op.attributes['value']).value else 0
        else:
            require(op.name in ('comb.and','comb.xor') and len(op.operands)==2,where+' guard operator')
            l,r=[visit(x,depth+1) for x in op.operands]
            result=(l & r) if op.name=='comb.and' else (l ^ r)
        values[v]=result
        return result
    require(visit(valid,0)==0b0010,where+' wrong valid domain')

def prove(op,case):
    module=op.parent
    where=f'{case["top"]} {op.name} {op.result}'
    require(module.name=='hw.module' and module.attributes['sym_name'].value==case['top'],where+' outside root')
    a,b=op.operands
    args=list(module.regions[0].blocks[0].arguments)
    require(a!=b and a in args and b in args,where+' expected independent input operands')
    uses=list(op.result.uses)
    require(uses,where+' no users')
    for u in uses:
        mux=u.owner.operation
        require(mux.name=='comb.mux' and u.operand_number==1,where+' unprotected use')
        valid,_,invalid=mux.operands
        x=owner(invalid)
        require(x is not None and x.name=='sv.constantX',where+' missing X arm')
        predicate(valid,a,b,where)
        sinks=list(mux.result.uses)
        require(sinks,where+' missing pack')
        for s in sinks:
            pack=s.owner.operation
            require(pack.name=='hw.struct_create' and s.operand_number==1 and len(pack.operands)==2
                    and pack.operands[0]==valid,where+' broken validity')
            require([(k,str(t)) for k,t in hw.StructType(pack.result.type).get_fields()]==
                    [('valid','i1'),('data','i1')],where+' layout')
    return where

def rewrite(source,case):
    """Must precede resolve_invalid, which independently checks paths to typed outputs."""
    with ir.Context() as context,ir.Location.unknown():
        toir.register_dialect(context)
        module=ir.Module.parse(source,context=context)
        require(module.operation.verify(),'invalid input CIRCT')
        stack=[module.operation]
        targets=[]
        while stack:
            op=stack.pop()
            if op.name in ('comb.divs','comb.mods') and str(op.result.type)=='i1':
                targets.append(op)
            stack.extend(x.operation for region in op.regions for block in region.blocks for x in block.operations)
        proofs=[prove(op,case) for op in targets]
        for op in targets:
            # For a=0,b=-1 both defined results are zero. Do not touch valid or the false arm.
            with ir.InsertionPoint(op):
                zero=hw.ConstantOp(ir.IntegerAttr.get(op.result.type,0)).result
            op.result.replace_all_uses_with(zero)
            op.erase()
        require(module.operation.verify(),'invalid specialized CIRCT')
        return (str(module) if targets else source),proofs
