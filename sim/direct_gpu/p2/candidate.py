"""Isolated P2 CPU candidate for source-derived, frozen cases without external images."""
import json
from pathlib import Path
from . import signed_unit, invalid_bundle
from prepare_rtl import prepare,require

def specialize(source,case,ones=False):
    text,arithmetic=signed_unit.rewrite(source,case)
    text,bundles=invalid_bundle.rewrite(text,case,ones)
    return text,dict(signed_unit=arithmetic,invalid_bundle=bundles)

def run(folder,ones=False):
    """Run on a fresh output directory, preserving the parent's original source and expectations."""
    folder=Path(folder).resolve()
    case_bytes=(folder/'case.json').read_bytes()
    case=json.loads(case_bytes)
    images=(folder/'memory-images.json').read_bytes()
    require(json.loads(images)==[],'P2 isolated runner expects no memory images')
    text,proofs=specialize((folder/'source.circt').read_text(),case,ones)
    dest=folder/('ones' if ones else 'zeros')
    dest.mkdir()
    (dest/'case.json').write_bytes(case_bytes)
    (dest/'memory-images.json').write_bytes(images)
    (dest/'source.circt').write_text(text)
    (dest/'p2.json').write_text(json.dumps(proofs,sort_keys=True,indent=2)+'\n')
    prepare(dest,ones)
    return dest
