"""Current Nexus profile emit. This runs only inside the verified server image."""
import hashlib
import json
from pathlib import Path
import random
import runpy
import re
from runtime_policy import runtime_fingerprint
from reference_tool import integer_division_requirements
guard=runpy.run_path('/study/verify_runtime.py')
import nexus

@nexus.module
async def state_stream(enable:nexus.In[nexus.Stream[nexus.Bool]],value:nexus.In[nexus.Stream[nexus.U[8]]],
                       *,count_out:nexus.Out[nexus.Stream[nexus.U[8]]],lookahead:nexus.Out[nexus.Stream[nexus.U[8]]])->None:
    count:nexus.U[8]=0
    count_out.drive(nexus.live(count))
    lookahead.drive(nexus.live(count)+value)
    while True:
        if enable.observe():count=count+value.observe()
        await nexus.cycle()

W=Path('/study')
profile=json.loads((W/'request.json').read_text())['profile'] if (W/'request.json').exists() else 'state_stream'
if profile=='state_stream':
    declaration=state_stream
    rng=random.Random(20261114)
    frames=[dict(reset=1,enable=0,value=0) for _ in range(4)]
    frames += [dict(reset=int(c in (97,198)),enable=int(c%5!=0),value=rng.randrange(256)) for c in range(252)]
    frames += [dict(reset=0,enable=0,value=0) for _ in range(2)]
    count=0;expected=[]
    for f in frames:
        count=0 if f['reset'] else (count+(f['value'] if f['enable'] else 0))&255
        expected.append(dict(count_out=count,lookahead=(count+f['value'])&255))
    case=dict(profile='state_stream',top='state_stream',inputs=dict(reset=1,enable=1,value=8),
              outputs=dict(count_out=8,lookahead=8),frames=frames,expected=expected,target_cycles=256,
              registered_outputs=['count_out'],observation='POST_EDGE_SETTLED',scope='current process/state/live Stream/enable/reset/8-bit overflow')
elif profile=='user':
    from case_contract import validate_case,relative_file
    from design_files import load_design
    case=validate_case(json.loads((W/'user-case.json').read_text()))
    module=load_design(W/'user',relative_file(case['source']))
    declaration=getattr(module,case['entry'])
elif profile=='stimulus':
    from case_contract import validate_stimulus
    from stimulus_adapter import derive_case
    from design_files import load_design
    request=validate_stimulus(json.loads((W/'user-stimulus.json').read_text()))
    module=load_design(W/'user',request['source'])
    declaration=getattr(module,request['entry'])
    stimulus_module=load_design(W/'user',request['stimulus_source'])
    generator=getattr(stimulus_module,request['stimulus_entry'])
    if not callable(generator):raise ValueError('stimulus entry must be a callable')
    case,choices=derive_case(declaration,generator(),request)
    (W/'input-concretization.json').write_text(json.dumps(dict(authority='actual Nexus declarations and codec; logical port names',choices=choices),indent=2))
else:
    import feature_probe
    from feature_models import case as feature_case
    case=feature_case(profile);declaration=getattr(feature_probe,profile)
r=nexus.build(declaration)
case['top']=r.program.root
from ports import output_layouts
layouts=output_layouts(declaration)
if {n:layout['width'] for n,layout in layouts.items()}!=case['outputs']:
    raise ValueError('actual Nexus type/physical output contract differs')
case['output_layouts']=layouts
case['typed_trace_version']=1
case['trace_radix']=2
from observable_bits import validate_row
for row in case.get('expected',[]):validate_row(row,layouts)
for row in case.get('expected_pre',[]):validate_row(row,layouts)
if 'expected_pre' in case:case['pre_sample_phase']=12
(W/'port-layouts.json').write_text(json.dumps(layouts,indent=2))
from nexus._mlir.dialects import hw
root_ops=[op for op in r.circt.body.operations if op.operation.name=='hw.module' and op.sym_name.value==case['top']]
if len(root_ops)!=1:raise ValueError('unique compiled root required')
mt=hw.ModuleType(root_ops[0].module_type.value)
(W/'source-port-order.json').write_text(json.dumps(dict(input=list(mt.input_names),output=list(mt.output_names)),indent=2))
raw=r.verilog
images=[]
from nexus.backend import verilog as verilog_backend
clock_gate=getattr(verilog_backend,'CLOCK_GATE_MODULE',None)
uses_clock_gate=clock_gate is not None and bool(re.search(r'(?m)^\s*'+re.escape(clock_gate)+r'\s+\w+\s*\(',raw))
if profile!='state_stream' or uses_clock_gate:
    from design_files import relocate
    (W/'synthesis.sv').write_text(raw)
    raw,images=relocate(verilog_backend.VerilogBackend().emit(r.circt,simulation=True),W)
if uses_clock_gate and verilog_backend.CLOCK_GATE_SIMULATION_MODEL.strip() not in raw:
    raise ValueError('Nexus clock gate simulation model is missing or changed')
from io_contract import free_name
case['observed_top']=free_name(set(re.findall(r'^\s*module\s+(\w+)',raw,re.M)),'gem_observed_top')
case['gpu_sample_phase']=17
case['observation_probe']='REGISTERED_OUTPUT_SNAPSHOT after real edge +2ns'
for n,data in [('raw.sv',raw),('source.toir',str(r.toir)),('source.circt',str(r.circt))]:
    if (W/n).exists():raise FileExistsError('refusing existing emit '+n)
    (W/n).write_text(data,encoding='utf-8',newline='\n')
(W/'memory-images.json').write_text(json.dumps(images,indent=2))
(W/'case.json').write_text(json.dumps(case,indent=2))
policy=json.loads((W/'nexus-runtime.json').read_text())
loaded=guard['check_loaded']('/workspace',policy['native_sha256'],Path('/proc/self/maps').read_text(),require_all=True)
(W/'emit.json').write_text(json.dumps(dict(**runtime_fingerprint(W),source_sha256=policy['source_sha256'],
    native_sha256=policy['native_sha256'],loaded_native_sha256=loaded,nexus_python=nexus.__file__,
    clock_gate_module=clock_gate if uses_clock_gate else None,
    reference_requirements=integer_division_requirements(r.circt),
    sv_sha256=hashlib.sha256((W/'raw.sv').read_bytes()).hexdigest(),
    profile_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()),indent=2))
print('CURRENT-EMIT-PREPARED-NOT-GPU-PASS',flush=True)
