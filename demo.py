"""Validate the checkout or prepare two Nexus designs from source without submitting jobs."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parent
SIM = ROOT / "sim"
P8 = SIM / "direct_gpu/p8"
sys.path.insert(0, str(P8))
import flow8
from case_contract import load_stimulus

EXAMPLES = ("user-multi-state-k8", "user-memory-w3")
STIMULI = [SIM / "examples" / name / "stimulus.json" for name in EXAMPLES]
REFERENCE = json.loads((ROOT / "tests/reference-8092.json").read_bytes())


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def preflight():
    hashes = flow8.sources()
    for manifest in (SIM / "direct_gpu/support").glob("*/SHA256SUMS"):
        for line in manifest.read_text().splitlines():
            expected, name = line.split("  ", 1)
            check(digest(manifest.parent / name) == expected, f"Source drift: {name}")
    variant = json.loads((SIM / "runtime-variants/d7d225c-minfix-scc2.json").read_bytes())
    for path, key in (("nexus-runtime.json", "base_policy_sha256"),
                      (variant["patch_path"], "patch_sha256"),
                      (variant["build_receipt_path"], "build_receipt_sha256")):
        check(hashes[path] == variant[key], f"Variant drift: {path}")
    for stimulus in STIMULI:
        request, files = load_stimulus(stimulus)
        check(request["entry"] in REFERENCE, f"Unexpected design: {stimulus}")
        check(all(f.is_file() for f, _ in files), f"Missing input: {stimulus}")
        print("INPUT_OK", request["entry"], request["target_cycles"], "target cycles")
    print("PREFLIGHT_OK", len(hashes), "source and setup files", flush=True)


def verify(work):
    root = flow8.windows(work)
    stage = root / "stage"
    ready = json.loads((root / "ready.json").read_bytes())
    check(ready["sources"] == flow8.sources(), "Sources changed after preparation")
    check(digest(root / "cpu/c000/cpu/design.ll") == digest(ROOT / "tests/k8/design.ll"),
          "K8 LLVM differs from the portable example")
    check(digest(stage / "lowering.json") == ready["lowering"], "Stage manifest changed")
    payload = flow8.bundle([root / "cpu"], stage, False)
    seen = set()
    for key in payload["loads.txt"].decode().splitlines():
        case = json.loads(payload[key + "/case.json"])
        top = case["top"]
        check(top not in seen and top in REFERENCE, f"Unexpected or duplicate design: {top}")
        seen.add(top)
        expected = REFERENCE[top]
        check(len(case["frames"]) == expected["frames"], f"Frame count: {top}")
        for name in ("case.json", "runtime.json", "device.ptx"):
            actual = hashlib.sha256(payload[key + "/" + name]).hexdigest()
            check(actual == expected[name], f"Mismatch: {top}/{name}")
        print("BUILD_MATCH", top, len(case["frames"]), "frames")
    check(seen == set(REFERENCE), "Missing design")
    print("DEMO_OK 2 designs, 6 matching files. No GPU job submitted.")
    print("WORK", work)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--prepare", action="store_true", help="Build both designs using the provisioned Linux toolchain")
    action.add_argument("--check-work", metavar="WSL_PATH", help="Recheck an existing demo work directory")
    args = parser.parse_args()
    if not __debug__ or sys.version_info < (3, 12):
        parser.error("Use Python 3.12+ with assertions enabled")
    preflight()
    if not (args.prepare or args.check_work):
        return
    if sys.platform not in ("win32", "linux"):
        parser.error("The build driver requires Linux or Windows with WSL Ubuntu")
    if args.prepare:
        work = "/var/tmp/nexus-demo-" + uuid.uuid4().hex
        print("WORK", work, flush=True)
        subprocess.run([sys.executable, "-B", P8 / "flow8.py", "--work", work,
                        "--backend", "auto", "--repeats", "3", "--stimulus", *STIMULI],
                       check=True, cwd=ROOT)
    else:
        work = args.check_work
    verify(work)


if __name__ == "__main__":
    main()
