"""Idempotent launch/status for one persistent workflow; never relaunch lost work."""
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from server_workflow import atomic

W=Path(__file__).resolve().parent
def state():
    p=W/'workflow.json';data=json.loads(p.read_text()) if p.exists() else dict(phase='LAUNCHING')
    if data['phase'] in ('COMPLETE','PREPARE_COMPLETE_CPU_ONLY','FAILED'):return data
    process=W/'process.json'
    if process.exists():
        proc=json.loads(process.read_text());path=Path(f"/proc/{proc['pid']}/stat")
        try:
            fields=path.read_text().rpartition(')')[2].split()
            alive=fields[19]==proc['start_token'] and fields[0]!='Z'
        except (FileNotFoundError,ProcessLookupError):alive=False
        data.update(process=proc,process_alive=alive)
        if not alive:data.update(phase='LOST_WORKFLOW',error='Workflow process is no longer live; not restarting or resubmitting')
    elif (W/'launch-intent.json').exists() and time.time()-(W/'launch-intent.json').stat().st_mtime>10:
        data.update(phase='UNKNOWN_LAUNCH',error='No authoritative process handle; not relaunching')
    return data

if sys.argv[1]=='start':
    with (W/'control.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if not (W/'launch-intent.json').exists():
            atomic(W/'launch-intent.json',dict(time=time.time()))
            with (W/'workflow.log').open('ab') as f:
                subprocess.Popen([sys.executable,str(W/'server_workflow.py')],cwd=W,stdout=f,
                                 stderr=subprocess.STDOUT,start_new_session=True)
elif sys.argv[1]!='status':raise ValueError('start or status required')
print(json.dumps(state()),flush=True)
