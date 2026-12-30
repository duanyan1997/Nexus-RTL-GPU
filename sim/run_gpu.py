"""One-command current Nexus鈫抯erverGPU runner (stdlib; no local CUDA/Nexus)."""
import argparse, os, re
import hashlib
import importlib.util
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tarfile
import time
import uuid
from datetime import datetime, timezone
from tempfile import NamedTemporaryFile

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'runner'))
from artifacts import accept_download, digest as sha, extract_verified
from command_process import atomic as write_json_atomic
from feature_models import PORTS
from case_contract import CLAIM, load_manifest, load_stimulus
from transport_retry import TransportFailure,recover
from runtime_policy import resolve_runtime,check_runtime_identity,check_frozen_runtime,check_payload_runtime
HOST=os.environ.get('NEXUS_CAMPUS_HOST','nexus-campus')
if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*',HOST):
    raise ValueError('use a simple SSH config alias')
PYTHON='"$HOME/edatools-eda/bin/python3"'
BASE='gem-research-20261114/current-runs'
# Server entrypoints, their imports, and tool locks. Client-only helpers and
# standalone experiments have separate execution paths.
SERVER_FILES = (
    'server_control.py', 'server_workflow.py', 'emit_current.py',
    'job.sh', 'run_gpu_job.py', 'offline_verify.py', 'prepared_gpu.py',
    'artifacts.py', 'case_contract.py', 'command_process.py', 'design_files.py',
    'feature_models.py', 'gem_netlist.py', 'io_contract.py', 'observable_bits.py',
    'ports.py',
    'reference_tool.py', 'runtime_policy.py', 'source_reference.py',
    'stimulus_adapter.py', 'iverilog-tool.json', 'sv2v-tool.json',
)
RUNTIME_PROBE_FILES = (
    'verify_runtime.py', 'runtime_identity.py', 'feature_probe.py', 'probe-memory.hex',
)


def save(path, data):
    write_json_atomic(path, data, trailing_newline=False)


def build_payload(out, state):
    archive = out/'payload.tgz'
    if archive.exists():
        return archive

    request = {'profile': state.get('profile', 'state_stream')}
    if state.get('prepare_only'):
        request['prepare_only'] = True
    save(out/'request.json', request)

    payload = [(ROOT/'runner'/name, name) for name in SERVER_FILES]
    probes = ROOT/'experiments/current-nexus'
    payload.extend((probes/name, name) for name in RUNTIME_PROBE_FILES)
    payload.append((out/'request.json', 'request.json'))

    runtime = out/'runtime'
    if runtime.exists():
        payload.extend(
            (path, path.relative_to(runtime).as_posix())
            for path in sorted(runtime.rglob('*')) if path.is_file()
        )
    else:
        # A run created before the policy was copied locally still needs its original identity.
        for name in ('nexus-runtime.json',):
            lock = ROOT/name
            if lock.is_file() and json.loads(lock.read_text())['source_head'] == state['source_head']:
                payload.append((lock, 'nexus-runtime.json'))
                break
        else:
            raise ValueError('No runtime policy matches the original run source')

    if request['profile'] in ('user', 'stimulus'):
        name = 'user-stimulus.json' if request['profile'] == 'stimulus' else 'user-case.json'
        payload.append((out/name, name))
        payload.extend(
            (path, path.relative_to(out).as_posix())
            for path in sorted((out/'user').rglob('*')) if path.is_file()
        )

    with NamedTemporaryFile(dir=out, prefix='payload-', suffix='.tgz.tmp', delete=False) as temporary:
        partial = Path(temporary.name)
    try:
        with tarfile.open(partial, 'w:gz') as bundle:
            for path, name in sorted(payload, key=lambda member: member[1]):
                info = bundle.gettarinfo(path, arcname=name)
                info.mtime = 0
                with path.open('rb') as stream:
                    bundle.addfile(info, stream)
        partial.replace(archive)
    finally:
        partial.unlink(missing_ok=True)
    return archive


