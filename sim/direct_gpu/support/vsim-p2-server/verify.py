"""Strict receipt, waveform and phase checks."""
import hashlib, tarfile
from pathlib import Path
from observable_bits import validate_row

def sha(data):
    return hashlib.sha256(data).hexdigest()

def archive(stream):
    result={}
    with tarfile.open(fileobj=stream,mode='r:gz') as t:
        for m in t:
            if m.isdir():
                continue
            assert m.isfile() and not m.name.startswith('/') and '..' not in Path(m.name).parts and m.name not in result
            result[m.name]=t.extractfile(m).read()
    return result

def manifest(data,content,prefix=''):
    names=set()
    for line in content.decode().splitlines():
        digest,key=line.split('  ',1)
        key=key.removeprefix('./')
        assert key not in names and sha(data[prefix+key])==digest,key
        names.add(key)
    return names

def vcd(raw,c,tr):
    widths={'clk':1,**c['inputs'],**c['outputs']}
    assert len(widths)==len(c['inputs'])+len(c['outputs'])+1
    lines=iter(raw.decode('ascii').splitlines())
    assert next(lines)=='$timescale 1ns $end'
    assert next(lines)=='$scope module top $end'
    ids={}
    while True:
        line=next(lines)
        if line=='$upscope $end':
            break
        prefix,ty,w,key,n,end=line.split()
        assert (prefix,ty,end)==('$var','wire','$end') and key not in ids and int(w)==widths[n]
        ids[key]=n
    assert len(ids)==len(widths) and set(ids.values())==set(widths) and next(lines)=='$enddefinitions $end'
    def block(t,expected):
        assert next(lines)=='#'+str(t),('wave time',t)
        values={}
        for _ in expected:
            line=next(lines)
            if line.startswith('b'):
                bits,sym=line[1:].split()
            else:
                bits,sym=line[0],line[1:]
            name=ids[sym]
            assert name not in values and len(bits)==widths[name] and set(bits)<={'0','1'}
            values[name]=int(bits,2)
        assert values==expected,('wave content',t)
    block(0,{'clk':0,**c['frames'][0]})
    block(1,{'clk':1})
    block(2,{'clk':0})
    for j,f in enumerate(c['frames']):
        block(10*j+10,{'clk':0,**f})
        block(10*j+12,tr['before'][j])
        block(10*j+15,{'clk':1})
        block(10*j+17,tr['after'][j])
    block(10*(len(c['frames'])+1),{'clk':0})
    assert next(lines,None) is None

def phases(case,tr):
    layouts=case['output_layouts']
    counts=[]
    for phase,ref in [('before','expected_pre'),('after','expected')]:
        assert len(tr[phase])==len(case[ref])==len(case['frames'])>0
        total=0
        for i,(actual,expected) in enumerate(zip(tr[phase],case[ref],strict=True)):
            assert set(actual)==set(layouts)
            decoded,masks=validate_row(expected,layouts)
            for k,m in masks.items():
                assert type(actual[k]) is int and 0<=actual[k]<1<<layouts[k]['width']
                assert ((actual[k]^decoded[k][0])&m)==0,(phase,i,k)
                total+=m.bit_count()
        assert total>0
        counts.append(total)
    return counts
