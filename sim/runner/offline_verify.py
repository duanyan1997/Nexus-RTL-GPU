"""Executed from the extracted archive, loading its own frozen checker helpers."""
import json
from pathlib import Path
import sys
from io_contract import vcd_samples,compare

W=Path(__file__).resolve().parent;job=sys.argv[1]
from reference_tool import verify_frozen_reference
verify_frozen_reference(W)
case=json.loads((W/'case.json').read_text());layouts=case['output_layouts']
if case.get('profile')=='stimulus':
    from source_reference import verify_captured_reference
    verify_captured_reference(W,case)
if case.get('typed_trace_version')!=1:raise ValueError('unsupported typed trace version')
rows=vcd_samples(W/'runs'/f'{job}-0/observed.vcd',case['outputs'],case['target_cycles'],phase=case['gpu_sample_phase'],layouts=layouts)
if compare(rows,case['expected'][:case['target_cycles']],case['outputs'],layouts=layouts):raise ValueError('offline GPU semantic difference')
result=dict(cycles=len(rows),job=job,typed_trace_version=1,validation_claim=case.get('validation_claim','PROVIDED_EXPECTED_TRACE'))
if 'expected_pre' in case:
    before=vcd_samples(W/'runs'/f'{job}-0/observed.vcd',case['outputs'],case['target_cycles'],phase=case['pre_sample_phase'],layouts=layouts)
    if compare(before,case['expected_pre'][:case['target_cycles']],case['outputs'],layouts=layouts):raise ValueError('offline pre-edge GPU difference')
    result['pre_cycles']=len(before)
print(json.dumps(result))
