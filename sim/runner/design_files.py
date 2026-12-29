"""Load bundled Python sources and preserve memory-initialization files."""
import builtins
import hashlib
import importlib
import importlib.util
from pathlib import Path
import re
import sys


def load_design(bundle,relative):
    bundle=Path(bundle).resolve();source=(bundle/relative).resolve()
    if not source.is_relative_to(bundle) or not source.is_file() or source.suffix!='.py':raise ValueError('missing Python source within bundle')
    base=source.parent
    while base.is_relative_to(bundle) and (base/'__init__.py').is_file():base=base.parent
    packaged=base!=source.parent or source.parent!=bundle
    if not packaged:
        sys.path.insert(0,str(bundle))
        name='nexus_user_'+hashlib.sha256(str(source).encode()).hexdigest()[:16]
        if name in sys.modules:module=sys.modules[name]
        else:
            spec=importlib.util.spec_from_file_location(name,source)
            module=importlib.util.module_from_spec(spec);sys.modules[name]=module
            # Sibling imports must reuse this bundle's exact module objects,
            # without replacing global/stdlib names in sys.modules.
            def bundled_import(import_name,globals=None,locals=None,fromlist=(),level=0):
                if level==0 and import_name.isidentifier() and (bundle/(import_name+'.py')).is_file():
                    return load_design(bundle,import_name+'.py')
                return builtins.__import__(import_name,globals,locals,fromlist,level)
            module.__dict__['__builtins__']=dict(vars(builtins),__import__=bundled_import)
            spec.loader.exec_module(module)
    else:
        if base==source.parent:base=bundle  # namespace packages without __init__.py
        sys.path[:0]=[str(base),str(bundle)]
        parts=list(source.relative_to(base).with_suffix('').parts)
        if parts[-1]=='__init__':parts.pop()
        module=importlib.import_module('.'.join(parts))
    if Path(module.__file__).resolve()!=source:raise ValueError('user module resolved outside its frozen source path')
    return module


TASK=re.compile(r'\$(readmem[hb])\s*\(\s*"([^"\\\n]+)"\s*,')
def relocate(text,destination):
    destination=Path(destination)
    if len(re.findall(r'\$readmem[hb]\s*\(',text))!=len(list(TASK.finditer(text))):
        raise ValueError('memory initialization requires a literal path')
    manifest={}
    def replace(match):
        source=Path(match[2]);data=source.read_bytes();sha=hashlib.sha256(data).hexdigest()
        relative='memory-init/'+sha+('.hex' if match[1]=='readmemh' else '.bin')
        target=destination/relative;target.parent.mkdir(parents=True,exist_ok=True)
        if target.exists() and target.read_bytes()!=data:raise ValueError('memory image collision')
        target.write_bytes(data)
        manifest[relative]=dict(path=relative,sha256=sha,bytes=len(data),declared=str(source))
        return '$'+match[1]+'("'+relative+'",'
    return TASK.sub(replace,text),list(manifest.values())