def parse_args():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--resume',help='resume an existing local run ID; never creates a new server job')
    parser.add_argument('--reference',type=Path,help='local checkout at the locked Nexus commit')
    parser.add_argument('--pack-only',action='store_true',help='check local payload and exit before opening SSH')
    parser.add_argument('--bind-address',help='SSH source IPv4; optional, uses SSH routing by default')
    parser.add_argument('--direct-campus-wlan',action='store_true',
                        help='bind Windows campus SSH/SCP sockets to WLAN even when TUN owns the default route')
    parser.add_argument('--runtime-variant',choices=['d7d225c-minfix-scc2'],help='explicit pinned current-base compiler patch; default is canonical base')
    parser.add_argument('--prepare-only',action='store_true',help='measure cold server CPU preparation without submitting a GPU job')
    parser.add_argument('--network-retry-seconds',type=int,default=180,help='bounded retries for each lost transport operation (default180; 0 disables)')
    selection=parser.add_mutually_exclusive_group()
    selection.add_argument('--profile',choices=['state_stream',*PORTS],help='current-language profile (new runs default to state_stream)')
    selection.add_argument('--case',help='portable user Nexus source, input frames and independent expected trace JSON')
    selection.add_argument('--stimulus',help='Nexus source plus typed stimulus callable; infer ports and capture four-state original-RTL reference')
    a=parser.parse_args()
    if a.network_retry_seconds<0:raise ValueError('network retry seconds must be nonnegative')
    if a.resume and (not a.resume.replace('-','').replace('_','').isalnum() or len(a.resume)>80):
        raise ValueError('invalid run ID')
    if a.resume and (a.reference or a.pack_only or a.case or a.stimulus or a.prepare_only):raise ValueError('resume uses the frozen source, inputs and execution mode')
    return a


def open_run(args):
    custom = None
    if args.stimulus:
        custom = load_stimulus(args.stimulus)
    elif args.case:
        custom = load_manifest(args.case)
    run_id = args.resume or datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ-') + uuid.uuid4().hex[:8]
    out = ROOT/'.cache/gpu-runs'/run_id
    if args.resume:
        state = json.loads((out/'state.json').read_text(encoding='utf-8'))
        if state.get('host')!=HOST or state.get('pack_only'):
            raise ValueError('resume requires the original live SSH destination')
        if args.profile and args.profile != state.get('profile', 'state_stream'):
            raise ValueError('cannot change a resumed run profile')
        if args.runtime_variant and args.runtime_variant != state.get('runtime_variant', 'base'):
            raise ValueError('cannot change a resumed runtime variant')
    else:
        if not args.reference:raise ValueError('set --reference to the pinned Nexus checkout')
        policy=json.loads((ROOT/'nexus-runtime.json').read_text())
        reference=args.reference.resolve()
        head=subprocess.check_output(['git','-C',str(reference),'rev-parse','HEAD'],text=True).strip()
        if head!=policy['source_head'] or any(sha(reference/n)!=h for n,h in policy['source_sha256'].items()):
            raise ValueError('Workspace Nexus changed; synchronize current runtime before running, no old-version fallback')
        profile = 'stimulus' if args.stimulus else 'user' if custom else args.profile or 'state_stream'
        out.mkdir(parents=True,exist_ok=False)
        state = dict(run_id=run_id, host=HOST, pack_only=args.pack_only, remote=BASE+'/'+run_id, phase='CREATED', source_head=head, profile=profile)
        if args.prepare_only:
            state['prepare_only'] = True
        if args.stimulus:
            state['validation_claim'] = CLAIM
        _, assets = resolve_runtime(ROOT, reference, args.runtime_variant)
        for name, data in assets.items():
            target = out/'runtime'/name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        state.update(
            runtime_variant=args.runtime_variant or 'base',
            runtime_policy_sha256=sha(out/'runtime/nexus-runtime.json'),
        )
        if custom:
            request, sources = custom
            if args.stimulus:
                save(out/'user-stimulus.json', {key: value for key, value in request.items() if key != 'profile'})
            else:
                save(out/'user-case.json', request)
            for source, name in sources:
                target = out/'user'/name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
        save(out/'state.json', state)

    archive = out/'payload.tgz'
    if archive.exists():
        check_payload_runtime(archive, state.get('runtime_policy_sha256'))
        frozen_payload = state.get('local_payload_sha256') or state.get('payload_sha256')
        if frozen_payload is not None and sha(archive) != frozen_payload:
            raise ValueError('frozen payload changed before upload/start')
    elif state.get('runtime_policy_sha256') is not None:
        check_frozen_runtime(out/'runtime',state['runtime_policy_sha256'])
    return out, state


