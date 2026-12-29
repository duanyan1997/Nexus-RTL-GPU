"""Exact defined-bit comparison under compiler-derived Nexus validity layouts."""
import re

def decode(raw,width):
    mask=(1<<width)-1
    if type(raw) is int:
        if not 0<=raw<=mask:raise ValueError('value outside physical width')
        return raw,mask
    if raw is None:return 0,0
    if not isinstance(raw,str) or len(raw)!=width or not re.fullmatch('[01xXzZ]+',raw):raise ValueError('malformed physical bit pattern')
    value=known=0
    for bit in raw:
        value<<=1;known<<=1
        if bit in '01':known|=1;value|=int(bit)
    return value,known

def _mask(layout,value,known):
    kind=layout['kind'];width=layout['width']
    if kind=='bits':return (1<<width)-1
    if kind=='maybe':
        bit=1<<layout['valid_bit']
        if not known&bit:raise ValueError('unknown Maybe valid bit')
        return bit|(_mask(layout['payload'],value,known) if value&bit else 0)
    if kind=='struct':
        result=0
        for field in layout['fields']:
            offset=field['offset'];result|=_mask(field['layout'],value>>offset,known>>offset)<<offset
        return result
    if kind=='vec':
        result=0
        for offset in layout['element_offsets']:result|=_mask(layout['element'],value>>offset,known>>offset)<<offset
        return result
    raise ValueError('unknown compiler-derived layout kind: '+str(kind))

def validate_row(row,layouts):
    if not layouts or not isinstance(row,dict) or set(row)!=set(layouts):raise ValueError('complete physical fields required')
    decoded={n:decode(row[n],layout['width']) for n,layout in layouts.items()};masks={}
    for name,layout in layouts.items():
        value,known=decoded[name]
        if layout['kind']=='event':
            valid=layout['valid_port']
            if valid not in layouts or layouts[valid]['kind']!='bits' or layouts[valid]['width']!=1:raise ValueError('invalid Event validity lane')
            flag,flag_known=decoded[valid]
            if flag_known!=1:raise ValueError('unknown Event valid bit')
            mask=_mask(layout['payload'],value,known) if flag else 0
        else:mask=_mask(layout,value,known)
        if known&mask!=mask:raise ValueError('unknown defined bits: '+name)
        masks[name]=mask
    return decoded,masks

def compare_rows(actual,expected,layouts):
    if not actual or len(actual)!=len(expected):raise ValueError('empty or unequal trace')
    differences=[]
    for cycle,(a,e) in enumerate(zip(actual,expected)):
        av,am=validate_row(a,layouts);ev,em=validate_row(e,layouts)
        for name in layouts:
            mask=am[name]&em[name]
            if (av[name][0]^ev[name][0])&mask:
                differences.append(dict(cycle=cycle,port=name,actual=a[name],expected=e[name],mask=mask))
    return differences
