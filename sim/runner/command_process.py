"""Foreground CPU commands with ownership-checked container timeout cleanup."""
import json
from pathlib import Path
import subprocess
import uuid


def atomic(path, data, *, trailing_newline=True):
    temp = path.with_suffix(path.suffix+'.tmp')
    content = json.dumps(data, indent=2)
    temp.write_text(content + ('\n' if trailing_newline else ''), encoding='utf-8')
    temp.replace(path)


def run_checked(args,*,work,receipt_name,timeout=180,**kwargs):
    work=Path(work).resolve();args=[str(a) for a in args]
    if Path(receipt_name).name!=receipt_name or 'cwd' in kwargs:raise ValueError('invalid command receipt/workdir')
    container=len(args)>1 and Path(args[0]).name in ('podman','docker') and args[1]=='run'
    if not container:return subprocess.run(args,cwd=work,timeout=timeout,**kwargs)
    operation=uuid.uuid4().hex;owner=str(work)
    if '--name' in args:name=args[args.index('--name')+1]
    else:
        names=[a.split('=',1)[1] for a in args if a.startswith('--name=')]
        name=names[0] if names else 'nexus-reference-'+operation
        if not names:args[2:2]=['--name',name]
    cidfile=work/(receipt_name+'.container-id')
    if cidfile.exists():raise FileExistsError('refusing existing container identity receipt')
    args[2:2]=['--cidfile',str(cidfile),'--label','nexus.gpu.study.workdir='+owner,
               '--label','nexus.gpu.study.operation='+operation]
    atomic(work/(receipt_name+'.container-command.json'),dict(operation=operation,workdir=owner,name=name,command=args,timeout_seconds=timeout))
    try:return subprocess.run(args,cwd=work,timeout=timeout,**kwargs)
    except subprocess.TimeoutExpired:
        cleanup=dict(container=name,operation=operation,status='CLEANUP_UNKNOWN')
        try:
            inspected=subprocess.run([args[0],'inspect',name],capture_output=True,text=True,timeout=15)
            if inspected.returncode!=0:
                # A failed inspect can mean an unavailable daemon, not absence.
                listed=subprocess.run([args[0],'ps','-a','-q','--filter',
                    'label=nexus.gpu.study.operation='+operation],capture_output=True,text=True,timeout=15)
                if listed.returncode==0 and not listed.stdout.strip():
                    cleanup.update(status='ALREADY_ABSENT_AT_CLEANUP_CHECK')
                else:cleanup['error']=(inspected.stderr+'\n'+listed.stderr).strip()[:4000] or 'container state could not be confirmed'
            else:
                info=json.loads(inspected.stdout)[0];labels=info['Config'].get('Labels') or {}
                if labels.get('nexus.gpu.study.workdir')!=owner or labels.get('nexus.gpu.study.operation')!=operation:
                    cleanup.update(status='CLEANUP_REFUSED_OWNERSHIP_MISMATCH',error='container ownership differs')
                else:
                    subprocess.run([args[0],'rm','--force',info['Id']],capture_output=True,check=True,timeout=20)
                    cleanup.update(status='OWNED_CONTAINER_REMOVED',container_id=info['Id'])
        except (subprocess.SubprocessError,OSError,ValueError,KeyError,IndexError) as error:
            cleanup.update(status='CLEANUP_UNKNOWN',error=str(error)[:4000])
        atomic(work/(receipt_name+'.timeout-cleanup.json'),cleanup)
        raise
