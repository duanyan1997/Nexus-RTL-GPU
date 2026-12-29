"""Select a four-state reference from actual IR; never silently downgrade it."""
import hashlib
import json
from pathlib import Path, PurePosixPath
import re


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def integer_division_requirements(module):
    from nexus._mlir.ir import IntegerType
    widths = set()

    def visit(op):
        op = op.operation
        if op.name == 'comb.divu':
            if len(op.results) != 1:
                raise ValueError('unexpected unsigned division result')
            widths.add(IntegerType(op.results[0].type).width)
        for region in op.regions:
            for block in region.blocks:
                for child in block.operations:
                    visit(child)

    visit(module)
    return dict(unsigned_division_widths=sorted(widths))


def relative(name):
    p = PurePosixPath(name)
    if not name or '\\' in name or ':' in name or p.is_absolute() or any(x in ('', '.', '..') for x in name.split('/')):
        raise ValueError('invalid reference package path')
    return p


def verify_package(package, pin):
    for name, digest in pin['metadata_sha256'].items():
        path = package / relative(name)
        if path.is_symlink() or sha(path) != digest:
            raise ValueError('reference metadata changed: ' + name)
    manifest = json.loads((package / 'tool-manifest.json').read_text(encoding='utf-8'))
    build = json.loads((package / 'build.json').read_text(encoding='utf-8'))
    if not manifest or manifest != build['tools']:
        raise ValueError('reference build/installed manifest mismatch')
    prefix = package / 'toolchain'
    if prefix.is_symlink():
        raise ValueError('reference toolchain symlink')
    actual = set()
    for path in prefix.rglob('*'):
        if path.is_symlink():
            raise ValueError('reference package symlink: ' + str(path))
        if path.is_file():
            actual.add(path.relative_to(prefix).as_posix())
    if actual != set(manifest):
        raise ValueError('reference installed file set changed')
    for name, digest in manifest.items():
        path = prefix / relative(name)
        if not re.fullmatch('[0-9a-f]{64}', digest) or sha(path) != digest:
            raise ValueError('reference installed file changed: ' + name)
    if not {'bin/iverilog', 'bin/vvp'} <= set(manifest):
        raise ValueError('reference compiler/runtime pair missing')
    return prefix


def freeze_reference(reference, work):
    if 'package' not in reference:
        return
    verify_reference(reference)
    dest = Path(work) / 'reference-tool'
    dest.mkdir(exist_ok=False)
    for name in reference['pin']['metadata_sha256']:
        target = dest / relative(name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((reference['package'] / name).read_bytes())
    verify_reference(reference)


def select_reference(requirements, work, image, *, home=None, registry_path=None):
    home = Path.home() if home is None else Path(home)
    if not isinstance(requirements, dict) or set(requirements) != {'unsigned_division_widths'}:
        raise ValueError('missing/unknown reference requirements')
    widths = requirements['unsigned_division_widths']
    if not isinstance(widths, list) or any(type(w) is not int or w < 1 for w in widths) or widths != sorted(set(widths)):
        raise ValueError('invalid unsigned division widths')
    host = home / 'edatools-eda/bin'
    if not any(w > 64 for w in widths):
        return dict(compiler=[str(host / 'iverilog')], runtime=[str(host / 'vvp')],
                    tools=dict(iverilog=host / 'iverilog', vvp=host / 'vvp'),
                    metadata=dict(source='IVERILOG', gate='IVERILOG', profile='HOST_IVERILOG_FOUR_STATE', requirements=requirements))
    registry_path = Path(registry_path) if registry_path else Path(__file__).with_name('iverilog-tool.json')
    pin = json.loads(registry_path.read_text(encoding='utf-8'))
    if pin.get('schema') != 1 or pin.get('name') != 'iverilog13-wide-div' or pin.get('container_prefix') != '/opt/nexus-iverilog-wide':
        raise ValueError('unsupported reference tool registry')
    if not {'build.json', 'tool-manifest.json'} <= set(pin['metadata_sha256']):
        raise ValueError('unlocked reference build metadata')
    package = home / relative(pin['server_relative_path'])
    prefix = verify_package(package, pin)
    work = Path(work).absolute()
    target = pin['container_prefix']
    cmd = ['podman', 'run', '--rm', '--network', 'none', '--user', '0:0',
           '-v', str(prefix) + ':' + target + ':ro', '-v', str(work) + ':' + str(work),
           '-w', str(work), str(image)]
    return dict(compiler=cmd + [target + '/bin/iverilog'], runtime=cmd + [target + '/bin/vvp'],
                tools=dict(iverilog=prefix / 'bin/iverilog', vvp=prefix / 'bin/vvp'),
                metadata=dict(source='IVERILOG', gate='IVERILOG', profile='IVERILOG13_WIDE_DIV_FIXED_FOUR_STATE',
                              requirements=requirements, registry_sha256=sha(registry_path), registry=pin,
                              container_image_id=str(image),compiler_command=cmd+[target+'/bin/iverilog'],
                              runtime_command=cmd+[target+'/bin/vvp']),
                package=package, pin=pin)


def verify_reference(reference):
    if 'package' in reference:
        verify_package(reference['package'], reference['pin'])


def verify_frozen_reference(work):
    work=Path(work)
    emit=json.loads((work/'emit.json').read_text(encoding='utf-8'))
    meta=json.loads((work/'reference-backend.json').read_text(encoding='utf-8'))
    requirements=emit['reference_requirements']
    widths=requirements['unsigned_division_widths']
    if (meta['source']!='IVERILOG' or meta['gate']!='IVERILOG' or meta['requirements']!=requirements
        or not isinstance(widths,list) or widths!=sorted(set(widths))
        or any(type(w) is not int or w<1 for w in widths)):
        raise ValueError('frozen four-state requirements differ')
    if not any(w>64 for w in widths):
        if meta['profile']!='HOST_IVERILOG_FOUR_STATE':raise ValueError('unexpected host reference profile')
        return
    if meta['profile']!='IVERILOG13_WIDE_DIV_FIXED_FOUR_STATE':raise ValueError('wide four-state reference missing')
    pin=json.loads((work/'iverilog-tool.json').read_text(encoding='utf-8'))
    if pin!=meta['registry'] or sha(work/'iverilog-tool.json')!=meta['registry_sha256']:
        raise ValueError('frozen reference registry differs')
    assets=work/'reference-tool'
    for name,digest in pin['metadata_sha256'].items():
        if sha(assets/relative(name))!=digest:raise ValueError('frozen reference metadata differs: '+name)
    manifest=json.loads((assets/'tool-manifest.json').read_text(encoding='utf-8'))
    build=json.loads((assets/'build.json').read_text(encoding='utf-8'))
    tools=json.loads((work/'tools.json').read_text(encoding='utf-8'))
    if build['tools']!=manifest or any(tools[n]['sha256']!=manifest['bin/'+n] for n in ['iverilog','vvp']):
        raise ValueError('actual reference tool identity differs from frozen build')
