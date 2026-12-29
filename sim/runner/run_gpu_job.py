"""Allocated GPU correctness job. Neither this module nor CUDA is run by the client."""
import json
import os
from pathlib import Path
import subprocess
import sys
from io_contract import compare,vcd_samples,observation_top,baseline_ports
from server_workflow import sha,atomic
from runtime_policy import runtime_fingerprint,check_runtime_identity

execution=None
W=Path(__file__).resolve().parent
if len(sys.argv)>1:
    from prepared_gpu import execution_inputs
    W,execution=execution_inputs(sys.argv[1:])
job=os.environ['SLURM_JOB_ID'];R=W/'runs'/f"{job}-{os.environ.get('SLURM_RESTART_COUNT') or '0'}"
R.mkdir(parents=True,exist_ok=False)
atomic(R/'allocation.json',{k:os.environ.get(k) for k in ('SLURM_JOB_ID','SLURM_JOB_GPUS','SLURM_STEP_GPUS',
    'CUDA_VISIBLE_DEVICES','CUDA_DEVICE_ORDER','GPU_DEVICE_ORDINAL','LD_LIBRARY_PATH')})
p=json.loads((W/'prepared.json').read_text());case=json.loads((W/'case.json').read_text())
identity=runtime_fingerprint(W)
check_runtime_identity(W,p['runtime_policy_sha256'],json.loads((W/'emit.json').read_text()),identity)
for n,h in p['files'].items():
    if sha(W/n)!=h:raise ValueError('frozen input drift: '+n)
tools=p['tools'] if execution is None else execution['tools']
for n,t in tools.items():
    if sha(Path(t['path']))!=t['sha256']:raise ValueError('tool drift: '+n)
device=json.loads(subprocess.check_output([tools['device_info']['path']],text=True));atomic(R/'device.json',device)
results={}
for mode,observed in [('base',False),('observed',True)]:
    cmd=[tools['cuda_test']['path'],str(W/f'{mode}.gv'),str(W/f'{mode}.gemparts'),str(W/f'{mode}.vcd'),
         str(R/f'{mode}.vcd'),str(2*device['sms']),'--top-module',observation_top(case) if observed else case['top'],
         '--input-vcd-scope','tb','--output-vcd-scope','tb','--check-with-cpu']
    with (R/f'{mode}.log').open('w') as f:subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,check=True,timeout=180)
    if 'MISSING_PI' in (R/f'{mode}.log').read_text():raise ValueError('missing GPU input')
    if not observed and json.loads((W/'baseline-capability.json').read_text())['status']=='NO_STATE_NO_CLOCK_DIAGNOSTIC':
        if case.get('registered_outputs'):raise ValueError('cannot waive registered output baseline')
        results[mode]=dict(status='NO_STATE_NO_CLOCK_DIAGNOSTIC',cycles=0,differences=None,compared_bits=0,
            unverified_ports=list(case['outputs']),omitted_ports=baseline_ports(case,(R/f'{mode}.log').read_text())[1],
            vcd_sha256=sha(R/f'{mode}.vcd'),reason='stock scheduler has no inferred source clock; full observed output required')
        continue
    ports,omitted=(case['outputs'],[]) if observed else baseline_ports(case,(R/f'{mode}.log').read_text())
    phase=case.get('gpu_sample_phase',15) if observed else 15
    layouts={n:case['output_layouts'][n] for n in ports} if case.get('typed_trace_version')==1 else None
    rows=vcd_samples(R/f'{mode}.vcd',ports,case['target_cycles'],phase=phase,layouts=layouts) if ports else []
    expected=[{n:r[n] for n in ports} for r in case['expected'][:case['target_cycles']]]
    diffs=compare(rows,expected,ports,layouts=layouts) if ports else []
    defined_bits=None
    if ports and layouts:
        from observable_bits import validate_row
        defined_bits=sum(sum(mask.bit_count() for mask in validate_row(row,layouts)[1].values()) for row in expected)
    results[mode]=dict(status='FULL_OUTPUT_CHECK' if not omitted else 'PARTIAL_BASELINE_DIAGNOSTIC_ONLY',
                       omitted_ports=omitted,compared_bits=sum(ports.values()),sample_phase=phase,
                       cycles=len(rows),differences=len(diffs) if ports else None,first_differences=diffs[:12],
                       defined_bits_compared=defined_bits,
                       vcd_sha256=sha(R/f'{mode}.vcd'))
    if observed and diffs:raise ValueError('observed GPU differs: '+str(diffs[:3]))
    if observed and 'expected_pre' in case:
        before=vcd_samples(R/f'{mode}.vcd',ports,case['target_cycles'],phase=case['pre_sample_phase'],layouts=layouts)
        pre_diffs=compare(before,case['expected_pre'][:case['target_cycles']],ports,layouts=layouts)
        results[mode].update(pre_cycles=len(before),pre_differences=len(pre_diffs),pre_sample_phase=case['pre_sample_phase'])
        if pre_diffs:raise ValueError('observed pre-edge GPU differs: '+str(pre_diffs[:3]))
    if not observed and any(d['port'] in case.get('registered_outputs',['count_out']) for d in diffs):
        raise ValueError('baseline registered output differs; not only a sampling issue')
result=dict(status='GPU_PASS',job=job,**identity,profile=case['profile'],
    validation_claim=case.get('validation_claim','PROVIDED_EXPECTED_TRACE'),
    observation='POST_EDGE_SETTLED via registered output snapshot at real-edge+2ns',
    outputs=case['outputs'],target_cycles=case['target_cycles'],modes=results,
    auxiliary_output='__gem_observe_q is instrumentation, not a Nexus source port')
if execution is not None:
    result['prepared_execution']=execution
atomic(R/'GPU-PASS.json',result);print(json.dumps(result),flush=True)
