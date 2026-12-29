"""Exact Boolean guard check for signed division with direct or XOR-masked inputs."""
from itertools import product
from nexus._mlir import ir
from .signed_unit import require,owner

def check_domain(valid,op,w):
    require(2<=w<=64,'UNPROVED_SIGNED_WIDTH')
    full=(1<<w)-1
    sign=1<<(w-1)
    args=list(op.parent.regions[0].blocks[0].arguments)

    def literal(value):
        c=owner(value)
        require(c is not None and c.name=='hw.constant' and str(value.type)==f'i{w}',
                'unsupported arithmetic constant')
        return ir.IntegerAttr(c.attributes['value']).value & full

    def base(v):
        require(str(v.type)==f'i{w}','arithmetic type')
        if v in args:
            return v,0
        x=owner(v)
        require(x is not None and x.name=='comb.xor' and len(x.operands)==2 and x.operands[0] in args,
                'unsupported arithmetic operand')
        return x.operands[0],literal(x.operands[1])

    (a,x),(b,y)=map(base,op.operands)
    require(a!=b,'dependent arithmetic operands')
    points=[{sign^x},{y,full^y}]
    cache={}
    def visit(v,depth):
        if v in cache:
            return cache[v]
        n=owner(v)
        require(depth<10 and n is not None and str(v.type)=='i1','unsupported guard')
        if n.name=='comb.icmp':
            pred=ir.IntegerAttr(n.attributes['predicate']).value
            arg,mask=base(n.operands[0])
            require(pred in (0,1) and arg in (a,b),'unsupported arithmetic comparison')
            i=int(arg==b)
            c=literal(n.operands[1])^mask
            points[i].add(c)
            require(len(points[i])<=16,'guard partition bound')
            fn=lambda row:(row[i]==c)^bool(pred)
        elif n.name=='hw.constant':
            value=bool(ir.IntegerAttr(n.attributes['value']).value)
            fn=lambda row:value
        else:
            gates={'comb.and':bool.__and__,'comb.or':bool.__or__,'comb.xor':bool.__xor__}
            require(n.name in gates and len(n.operands)==2,'unsupported arithmetic gate')
            left,right=(visit(t,depth+1) for t in n.operands)
            fn=lambda row:gates[n.name](left(row),right(row))
        cache[v]=fn
        return fn

    guard=visit(valid,0)
    for group in points:
        # Each comparison has constant truth on the complement of its singleton.
        other=next((i for i in range(len(group)+1) if i not in group),None)
        if other is not None and other<=full:
            group.add(other)
    for lhs,rhs in product(*points):
        dividend,divisor=lhs^x,rhs^y
        safe=divisor!=0 and not (dividend==sign and divisor==full)
        require(guard((lhs,rhs))==safe,'wrong arithmetic domain')
    return len(points[0])*len(points[1])
