"""Inspect local CPU build prerequisites on Linux. No SSH or device checks."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import demo
from demo import SIM, check, digest
import build as b
from prepare import VARIANT, POLICY, CANDIDATE, BRIDGE
from reference_tool import verify_package
from runtime_policy import resolve_runtime, overlay_mounts


def nexus():
    snapshot = json.loads((b.SOURCE / "source-snapshot.json").read_bytes())
    check(snapshot["git_head"] == b.LOCK["source_head"], "source version")
    for section in ("source_sha256", "native_sha256"):
        for name, expected in b.LOCK[section].items():
            check(digest(b.SOURCE / name) == expected, "source/native drift " + name)
    check((b.SOURCE / ".venv-new/bin/python").is_symlink() or
          (b.SOURCE / ".venv-new/bin/python").is_file(), "missing container Python")


def scc2():
    policy, assets = resolve_runtime(SIM, b.SOURCE, VARIANT)
    from hashlib import sha256
    check(sha256(assets["nexus-runtime.json"]).hexdigest() == POLICY, "runtime identity")
    overlay_mounts(dict(policy, server_overlay_root=str(b.ASSETS / VARIANT)))


def llvm():
    from qualify import tools
    tools()
    for tool in ("llc", "opt"):
        subprocess.run([b.LLVM/tool, "--version"], check=True, stdout=subprocess.DEVNULL)


def image(identity):
    actual = subprocess.check_output(["docker", "image", "inspect", identity, "--format", "{{.Id}}"],
                                     text=True, timeout=30).strip()
    check(actual == identity, "image identity " + identity)


def main():
    if not __debug__ or sys.version_info < (3, 12) or sys.platform != "linux":
        raise SystemExit("Use Linux Python 3.12+ with assertions enabled")
    print("NEXUS_ASSETS", b.ASSETS)
    failed = []
    checks = {
        "repo": demo.preflight,
        "host": lambda: check(all(shutil.which(x) for x in ("git", "gcc", "docker")),
                              "install Git, GCC and Docker CLI"),
        "nexus": nexus, VARIANT: scc2, "llvm/bin": llvm, "pin/lib": b.verify_pin,
        "vsim/bin/vsim-tool": lambda: check(digest(b.BIN/"vsim-tool") == CANDIDATE, "binary drift"),
        "vsim/bin/bridge_nexus_seq.py": lambda: check(digest(b.BIN/"bridge_nexus_seq.py") == BRIDGE, "bridge drift"),
        "iverilog": lambda: verify_package(b.PACKAGE, json.loads((SIM/"runner/iverilog-tool.json").read_bytes())),
        "capture image": lambda: image(b.LOCK["wsl_image"]),
        "lower image": lambda: image(b.LOWER_IMAGE),
    }
    for name, test in checks.items():
        try:
            test()
        except Exception as exc:
            failed.append(name)
            print("FAIL", name, str(exc) or type(exc).__name__)
        else:
            print("OK", name)
    if failed:
        raise SystemExit("Missing or changed prerequisites. See docs/RUN.md")
    print("DOCTOR_OK local files and images only")


if __name__ == "__main__":
    main()
