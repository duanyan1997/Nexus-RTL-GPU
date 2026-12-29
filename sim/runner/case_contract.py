"""Validate portable GEM design and stimulus requests."""
import json
from pathlib import Path,PurePosixPath
import re

NAME=re.compile(r'[A-Za-z_]\w*',re.ASCII)
RESERVED={'clk','__gem_observe_clk','__gem_observe_q'}
def cut_map_timeout(data):
    value=data.get('cut_map_timeout_seconds',180)
    if type(value) is not int or value<=0:raise ValueError('positive integer cut_map_timeout_seconds required')
    return value

def reference_run_timeout(data, default=60):
    value=data.get('reference_run_timeout_seconds',default)
    if type(value) is not int or value<=0:raise ValueError('positive integer reference_run_timeout_seconds required')
    return value

def relative_file(name):
    if not isinstance(name,str) or not name or '\\' in name or ':' in name:raise ValueError('files must use portable relative paths')
    p=PurePosixPath(name)
    if p.is_absolute() or '..' in p.parts or p.as_posix()!=name:raise ValueError('file path escapes or is not normalized: '+name)
    return name

def validate_case(data):
    cut_map_timeout(data)
    reference_run_timeout(data)
    if set(data)&{'output_layouts','masks','output_masks','defined_masks'}:raise ValueError('validity layouts/masks must be compiler-derived')
    if type(data.get('schema')) is not int or data['schema']!=1:raise ValueError('case schema must be 1')
    if not isinstance(data.get('entry'),str) or not NAME.fullmatch(data['entry']):raise ValueError('invalid source entry')
    for direction in ('inputs','outputs'):
        ports=data.get(direction)
        if not isinstance(ports,dict) or not ports:raise ValueError('nonempty '+direction+' required')
        for n,w in ports.items():
            if not isinstance(n,str) or not NAME.fullmatch(n) or n in RESERVED or type(w) is not int or w<=0:
                raise ValueError('invalid/reserved port or width: '+str(n))
    if data['inputs'].get('reset')!=1 or set(data['inputs'])&set(data['outputs']):raise ValueError('reset or conflicting port contract')
    if data.get('observation')!='POST_EDGE_SETTLED':raise ValueError('explicit POST_EDGE_SETTLED observation required')
    frames=data.get('frames');expected=data.get('expected');target=data.get('target_cycles')
    if not isinstance(frames,list) or not frames or not isinstance(expected,list) or len(frames)!=len(expected):raise ValueError('complete equal-length input/expected traces required')
    if type(target) is not int or target<=0 or len(frames)<target+2:raise ValueError('positive target and two explicit drain frames required')
    typed=data.get('expectation_format')=='typed_bits_v1'
    traces=[(frames,data['inputs']),(expected,data['outputs'])]
    if 'expected_pre' in data:
        if not isinstance(data['expected_pre'],list) or len(data['expected_pre'])!=len(frames):raise ValueError('complete pre-edge trace required')
        traces.append((data['expected_pre'],data['outputs']))
    if type(data.get('reset_warmup',False)) is not bool or (data.get('reset_warmup') and frames[0].get('reset')!=1):raise ValueError('reset warmup requires initial reset=1')
    for rows,ports in traces:
        for row in rows:
            if not isinstance(row,dict) or set(row)!=set(ports):raise ValueError('trace must specify every physical port')
            for n,v in row.items():
                if type(v) is int and 0<=v<1<<ports[n]:continue
                if ports is data['outputs'] and typed and (v is None or (isinstance(v,str) and len(v)==ports[n] and re.fullmatch('[01xXzZ]+',v))):continue
                raise ValueError('trace has unknown, negative or out-of-width bits')
    registered=data.get('registered_outputs',[])
    if not isinstance(registered,list) or any(n not in data['outputs'] for n in registered) or len(set(registered))!=len(registered):raise ValueError('invalid registered output requirement')
    result=dict(data);result.update(profile='user',top=data['entry'],registered_outputs=registered)
    return result

def load_manifest(path):
    path=Path(path).resolve();data=json.loads(path.read_text(encoding='utf-8'))
    result=validate_case(data);source=relative_file(data.get('source'))
    files=data.get('files')
    if not isinstance(files,list) or not files or len(set(files))!=len(files) or source not in files:raise ValueError('explicit unique files must include source')
    bundle=[];base=path.parent
    for name in files:
        relative_file(name);p=base/name;resolved=p.resolve()
        if not resolved.is_relative_to(base) or not p.is_file() or p.is_symlink():raise ValueError('missing/escaping/symlink source resource: '+name)
        bundle.append((p,name))
    return result,bundle


CLAIM='SOURCE_RTL_EQUIVALENCE_NOT_INDEPENDENT_NEXUS_SEMANTICS'


def validate_stimulus(data):
    required={'schema','source','entry','files','stimulus_source','stimulus_entry','target_cycles'}
    optional={'reset_warmup','cut_map_timeout_seconds','reference_run_timeout_seconds','registered_outputs'}
    if not isinstance(data,dict) or not required<=set(data) or set(data)-required-optional:
        raise ValueError('stimulus request fields differ; ports/masks/expected are compiler-derived')
    if type(data['schema']) is not int or data['schema']!=1:raise ValueError('stimulus schema must be 1')
    for key in ['entry','stimulus_entry']:
        if not isinstance(data[key],str) or not NAME.fullmatch(data[key]):raise ValueError('invalid stimulus/design entry')
    for key in ['source','stimulus_source']:relative_file(data[key])
    files=data['files']
    if (not isinstance(files,list) or not files or not all(isinstance(n,str) for n in files)
        or len(files)!=len(set(files)) or not {data['source'],data['stimulus_source']}<=set(files)):
        raise ValueError('explicit unique files must include source and stimulus')
    for name in files:relative_file(name)
    if type(data['target_cycles']) is not int or data['target_cycles']<=0:raise ValueError('positive target_cycles required')
    if type(data.get('reset_warmup',True)) is not bool:raise ValueError('reset_warmup must be bool')
    registered=data.get('registered_outputs',[])
    if (not isinstance(registered,list) or not all(isinstance(n,str) and NAME.fullmatch(n) for n in registered)
        or len(registered)!=len(set(registered))):raise ValueError('invalid registered output names')
    cut_map_timeout(data)
    reference_run_timeout(data)
    return dict(**data,profile='stimulus') if 'reset_warmup' in data else dict(**data,profile='stimulus',reset_warmup=True)


def load_stimulus(path):
    path=Path(path).resolve();data=validate_stimulus(json.loads(path.read_text(encoding='utf-8')))
    files=[]
    for name in data['files']:
        p=path.parent/name
        if p.is_symlink() or not p.is_file() or not p.resolve().is_relative_to(path.parent):
            raise ValueError('missing/escaping/symlink stimulus resource: '+name)
        files.append((p,name))
    return data,files