def open_transport(args):
    ip = args.bind_address
    if not ip and args.direct_campus_wlan:
        ip=subprocess.check_output(['powershell','-NoProfile','-Command',
            "Get-NetIPAddress -InterfaceAlias WLAN -AddressFamily IPv4 | Select-Object -First 1 -ExpandProperty IPAddress"],text=True).strip()
    import ipaddress
    if ip:ipaddress.IPv4Address(ip)
    opts = ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=12',
            '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=3']
    ssh_link = ['-b', ip] if ip else []
    scp_link = ['-o', 'BindAddress='+ip] if ip else []
    if args.direct_campus_wlan:
        from campus_wlan import proxy_option
        ssh_link = scp_link = ['-o', proxy_option(ip)]

    def ssh(command):
        def action():
            try:
                result = subprocess.run(['ssh', *ssh_link, *opts, HOST, command],
                                        capture_output=True, text=True, timeout=40)
            except subprocess.TimeoutExpired as error:
                raise TransportFailure('SSH observation timed out; server work is not presumed stopped') from error
            if result.returncode == 0:
                return result.stdout
            if result.returncode == 255:
                raise TransportFailure(result.stderr.strip() or 'SSH connection lost')
            raise RuntimeError(result.stderr.strip() or 'Remote command failed')

        return recover(action, args.network_retry_seconds, notify=lambda message: print(message, flush=True))

    def scp(src, dst):
        def action():
            try:
                result = subprocess.run(['scp', *scp_link, *opts, src, dst],
                                        capture_output=True, text=True, timeout=120)
            except subprocess.TimeoutExpired as error:
                raise TransportFailure('SCP transfer timed out; partial file is not accepted') from error
            if result.returncode == 255:
                raise TransportFailure(result.stderr.strip() or 'SCP connection lost')
            if result.returncode:
                raise RuntimeError(result.stderr.strip() or 'SCP file operation failed')

        return recover(action, args.network_retry_seconds, notify=lambda message: print(message, flush=True))

    return ssh, scp


def upload_payload(out, state, ssh, scp):
    remote = state['remote']
    run_id = out.name
    q = shlex.quote
    archive = build_payload(out, state)
    check_payload_runtime(archive, state.get('runtime_policy_sha256'))
    state['local_payload_sha256'] = sha(archive)
    save(out/'state.json', state)
    # Unique directory; interrupted upload cannot overwrite another run.
    init="from pathlib import Path; p=Path("+repr(remote)+"); p.mkdir(parents=True,exist_ok=True); marker=p/'RUN-ID'; expected="+repr(run_id)+"; assert (marker.read_text()==expected) if marker.exists() else not any(p.iterdir()); marker.write_text(expected)"
    ssh(PYTHON+' -c '+q(init))
    scp(str(archive),HOST+':'+remote+'/payload.tgz')
    expected=sha(archive)
    code="from pathlib import Path;import hashlib,tarfile; p=Path('payload.tgz'); expected="+repr(expected)+"; assert hashlib.sha256(p.read_bytes()).hexdigest()==expected; marker=Path('payload.accepted'); assert not marker.exists() or marker.read_text()==expected; tarfile.open(p).extractall('.',filter='data') if not marker.exists() else None; marker.write_text(expected)"
    ssh('cd '+q(remote)+' && '+PYTHON+' -c '+q(code))
    state.update(phase='UPLOADED', payload_sha256=expected)
    save(out/'state.json', state)


def wait_for_workflow(out, state, ssh):
    remote = state['remote']
    run_id = out.name
    q = shlex.quote
    command = PYTHON+' '+q(remote+'/server_control.py')
    data = json.loads(ssh(command+' start'))
    last_phase = None
    last_print = 0
    while True:
        phase = data['phase']
        state.update(backend=data, phase=phase)
        save(out/'state.json', state)
        if phase != last_phase or time.monotonic()-last_print > 15:
            print(phase+(' job='+data['job'] if 'job' in data else ''), flush=True)
            last_phase = phase
            last_print = time.monotonic()
        if phase == 'COMPLETE':
            return data
        if phase == 'PREPARE_COMPLETE_CPU_ONLY':
            timing=data['prepare_timing'].encode('utf-8')
            if (not state.get('prepare_only') or data.get('job') is not None
                    or data['source_head']!=state['source_head']
                    or data['runtime_policy_sha256']!=state['runtime_policy_sha256']
                    or hashlib.sha256(timing).hexdigest()!=data['prepare_timing_sha256']):
                raise ValueError('cold preparation receipt identity differs')
            (out/'prepare-timing.json').write_bytes(timing)
            print('PREPARED_CPU_ONLY '+json.dumps(dict(run_id=run_id,receipt=str(out/'prepare-timing.json'),
                                                      prepared_sha256=data['prepared_sha256'])),flush=True)
            return
        if phase in ('FAILED', 'LOST_WORKFLOW', 'UNKNOWN_LAUNCH'):
            raise RuntimeError(str(data)+'; server log: '+remote+'/workflow.log')
        time.sleep(3)
        data = json.loads(ssh(command+' status'))


