"""Compile the real P7 split and unsplit K8 modules on the host CPU. No device access."""
import argparse
import ctypes as C
import csv
import json
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace

from demo import ROOT, SIM, REFERENCE, check, digest, preflight
from build7 import compare_modules, helpers
from stage8 import route
from plan7 import plan

FIXTURE = ROOT / "tests/k8"
SOURCE = SIM / "examples/user-multi-state-k8"
IR = "68d36621c4a4559c92378af2dc85a1e2504f3badf88e1d540c611741f84d249f"


def prepare():
    for name in ("case.json", "runtime.json", "design.ll"):
        expected = IR if name == "design.ll" else REFERENCE["multi_state_k8"][name]
        check(digest(FIXTURE / name) == expected, "K8 input drift: " + name)
    case = json.loads((FIXTURE / "case.json").read_bytes())
    frames = list(runpy.run_path(str(SOURCE / "stimulus.py"))["frames"]())
    check(frames == case["frames"] and len(frames) == 130, "stimulus drift")
    model = runpy.run_path(str(SOURCE / "model.py"))
    pre, post = model["model"](frames, len(frames))
    check((pre, post) == (case["expected_pre"], case["expected"]), "source vs model")
    check(model["model_coupled"](frames, len(frames))[0] != post, "insensitive stimulus")
    p, info = route(FIXTURE, case, "auto")
    check(info.get("groups") == 8, f"unexpected route {info}")
    # All eight updates now share a data input. One component must stay unsplit.
    coupled = p.ll
    for i in range(1, 8):
        op = f" = add i8 %{19 + 5*i}, %{1 + 2*i}"
        check(coupled.count(op) == 2, "coupling fixture drift")
        coupled = coupled.replace(op, f" = add i8 %{19 + 5*i}, %1")
    alt, why = plan(coupled, p.rt, case, offline=True)
    check(alt is None and why["reason"] == "one dependency component", "unsafe partition")
    device = p.module(False)
    check(device.count("define ptx_kernel void @vsim_replay(") == 1, "kernel entry")
    print("PLAN_OK 8 regions, coupled control -> original, GPU IR generated")
    return p


def compile_host(llvm, ir, signatures):
    module = llvm.parse_assembly(ir)
    module.verify()
    machine = llvm.Target.from_default_triple().create_target_machine()
    engine = llvm.create_mcjit_compiler(module, machine)
    engine.finalize_object()
    api = SimpleNamespace(engine=engine)
    for name, types in signatures.items():
        address = engine.get_function_address(name)
        check(address, "no symbol " + name)
        setattr(api, name, C.CFUNCTYPE(None, *types)(address))
    return api


def replay(p, trace=None):
    from llvmlite import binding as llvm
    llvm.initialize_native_target()
    llvm.initialize_native_asmprinter()
    ptr = C.c_void_p
    ports = [ptr] * (len(p.io) + len(p.oo))
    original = compile_host(llvm, p.ll + "\n" + helpers(p), {
        p.rt["step"]: ports, p.rt["eval"]: ports, "snapshot": [ptr], "restore": [ptr]})
    split = compile_host(llvm, p.module(True), {"run": [ptr]*4 + [C.c_uint32]})
    stats = {}
    compare_modules(p, original, split, stats)
    if trace:
        # One reset warm-up precedes the measured frames. K8 has one byte per output.
        from replay_gpu import pack_frames
        frames = p.case["frames"]
        src = C.create_string_buffer(pack_frames([frames[0], *frames], p.rt["inputs"]))
        n = len(frames) + 1
        out = C.create_string_buffer(n * 2 * p.no)
        split.run(src, out, C.create_string_buffer(p.ns), C.create_string_buffer(n*p.ns), n)
        names = [x["name"] for x in p.rt["outputs"]]
        with trace.open("x", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["frame", "reset", "phase", *names])
            for i, frame in enumerate(frames):
                for k, phase in enumerate(("expected_pre", "expected")):
                    offset = (2*(i+1)+k)*p.no
                    row = out.raw[offset:offset+p.no]
                    check(dict(zip(names, row, strict=True)) == p.case[phase][i], "trace mismatch")
                    writer.writerow([i, frame["reset"], ("pre", "post")[k], *row])
    print("REPLAY_OK 130 frames, 16640 output bits, state history matched, CPU only")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", action="store_true", help="generate both routes without JIT")
    parser.add_argument("--trace", type=Path, help="new CSV path for split CPU outputs")
    args = parser.parse_args()
    if not __debug__ or sys.version_info < (3, 12) or (args.plan and args.trace):
        parser.error("use Python 3.12+ with assertions, --trace requires execution")
    preflight()
    program = prepare()
    if not args.plan:
        replay(program, args.trace)
