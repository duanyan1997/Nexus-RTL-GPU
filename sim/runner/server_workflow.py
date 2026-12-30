"""Server-only current-source workflow. GPU work is launched solely by Slurm."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import time
from time import monotonic_ns
import traceback
from artifacts import digest as sha
from command_process import atomic as write_json_atomic, run_checked
from io_contract import compare, input_vcd, parse_samples, testbench, wrapper, validate_vcd_inputs, observation_top
from gem_netlist import for_gem
from runtime_policy import verify_bundle_policy,overlay_mounts,runtime_fingerprint,check_runtime_identity
from reference_tool import select_reference,verify_reference,freeze_reference
from case_contract import reference_run_timeout

class PrepareTiming:
    def __init__(self):
        self.started = monotonic_ns()
        self.stages = []

    def measure(self, name, operation, *args, **kwargs):
        started = monotonic_ns()
        row = dict(stage=name, status='FAILED')
        try:
            result = operation(*args, **kwargs)
            row['status'] = 'COMPLETED'
            return result
        finally:
            row['elapsed_ns'] = monotonic_ns() - started
            self.stages.append(row)

    def report(self):
        return dict(schema=1, elapsed_ns=monotonic_ns() - self.started, stages=self.stages)


W=Path(__file__).resolve().parent
HOME=Path.home()
def atomic(path, data):
    write_json_atomic(path, data, trailing_newline=False)
def status(phase,**fields):
    p=W/'workflow.json';data=json.loads(p.read_text()) if p.exists() else {}
    data.update(phase=phase,**fields);atomic(p,data)
    print(json.dumps(dict(phase=phase,**fields)),flush=True)
def run(args,log,timeout=180):
    path = W/log
    try:
        with path.open('w') as output:
            run_checked(args,work=W,receipt_name=log,stdout=output,stderr=subprocess.STDOUT,check=True,timeout=timeout)
    except subprocess.CalledProcessError as error:
        with path.open('rb') as output:
            size = output.seek(0,os.SEEK_END)
            output.seek(max(0,size-4096))
            lines = output.read().decode('utf-8',errors='replace').strip().splitlines()
        detail = f'. Last output: {lines[-1][:1000]}' if lines else ''
        raise RuntimeError(f'{log} failed (exit {error.returncode}){detail}') from error
def prepare(run_command=run):
    timing=PrepareTiming()

    def run(args,log,timeout=180):
        return timing.measure(log,run_command,args,log,timeout)

    status('VERIFY_AND_EMIT_CURRENT')
    policy=verify_bundle_policy(W)
    # The frozen policy retains historical host paths. Only relocate host-side mounts.
    mounts=dict(policy)
    if 'compiler_variant' in policy:
        mounts['server_overlay_root']=str(HOME/'nexus-gpu-variants'/policy['compiler_variant']['name']/'overlay')
    image=policy['server_image']
    info=json.loads(subprocess.check_output(['podman','image','inspect',image],text=True))
    atomic(W/'image.json',info)
    run(['podman','run','--rm','--user','0:0','-e','HOME=/tmp','-e','PYTHONDONTWRITEBYTECODE=1',
         '-e','PYTHONPATH=/workspace:/workspace/mlir/build/tools',
         '-e','LD_LIBRARY_PATH=/workspace/mlir/build/lib:/workspace/mlir/build/tools/nexus/_mlir/_mlir_libs:/opt/nexus-toolchain/lib',
         '-v',str(HOME/'nexus-upstream-d7d225c')+':/workspace:ro',*overlay_mounts(mounts),'-v',str(W)+':/study','-w','/workspace',image,
         policy['server_python'],'/study/emit_current.py'],'emit.log')
    case=json.loads((W/'case.json').read_text());outputs=case['outputs']
    source_equivalence=json.loads((W/'request.json').read_text())['profile']=='stimulus'
    if case['target_cycles']<=0 or (not source_equivalence and len(case['expected'])!=len(case['frames'])):raise ValueError('case shape')
    for f in case['frames']:
        if set(f)!=set(case['inputs']) or any(type(v)!=int or not 0<=v<1<<case['inputs'][n] for n,v in f.items()):
            raise ValueError('invalid/unknown input frame')
    lib=HOME/'gem-admission/lib'
    for n in ('aigpdk_nomem.lib','aigpdk.v'):shutil.copy2(lib/n,W/n)
    (W/'aigpdk-gem-zero.v').write_text(for_gem((W/'aigpdk.v').read_text()))
    bins=dict(yosys=HOME/'edatools/bin/yosys',iverilog=HOME/'edatools-eda/bin/iverilog',
              vvp=HOME/'edatools-eda/bin/vvp',cut_map=HOME/'GEM/target/release/cut_map_interactive',
              cuda_test=HOME/'GEM/target/release/cuda_test',device_info=HOME/'gem-research-20261112/perf/device_info')
    from gem_netlist import normalize
    converter=json.loads((W/'sv2v-tool.json').read_text())
    converter_path=HOME/converter['server_relative_path']
    normalization=timing.measure('normalize',normalize,W/'raw.sv',W/'normalized.v',converter_path,converter['binary_sha256'],
        command_prefix=['podman','run','--rm','--user','0:0','--network','none',
                        '-v',str(converter_path.parent)+':/tools:ro','-v',str(W)+':/study:ro',
                        '-w','/study',image,'/tools/sv2v'],source_argument='/study/raw.sv')
    atomic(W/'normalization.json',normalization)
    if normalization['backend']=='SV2V':bins['sv2v']=converter_path
    # Current Nexus simulation export uses disallowPackedStructAssignments.
    # Keep original simulation SV four-state; unsupported syntax fails closed.
    emission=json.loads((W/'emit.json').read_text())
    reference=select_reference(emission['reference_requirements'],W,info[0]['Id'])
    freeze_reference(reference,W)
    bins.update(reference['tools'])
    atomic(W/'reference-backend.json',reference['metadata'])
    tools={n:dict(path=str(p),sha256=sha(p)) for n,p in bins.items()}
    atomic(W/'tools.json',tools)
    schema=f'read_verilog -sv normalized.v\nhierarchy -check -top {case["top"]}\nproc\nwrite_json ports.json\nwrite_rtlil ports.il\n'
    (W/'ports.ys').write_text(schema)
    run([bins['yosys'],'-s','ports.ys'],'ports.log')
    ports=json.loads((W/'ports.json').read_text())['modules'][case['top']]['ports']
    from ports import bind_ports,ports_from_rtlil
    ports=ports_from_rtlil(ports,(W/'ports.il').read_text(),case['top'])
    logical_case=case
    atomic(W/'logical-case.json',logical_case)
    case,binding=bind_ports(case,json.loads((W/'source-port-order.json').read_text()),ports)
    atomic(W/'port-binding.json',binding)
    if source_equivalence:
        from source_reference import capture_reference
        status('CAPTURE_ORIGINAL_FOUR_STATE_REFERENCE')
        case=capture_reference(case,W,reference,run)
        inverse={v:k for k,v in binding['logical_to_physical'].items()}
        for key in ['expected','expected_pre']:logical_case[key]=[{inverse[n]:v for n,v in row.items()} for row in case[key]]
        logical_case['reference_pending']=False
        atomic(W/'logical-case.json',logical_case)
    atomic(W/'case.json',case)
    outputs=case['outputs']
    (W/'observe.sv').write_text(wrapper(case))
    clock_gate_read=clock_gate_map=''
    if emission.get('clock_gate_module') is not None:
        if emission['clock_gate_module']!='OPENROAD_CLKGATE':
            raise ValueError('unrecognized Nexus clock gate model')
        (W/'gem-clock-gate-cell.v').write_text('(* blackbox *) module CKLNQD(input CP, E, output Q); endmodule\n')
        (W/'gem-clock-gate-map.v').write_text(
            'module OPENROAD_CLKGATE(input CK, E, output GCK);\n'
            '  CKLNQD _TECHMAP_REPLACE_ (.CP(CK), .E(E), .Q(GCK));\nendmodule\n')
        clock_gate_read='read_verilog -lib gem-clock-gate-cell.v\n'
        clock_gate_map='techmap -map gem-clock-gate-map.v\n'
    for mode,observed in [('base',False),('observed',True)]:
        status('SYNTHESIZE',mode=mode)
        top=observation_top(case) if observed else case['top']
        ys=clock_gate_read+'read_verilog -sv normalized.v'+(' observe.sv' if observed else '')+'\n'
        ys+=f'hierarchy -check -top {top}\nproc\n{clock_gate_map}opt\nmemory_map\nopt\ntechmap\nflatten\nopt -fast\nzinit -all\n'
        ys+='dfflibmap -liberty aigpdk_nomem.lib\nopt_clean -purge\nabc -liberty aigpdk_nomem.lib -script +strash;amap,-v\nsetundef -zero\nopt_clean -purge\n'
        ys+=f'write_verilog -noattr {mode}.gv\nwrite_json {mode}-netlist.json\nstat\n'
        (W/f'{mode}.ys').write_text(ys)
        run([bins['yosys'],'-s',mode+'.ys'],mode+'-synth.log')
        if mode=='base':
            from gem_netlist import classify
            atomic(W/'baseline-capability.json',classify(json.loads((W/'base-netlist.json').read_text()),top,case.get('registered_outputs',[])))
        from case_contract import cut_map_timeout
        run([bins['cut_map'],W/f'{mode}.gv',W/f'{mode}.gemparts','--top-module',top],mode+'-cutmap.log',cut_map_timeout(case))
        gate=(W/f'{mode}.gv').read_text()
        stimulus=timing.measure(f'{mode}-stimulus',input_vcd,case,observed,gate=gate)
        (W/f'{mode}.vcd').write_text(stimulus)
        from io_contract import gate_input_declarations
        atomic(W/f'{mode}-input-binding.json',dict(authority='actual final flattened GEM netlist input declarations',
            gate_sha256=sha(W/f'{mode}.gv'),vcd_sha256=sha(W/f'{mode}.vcd'),declarations=gate_input_declarations(gate)))
        validate_vcd_inputs((W/f'{mode}.gv').read_text(),(W/f'{mode}.vcd').read_text())
        for stage in ('source','gate'):
            label=mode+'-'+stage
            (W/f'{label}.v').write_text(testbench(case,top,observed))
            sources=([W/'raw.sv']+([W/'observe.sv'] if observed else [])) if stage=='source' else [W/f'{mode}.gv',W/'aigpdk-gem-zero.v']
            run([*reference['compiler'],'-g2012','-s','tb','-o',W/f'{label}.vvp',W/f'{label}.v',*sources],label+'-build.log')
            run([*reference['runtime'],W/f'{label}.vvp'],label+'.log',reference_run_timeout(case))
            layouts=case['output_layouts'] if case.get('typed_trace_version')==1 else None
            actual=parse_samples((W/(label+'.log')).read_text(),outputs,len(case['frames']),layouts=layouts,radix=case.get('trace_radix',16))
            diffs=compare(actual,case['expected'],outputs,layouts=layouts)
            if diffs:raise ValueError(label+' differs from independent semantics: '+str(diffs[:3]))
            if 'expected_pre' in case:
                before=parse_samples((W/(label+'.log')).read_text(),outputs,len(case['frames']),layouts=layouts,radix=case.get('trace_radix',16),prefix='PRE')
                diffs=compare(before,case['expected_pre'],outputs,layouts=layouts)
                if diffs:raise ValueError(label+' pre-edge differs: '+str(diffs[:3]))
    verify_reference(reference)
    if source_equivalence:
        from source_reference import verify_captured_reference
        verify_captured_reference(W,case)
    atomic(W/'prepare-timing.json',timing.report())
    names=[str(p.relative_to(W)) for p in W.rglob('*') if p.is_file() and '__pycache__' not in p.parts and p.name not in
           ('workflow.json','workflow.log','process.json','control.lock','payload.tgz','prepared.json')]
    frozen={n:sha(W/n) for n in sorted(names)}
    atomic(W/'prepared.json',dict(status='PREPARED_NOT_GPU_PASS',**runtime_fingerprint(W),
        outputs=outputs,target_cycles=case['target_cycles'],files=frozen,tools=tools,
        validation_claim=case.get('validation_claim','PROVIDED_EXPECTED_TRACE')))
    status('PREPARED',source_head=policy['source_head'])

def main():
    try:
        stat=Path(f'/proc/{os.getpid()}/stat').read_text().rpartition(')')[2].split()
        atomic(W/'process.json',dict(pid=os.getpid(),start_token=stat[19]))
        prepare()
        if json.loads((W/'request.json').read_text()).get('prepare_only') is True:
            receipt=W/'prepare-timing.json'
            status('PREPARE_COMPLETE_CPU_ONLY',**runtime_fingerprint(W),
                   prepare_timing=receipt.read_text(),prepare_timing_sha256=sha(receipt),
                   prepared_sha256=sha(W/'prepared.json'))
            return
        # Never queue another own job while one is still pending/running.
        while subprocess.check_output(['squeue','-u',os.environ['USER'],'-h'],text=True).strip():
            status('WAITING_FOR_EXISTING_JOB');time.sleep(10)
        status('SUBMITTING')
        job=subprocess.check_output(['sbatch','--parsable','job.sh'],cwd=W,text=True).strip().split(';')[0]
        if not job.isdecimal():raise ValueError('unexpected sbatch response')
        status('GPU_PENDING',job=job)
        terminal={'COMPLETED','FAILED','TIMEOUT','CANCELLED','OUT_OF_MEMORY','NODE_FAIL','PREEMPTED','BOOT_FAIL','DEADLINE'}
        while True:
            text=subprocess.check_output(['sacct','-j',job,'--noheader','--parsable2','--format=JobIDRaw,State,ExitCode,Elapsed,Start,End'],text=True)
            parents=[s.split('|') for s in text.splitlines() if s.split('|')[0]==job]
            if parents:
                state=parents[0][1].split()[0].rstrip('+');status('GPU_'+state,job=job)
                if state in terminal:break
            time.sleep(3)
        (W/'sacct.txt').write_text(text)
        if state!='COMPLETED' or parents[0][2]!='0:0':raise RuntimeError('Slurm job failed: '+str(parents[0]))
        R=W/'runs'/f'{job}-0';result=json.loads((R/'GPU-PASS.json').read_text())
        if result['job']!=job or result['source_head']!=json.loads((W/'nexus-runtime.json').read_text())['source_head']:
            raise ValueError('GPU result identity mismatch')
        prepared=json.loads((W/'prepared.json').read_text())
        check_runtime_identity(W,prepared['runtime_policy_sha256'],json.loads((W/'emit.json').read_text()),result)
        for name,h in prepared['files'].items():
            if sha(W/name)!=h:raise ValueError('input drift after GPU: '+name)
        atomic(W/'complete.json',dict(status='GPU_PASS',job=job,result=result))
        status('ARCHIVING',job=job)
        names=set(prepared['files'])|{'prepared.json','sacct.txt','complete.json',f'{job}-current-nexus.log'}
        names.update(str(p.relative_to(W)) for p in R.rglob('*') if p.is_file())
        manifest=[dict(path=n,bytes=(W/n).stat().st_size,sha256=sha(W/n)) for n in sorted(names)]
        atomic(W/'archive-manifest.json',manifest);names.add('archive-manifest.json')
        archive=W/'evidence.tgz'
        with tarfile.open(archive,'w:gz') as t:
            for n in sorted(names):t.add(W/n,arcname=n)
        status('COMPLETE',job=job,archive=str(archive),archive_sha256=sha(archive),result=result)
    except Exception as e:
        traceback.print_exc();status('FAILED',error=str(e));sys.exit(1)

if __name__=='__main__':main()