def verify_evidence(out, state, data, scp):
    run_id = out.name
    artifact=out/'evidence.tgz'
    accept_download(artifact,data['archive_sha256'],lambda partial:scp(HOST+':'+data['archive'],str(partial)))
    extract=extract_verified(artifact,Path(state.get('extraction_dir',str(out/'evidence'))),data['archive_sha256'])
    state['extraction_dir']=str(extract);save(out/'state.json',state)
    spec=importlib.util.spec_from_file_location('verified_io_contract',extract/'io_contract.py')
    io=importlib.util.module_from_spec(spec);spec.loader.exec_module(io)
    case=json.loads((extract/'case.json').read_text());result=data['result']
    emit=json.loads((extract/'emit.json').read_text());policy=json.loads((extract/'nexus-runtime.json').read_text())
    check_runtime_identity(extract,state.get('runtime_policy_sha256'),emit,result)
    mapped={name.removeprefix('/workspace/'):h for name,h in emit['loaded_native_sha256'].items()}
    if mapped!=policy['native_sha256'] or emit['source_head']!=state['source_head'] or result['source_head']!=state['source_head']:
        raise ValueError('offline current-source/native identity mismatch')
    vcd=extract/'runs'/f"{data['job']}-0"/'observed.vcd'
    if case.get('typed_trace_version')==1:
        checked=json.loads(subprocess.check_output([sys.executable,str(extract/'offline_verify.py'),data['job']],text=True))
        if checked['job']!=data['job'] or checked['cycles']!=case['target_cycles']:raise ValueError('offline result identity mismatch')
        if 'expected_pre' in case and checked.get('pre_cycles')!=case['target_cycles']:raise ValueError('offline pre-edge verification missing')
        if state.get('profile')=='stimulus' and (checked.get('validation_claim')!=CLAIM or result.get('validation_claim')!=CLAIM):
            raise ValueError('source-equivalence classification missing from GPU/offline result')
        cycles=checked['cycles']
    else:
        if 'gpu_sample_phase' in case:rows=io.vcd_samples(vcd,case['outputs'],case['target_cycles'],phase=case['gpu_sample_phase'])
        else:rows=io.vcd_samples(vcd,case['outputs'],case['target_cycles'])
        if io.compare(rows,case['expected'][:case['target_cycles']],case['outputs']):raise ValueError('offline GPU check failed')
        cycles=len(rows)
    state.update(phase='VERIFIED',result=result,archive_sha256=data['archive_sha256']);save(out/'state.json',state)
    prefix='VERIFIED_CURRENT_NEXUS_GPU_SOURCE_EQUIVALENCE ' if state.get('profile')=='stimulus' else 'VERIFIED_CURRENT_NEXUS_GPU '
    print(prefix+json.dumps(dict(run_id=run_id,job=data['job'],source_head=result['source_head'],
        runtime_variant=state.get('runtime_variant','base'),runtime_policy_sha256=state.get('runtime_policy_sha256'),
        profile=result['profile'],validation_claim=result.get('validation_claim','PROVIDED_EXPECTED_TRACE'),cycles=cycles,output_bits_per_cycle=sum(case['outputs'].values()),
        artifact=str(artifact),baseline_differences=result['modes']['base']['differences'],
        baseline_omitted_ports=result['modes']['base'].get('omitted_ports',[]))),flush=True)


def main():
    args = parse_args()
    out, state = open_run(args)
    if args.pack_only:
        archive = build_payload(out, state)
        check_payload_runtime(archive, state['runtime_policy_sha256'])
        print('GEM_PAYLOAD_OK',state['source_head'],state['runtime_policy_sha256'],archive)
        return
    ssh, scp = open_transport(args)
    run_id = out.name
    print('RUN '+run_id+'; source='+state['source_head']+'; runtime='+state.get('runtime_variant','base'),flush=True)
    print('Resume command: python '+str(Path(__file__))+' --resume '+run_id,flush=True)
    if state.get('payload_sha256') is None:
        upload_payload(out, state, ssh, scp)
    data = wait_for_workflow(out, state, ssh)
    if data is not None:
        verify_evidence(out, state, data, scp)


if __name__=='__main__':
    try:main()
    except TransportFailure as e:
        print(f'NEXUS_GPU_TRANSPORT_UNAVAILABLE: {e}; see the last confirmed checkpoint and resume the same run',
              file=sys.stderr)
        sys.exit(1)
    except Exception as e:print('NEXUS_GPU_RUN_FAILED: '+str(e),file=sys.stderr);sys.exit(1)
