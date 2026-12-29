"""Explicit current-base + compiler-patch lineage; no implicit runtime fallback."""
import copy
import hashlib
import json
from pathlib import Path,PurePosixPath
import re
import tarfile
import tempfile

def digest(data):return hashlib.sha256(data).hexdigest()

def apply_single_file_patch(original,patch,path):
    """Apply a context-bound text diff; reject renames/binary/other-file edits."""
    lines=patch.decode('utf-8').replace('\r\n','\n').splitlines(keepends=True)
    if lines[:2]!=['--- a/'+path+'\n','+++ b/'+path+'\n']:raise ValueError('patch file identity differs')
    source=original.decode('utf-8').splitlines(keepends=True);out=[];cursor=0;i=2;hunks=0
    while i<len(lines):
        match=re.fullmatch(r'@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@[^\n]*\n',lines[i])
        if not match:raise ValueError('unsupported patch hunk')
        start,old_count,new_start,new_count=(int(match[1]),int(match[2] or 1),int(match[3]),int(match[4] or 1))
        if start<1 or new_start<1 or start-1<cursor or start-1>len(source):raise ValueError('patch hunk position')
        out.extend(source[cursor:start-1]);cursor=start-1
        if new_start-1!=len(out):raise ValueError('patch new hunk position')
        i+=1;old_seen=new_seen=0
        while i<len(lines) and not lines[i].startswith('@@ '):
            line=lines[i];i+=1;kind=line[:1];value=line[1:]
            if kind not in (' ','-','+'):raise ValueError('unsupported patch content')
            if kind in (' ','-'):
                if cursor>=len(source) or source[cursor]!=value:raise ValueError('patch context differs')
                cursor+=1;old_seen+=1
            if kind in (' ','+'):out.append(value);new_seen+=1
        if (old_seen,new_seen)!=(old_count,new_count):raise ValueError('patch hunk length differs')
        hunks+=1
    if not hunks:raise ValueError('empty patch')
    out.extend(source[cursor:]);return ''.join(out).encode('utf-8')

def _absolute_directory(value):
    p=PurePosixPath(value)
    if not p.is_absolute() or '..' in p.parts or ':' in value or value=='/':raise ValueError('invalid runtime directory')
    return value

def source_paths(meta):
    if meta.get('schema')==1:return [meta['source_path']]
    if meta.get('schema')!=2:raise ValueError('variant schema')
    paths=meta.get('source_paths')
    if (not isinstance(paths,list) or not paths or any(not isinstance(p,str) for p in paths)
        or paths!=sorted(set(paths))):raise ValueError('variant source paths')
    return paths


def apply_compiler_patch(originals,patch,paths):
    if len(paths)==1:return {paths[0]:apply_single_file_patch(originals[paths[0]],patch,paths[0])}
    sections=re.split(rb'(?m)(?=^--- a/)',patch)
    if sections[0]:raise ValueError('unexpected patch prefix')
    changes={}
    for section in sections[1:]:
        path=section.split(b'\n',1)[0][6:].decode('utf-8')
        if path not in paths or path in changes:raise ValueError('unexpected/duplicate patch source')
        changes[path]=apply_single_file_patch(originals[path],section,path)
    if set(changes)!=set(paths):raise ValueError('missing patch source')
    return changes


