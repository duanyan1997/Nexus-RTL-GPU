"""Verify and archive a frozen CPU preparation executed on a separate Slurm host."""

import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tarfile
from tempfile import NamedTemporaryFile

from artifacts import digest, successful_parent
from runtime_policy import check_runtime_identity
from server_workflow import atomic


def gpu_allocation():
    job = os.environ.get('SLURM_JOB_ID', '')
    if not job.isascii() or not job.isdecimal() or not os.environ.get('SLURM_JOB_GPUS'):
        raise ValueError('an allocated Slurm GPU job is required')
    return job


def read(path):
    return json.loads(path.read_bytes())


def prepared_inputs(root, policy_sha):
    workflow = read(root / 'workflow.json')
    prepared_path = root / 'prepared.json'
    prepared = read(prepared_path)
    if (workflow['phase'] != 'PREPARE_COMPLETE_CPU_ONLY' or 'job' in workflow
            or workflow['prepared_sha256'] != digest(prepared_path)
            or workflow['runtime_policy_sha256'] != policy_sha
            or prepared['runtime_policy_sha256'] != policy_sha
            or prepared['status'] != 'PREPARED_NOT_GPU_PASS'
            or workflow['prepare_timing_sha256'] != digest(root / 'prepare-timing.json')):
        raise ValueError('expected a frozen CPU-only preparation from the selected policy')
    for name, expected in prepared['files'].items():
        path = (root / name).resolve()
        if not path.is_relative_to(root) or digest(path) != expected:
            raise ValueError(f'frozen CPU artifact changed: {name}')
    check_runtime_identity(root, policy_sha, read(root / 'emit.json'), prepared)
    return workflow, prepared


def execution_inputs(arguments):
    gpu_allocation()
    root, policy_sha, config = arguments
    root = Path(root).resolve()
    workflow, _ = prepared_inputs(root, policy_sha)
    tools = read(Path(config))
    if set(tools) != {'cuda_test', 'device_info'}:
        raise ValueError('the GPU host must pin cuda_test and device_info')
    devices = subprocess.check_output(
        ['nvidia-smi', '--query-gpu=name,uuid,driver_version', '--format=csv,noheader'],
        text=True).splitlines()
    if len(devices) != 1 or not devices[0].startswith('NVIDIA H100 '):
        raise ValueError(f'expected one allocated H100, got {devices!r}')
    return root, dict(host=socket.gethostname(), device=devices[0], cpu_run=root.name,
                      prepared_sha256=workflow['prepared_sha256'], tools=tools)


def collect(root, job, policy_sha):
    workflow, prepared = prepared_inputs(root, policy_sha)
    archive = root / 'evidence.tgz'
    state_path = root / 'verified-state.json'
    if state_path.is_file():
        state = read(state_path)
        if (state['backend']['job'] != job or state['runtime_policy_sha256'] != policy_sha
                or state['archive_sha256'] != digest(archive)):
            raise ValueError('existing GPU evidence differs from the requested run')
        return state['archive_sha256']
    accounting = subprocess.check_output(
        ['sacct', '-j', job, '--noheader', '--parsable2',
         '--format=JobIDRaw,State,ExitCode,Elapsed,Start,End,NodeList'], text=True)
    parent = successful_parent(accounting, job)
    gpu_dir = root / 'runs' / f'{job}-0'
    result = read(gpu_dir / 'GPU-PASS.json')
    execution = result['prepared_execution']
    if (result['job'] != job or result['status'] != 'GPU_PASS'
            or execution['cpu_run'] != root.name or execution['host'] != parent[6]
            or execution['prepared_sha256'] != workflow['prepared_sha256']):
        raise ValueError('GPU completion differs from the CPU preparation or Slurm receipt')
    check_runtime_identity(root, policy_sha, read(root / 'emit.json'), result)
    subprocess.run([sys.executable, '-B', root / 'offline_verify.py', job], check=True)
    log = Path.cwd() / f'{job}-prepared-gpu.log'
    (root / 'sacct.txt').write_text(accounting)
    complete = dict(status='GPU_PASS', job=job, result=result)
    atomic(root / 'complete.json', complete)
    log_copy = root / log.name
    log_copy.write_bytes(log.read_bytes())
    handoff = root / 'gpu-handoff'
    handoff.mkdir(exist_ok=True)
    for path in (Path.cwd() / 'h100-prepared.sh', Path.cwd() / 'h100-tools.json',
                 Path(__file__).resolve(), Path(__file__).with_name('run_gpu_job.py')):
        (handoff / path.name).write_bytes(path.read_bytes())
    names = set(prepared['files']) | {'prepared.json', 'workflow.json', 'sacct.txt',
                                    'complete.json', log.name}
    names.update(path.relative_to(root).as_posix() for path in gpu_dir.iterdir() if path.is_file())
    names.update(path.relative_to(root).as_posix() for path in handoff.iterdir())
    atomic(root / 'archive-manifest.json', [
        dict(path=name, bytes=(root / name).stat().st_size, sha256=digest(root / name))
        for name in sorted(names)
    ])
    with NamedTemporaryFile(dir=root, prefix='evidence-', suffix='.partial', delete=False) as file:
        partial = Path(file.name)
    try:
        with tarfile.open(partial, 'w:gz', compresslevel=1) as output:
            for name in sorted(names | {'archive-manifest.json'}):
                output.add(root / name, arcname=name)
        partial.replace(archive)
    finally:
        partial.unlink(missing_ok=True)
    archive_sha = digest(archive)
    backend = dict(phase='COMPLETE', job=job, result=result, archive_sha256=archive_sha)
    atomic(state_path, dict(
        phase='VERIFIED', run_id=root.name, backend=backend, result=result,
        archive_sha256=archive_sha, source_head=result['source_head'],
        runtime_variant=result['compiler_variant']['name'], runtime_policy_sha256=policy_sha))
    return archive_sha


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('prepared_root', type=Path)
    parser.add_argument('job')
    parser.add_argument('policy_sha')
    args = parser.parse_args()
    print(collect(args.prepared_root.resolve(), args.job, args.policy_sha))
