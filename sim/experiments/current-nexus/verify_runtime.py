"""Reject an old source tree or an unrelated Python/native import before work."""
import hashlib
import json
from pathlib import Path
from runtime_identity import check_loaded

ROOT=Path('/workspace')
policy=json.loads(Path('/study/nexus-runtime.json').read_text())
if policy.get('compiler_variant') is not None:
    from runtime_policy import verify_bundle_policy
    policy=verify_bundle_policy('/study')
snapshot=json.loads((ROOT/'source-snapshot.json').read_text())
if snapshot['git_head']!=policy['source_head']:
    raise RuntimeError('Nexus source version mismatch; no legacy fallback')
for name,sha in policy['source_sha256'].items():
    if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=sha:
        raise RuntimeError('Nexus source differs from pinned current version: '+name)
import nexus
from nexus._mlir._mlir_libs import _nexus
if Path(nexus.__file__).resolve()!=ROOT/'nexus/__init__.py':
    raise RuntimeError('Nexus Python imported from an unexpected tree')
if not Path(_nexus.__file__).resolve().is_relative_to(ROOT):
    raise RuntimeError('Nexus native extension imported from another tree')
expected_extension=ROOT/'mlir/build/tools/nexus/_mlir/_mlir_libs'/Path(_nexus.__file__).name
if Path(_nexus.__file__).resolve()!=expected_extension.resolve():
    raise RuntimeError('Nexus extension imported from a different build')
for relative,sha in policy['native_sha256'].items():
    p=ROOT/relative
    if not p.resolve().is_relative_to(ROOT) or hashlib.sha256(p.read_bytes()).hexdigest()!=sha:
        raise RuntimeError('Nexus native build differs from verified current runtime: '+relative)
check_loaded(ROOT,policy['native_sha256'],Path('/proc/self/maps').read_text())
print('CURRENT-NEXUS-VERIFIED '+json.dumps(dict(source_head=policy['source_head'],
    source_files=len(policy['source_sha256']),python=nexus.__file__,native=_nexus.__file__,
    native_sha256=hashlib.sha256(Path(_nexus.__file__).read_bytes()).hexdigest())),flush=True)