def _selected(base_bytes,patch,build_bytes,original,meta,overlay_root):
    base=json.loads(base_bytes);build=json.loads(build_bytes)
    if not re.fullmatch(r'[a-z][a-z0-9-]*',meta.get('name','')):raise ValueError('variant name')
    paths=source_paths(meta)
    for field,data in [('base_policy_sha256',base_bytes),('patch_sha256',patch),('build_receipt_sha256',build_bytes)]:
        if meta.get(field)!=digest(data):raise ValueError('variant '+field+' differs')
    originals={paths[0]:original} if isinstance(original,bytes) else original
    if set(originals)!=set(paths):raise ValueError('variant base file set differs')
    for source in paths:
        if source not in base['source_sha256'] or digest(originals[source])!=base['source_sha256'][source]:raise ValueError('variant base source differs')
    patched=apply_compiler_patch(originals,patch,paths)
    sources={**base['source_sha256'],**{n:digest(data) for n,data in patched.items()}}
    if sorted(n for n,h in sources.items() if h!=base['source_sha256'][n])!=paths:raise ValueError('patch changed source set differs')
    if build['base_head']!=base['source_head'] or build['patch_sha256']!=meta['patch_sha256']:raise ValueError('build lineage differs')
    if build['changed_sources']!=paths or build['source_sha256']!=sources:raise ValueError('unapproved source delta')
    natives=build['native_sha256']
    if build['base_native_sha256']!=base['native_sha256'] or set(natives)!=set(base['native_sha256']):raise ValueError('native build base/keys differ')
    if any(not re.fullmatch('[0-9a-f]{64}',h) for h in natives.values()):raise ValueError('invalid native SHA')
    changed=sorted(n for n,h in natives.items() if h!=base['native_sha256'][n])
    if not changed or meta.get('changed_native')!=changed:raise ValueError('native delta differs')
    fields={'schema','name','base_policy_sha256','patch_sha256','build_receipt_sha256','changed_native'}
    fields.add('source_path' if meta['schema']==1 else 'source_paths')
    if set(meta)!=fields:raise ValueError('unexpected lineage field')
    selected=copy.deepcopy(base)
    selected.update(source_sha256=sources,native_sha256=natives,wsl_root=_absolute_directory(build['root']),
                    compiler_variant=meta,server_overlay_root=_absolute_directory(overlay_root),
                    server_overlays={**{n:sources[n] for n in paths},**{n:natives[n] for n in changed}})
    return selected


def resolve_runtime(study,reference,name=None,*,base_policy=None):
    study=Path(study);reference=Path(reference)
    base_bytes=Path(base_policy or study/'nexus-runtime.json').read_bytes();base=json.loads(base_bytes)
    if any(digest((reference/n).read_bytes())!=h for n,h in base['source_sha256'].items()):raise ValueError('workspace current base source differs')
    if name is None:return base,{'nexus-runtime.json':base_bytes}
    if not re.fullmatch(r'[a-z][a-z0-9-]*',name):raise ValueError('invalid runtime variant')
    entry=json.loads((study/'runtime-variants'/f'{name}.json').read_text())
    if entry['base_policy_sha256']!=digest(base_bytes):
        raise ValueError('Compiler patch '+name+' is not approved for Nexus '+base['source_head'])
    patch=(study/entry['patch_path']).read_bytes();build_bytes=(study/entry['build_receipt_path']).read_bytes();build=json.loads(build_bytes)
    schema=entry['schema']
    meta=dict(schema=schema,name=name,base_policy_sha256=entry['base_policy_sha256'],patch_sha256=entry['patch_sha256'],
              build_receipt_sha256=entry['build_receipt_sha256'],
              changed_native=sorted(n for n,h in build['native_sha256'].items() if h!=base['native_sha256'].get(n)))
    key='source_path' if schema==1 else 'source_paths'
    changed=meta.pop('changed_native');meta[key]=entry[key];meta['changed_native']=changed
    paths=source_paths(meta)
    if any(n not in base['source_sha256'] for n in paths):raise ValueError('unapproved base source path')
    originals={n:(reference/n).read_bytes() for n in paths}
    selected=_selected(base_bytes,patch,build_bytes,originals,meta,entry['server_overlay_root'])
    assets={'nexus-runtime.json':(json.dumps(selected,indent=2)+'\n').encode(),
            'runtime-base.json':base_bytes,'compiler.patch':patch,'runtime-build.json':build_bytes,
            **{'runtime-base-files/'+n:data for n,data in originals.items()}}
    return selected,assets

def verify_bundle_policy(root):
    root=Path(root);policy=json.loads((root/'nexus-runtime.json').read_bytes());meta=policy.get('compiler_variant')
    if meta is None:return policy
    base=json.loads((root/'runtime-base.json').read_bytes())
    paths=source_paths(meta)
    if any(n not in base['source_sha256'] for n in paths):raise ValueError('unapproved base source path')
    expected=_selected((root/'runtime-base.json').read_bytes(),(root/'compiler.patch').read_bytes(),
        (root/'runtime-build.json').read_bytes(),{n:(root/'runtime-base-files'/n).read_bytes() for n in paths},
        meta,policy['server_overlay_root'])
    if policy!=expected:raise ValueError('runtime policy differs from base+patch+build lineage')
    return policy

