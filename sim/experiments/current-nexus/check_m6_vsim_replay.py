"""Compare two-phase CPU VSim samples against the frozen M5 source reference."""

import ctypes
import json
from pathlib import Path
import subprocess
import sys

from observable_bits import compare_rows, validate_row


def check_case(folder, clang):
    case = json.loads((folder / "case.json").read_text())
    runtime = json.loads((folder / "runtime.json").read_text())
    inputs, outputs = runtime["inputs"], runtime["outputs"]
    for name, ports in (("inputs", inputs), ("outputs", outputs)):
        assert {p["name"]: p["width"] for p in ports} == case[name], name
    library = folder / "design.so"
    subprocess.run([clang, "-O2", "-fPIC", "-shared", "-Wno-override-module",
                    folder / "design.ll", "-o", library], check=True)
    loaded = ctypes.CDLL(str(library))
    step, evaluate = (getattr(loaded, runtime[name]) for name in ("step", "eval"))
    args = [ctypes.create_string_buffer(port["bytes"]) for port in inputs + outputs]
    for function in (step, evaluate):
        function.argtypes = [ctypes.c_void_p] * len(args)
        function.restype = None

    def drive(frame):
        assert set(frame) == set(case["inputs"])
        for port, buf in zip(inputs, args[:len(inputs)], strict=True):
            value = frame[port["name"]]
            assert type(value) is int and 0 <= value < 1 << port["width"]
            buf.raw = value.to_bytes(port["bytes"], "little")

    def sample(function):
        function(*args)
        return {port["name"]: int.from_bytes(buf.raw, "little")
                for port, buf in zip(outputs, args[len(inputs):], strict=True)}

    if case["reset_warmup"]:
        drive(case["frames"][0])
        sample(step)
    before, after = [], []
    for frame in case["frames"]:
        drive(frame)
        before.append(sample(step))
        after.append(sample(evaluate))

    layouts = case["output_layouts"]
    summary = {}
    for phase, expected, actual in (("before", case["expected_pre"], before),
                                    ("after", case["expected"], after)):
        differences = compare_rows(actual, expected, layouts)
        defined_bits = sum(sum(mask.bit_count() for mask in validate_row(row, layouts)[1].values())
                           for row in expected)
        summary[phase] = {"samples": len(actual), "defined_bits": defined_bits,
                          "differences": differences}
        print(f"{folder.name} {phase}: samples={len(actual)} bits={defined_bits} "
              f"differences={len(differences)}", flush=True)
    (folder / "cpu-trace.json").write_text(json.dumps({"before": before, "after": after}) + "\n")
    (folder / "cpu-replay.json").write_text(json.dumps(summary, indent=2) + "\n")
    return any(phase["differences"] for phase in summary.values())


if __name__ == "__main__":
    root = Path(sys.argv[1])
    failures = [check_case(root / name, sys.argv[2]) for name in ("tiny", "mem")]
    raise SystemExit(any(failures))
