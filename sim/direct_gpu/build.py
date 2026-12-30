"""Pinned CPU-only Docker preparation and lowering from the current design."""
from hashlib import file_digest, sha256
import json, os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(ROOT / "runner"), str(ROOT / "experiments/current-nexus")]
from command_process import run_checked

ASSETS = Path(os.environ.get("NEXUS_ASSETS", Path.home()/".local/share/nexus-rtl-gpu"))
if not ASSETS.is_absolute() or ":" in str(ASSETS):
    raise ValueError("NEXUS_ASSETS must be an absolute Linux path without ':'")
LLVM = ASSETS / "llvm/bin"
SOURCE = ASSETS / "nexus"
PACKAGE = ASSETS / "iverilog"
LOWER_IMAGE = "sha256:0b1f2772fb2be24229172cdd24e86da4d19bc23889031912d7d94cd69b973d49"
LOCK = json.loads((ROOT / "nexus-runtime.json").read_text())
BIN = ASSETS / "vsim/bin"
PIN = ASSETS / "pin"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def verify_pin():
    libs = sorted((PIN/"lib").glob("*.so*"))
    body = "".join(f"{digest(p)}  {p.name}\n" for p in libs).encode()
    require(len(libs)==582 and sha256(body).hexdigest()==
            "580cf4dd944f098465fce16cfb0d8f4189b721f94e2f7d083d4c7b9b5042e333",
            f"VSim dependency mismatch: {PIN}/lib")


def container(work, label, command, names, lower=False, *, variant=None):
    args = ["docker", "run", "--rm", "--network=none", "--user", "0", "--ulimit", "core=0"]
    mounts = [(ROOT, "study")] if not variant else []
    if not lower:
        verify_pin()
        mounts += [(SOURCE, "workspace"), (PIN, "pin"), (BIN, "vsim")]
        args += ["-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "PYTHONPATH=/workspace:/workspace/mlir/build/tools",
                 "-e", "LD_LIBRARY_PATH=/workspace/mlir/build/lib:/workspace/mlir/build/tools/nexus/_mlir/_mlir_libs:/opt/nexus-toolchain/lib"]
    for path, target in mounts:
        require(path.is_dir(), f"missing {path}")
        args += ["-v", f"{path}:/{target}:ro"]
    if variant:
        from runtime_policy import resolve_runtime, overlay_mounts
        policy, assets = resolve_runtime(ROOT, SOURCE, variant)
        overlay = ASSETS / variant
        args += overlay_mounts(dict(policy, server_overlay_root=str(overlay)))
        for file, data in assets.items():
            path = work/"identity"/file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        args += ["-v", f"{work/'identity'}:/study:ro"]
        for subdir in ("runner", "experiments", "direct_gpu", "benchmarks"):
            (work/"identity"/subdir).mkdir(exist_ok=True)
            args += ["-v", f"{ROOT/subdir}:/study/{subdir}:ro"]
        args += ["-e", "PYTHONPATH=/workspace:/workspace/mlir/build/tools:/study/runner:/study/experiments/current-nexus"]
        from reference_tool import verify_package
        package = PACKAGE
        pin = json.loads((ROOT/"runner/iverilog-tool.json").read_bytes())
        args += ["-v", f"{verify_package(package, pin)}:{pin['container_prefix']}:ro"]
    args += ["-v", f"{work}:/out", "-w", "/out", LOWER_IMAGE if lower else LOCK["wsl_image"],
             "bash", "-euc", command, label, *names]
    run_checked(args, work=work, receipt_name=label, timeout=3600, check=True)