def runtime_fingerprint(root):
    root=Path(root);policy=verify_bundle_policy(root)
    return dict(source_head=policy['source_head'],runtime_policy_sha256=digest((root/'nexus-runtime.json').read_bytes()),
                compiler_variant=policy.get('compiler_variant'))

def check_frozen_runtime(root,expected_sha):
    fields=runtime_fingerprint(root)
    if expected_sha is None:
        if fields['compiler_variant'] is not None:raise ValueError('unanchored legacy compiler variant')
    elif fields['runtime_policy_sha256']!=expected_sha:raise ValueError('frozen policy changed before upload/start')

def check_payload_runtime(archive,expected_sha):
    """Read only the tiny runtime lineage assets, before any SSH or worker start."""
    with tarfile.open(archive) as t,tempfile.TemporaryDirectory() as d:
        names=t.getnames()
        if len(names)!=len(set(names)):raise ValueError('duplicate frozen payload member')
        def read(name):
            member=t.getmember(name)
            if not member.isfile():raise ValueError('runtime payload member is not a file')
            return t.extractfile(member).read()
        data=read('nexus-runtime.json');policy=json.loads(data)
        if expected_sha is not None and digest(data)!=expected_sha:raise ValueError('payload policy differs from frozen state')
        assets={'nexus-runtime.json':data};meta=policy.get('compiler_variant')
        if meta is not None:
            if expected_sha is None:raise ValueError('unanchored legacy compiler variant')
            base_bytes=read('runtime-base.json');base=json.loads(base_bytes);paths=source_paths(meta)
            for source in paths:
                if (source not in base['source_sha256'] or PurePosixPath(source).is_absolute() or
                    '..' in PurePosixPath(source).parts or '\\' in source or ':' in source):
                    raise ValueError('unsafe payload base source')
            assets.update({'runtime-base.json':base_bytes,'compiler.patch':read('compiler.patch'),
                           'runtime-build.json':read('runtime-build.json'),
                           **{'runtime-base-files/'+n:read('runtime-base-files/'+n) for n in paths}})
        for name,data in assets.items():
            p=Path(d)/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
        check_frozen_runtime(Path(d),expected_sha)

def check_runtime_identity(root,expected_sha,emit,result):
    policy=verify_bundle_policy(root)
    if expected_sha is None:
        if policy.get('compiler_variant') is not None:raise ValueError('unanchored legacy run cannot claim a compiler variant')
        return  # Legacy archive checks remain in the caller, with their frozen API.
    fields=runtime_fingerprint(root)
    if fields['runtime_policy_sha256']!=expected_sha:raise ValueError('frozen runtime policy SHA differs')
    for record in (emit,result):
        if any(record.get(k)!=v for k,v in fields.items()):raise ValueError('emit/GPU runtime identity differs')
    mapped={n.removeprefix('/workspace/'):h for n,h in emit['loaded_native_sha256'].items()}
    if (mapped!=policy['native_sha256'] or emit['native_sha256']!=policy['native_sha256'] or
        emit['source_sha256']!=policy['source_sha256']):raise ValueError('emit source/native identities differ')

def overlay_mounts(policy):
    if 'compiler_variant' not in policy:
        if policy.get('server_overlays') or policy.get('server_overlay_root'):raise ValueError('overlay without lineage')
        return []
    names={*source_paths(policy['compiler_variant']),*policy['compiler_variant']['changed_native']}
    if set(policy['server_overlays'])!=names:raise ValueError('unexpected/missing overlay')
    root=Path(policy['server_overlay_root']);args=[]
    for name in sorted(names):
        if name not in policy['source_sha256'] and name not in policy['native_sha256']:raise ValueError('unapproved overlay path')
        p=root/name
        if not p.resolve().is_relative_to(root.resolve()):raise ValueError('overlay path escapes root')
        expected=policy['source_sha256'].get(name,policy['native_sha256'].get(name))
        if policy['server_overlays'][name]!=expected or digest(p.read_bytes())!=expected:raise ValueError('overlay SHA differs: '+name)
        args+=['-v',str(p)+':/workspace/'+name+':ro']
    return args
