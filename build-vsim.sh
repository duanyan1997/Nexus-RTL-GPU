#!/usr/bin/env bash
# Input is a trusted, LF checkout of vdb 76418c0 with its gecko submodule.
set -euo pipefail
src=$(realpath "${1:?vdb checkout}")
assets=${NEXUS_ASSETS:-$HOME/.local/share/nexus-rtl-gpu}
patch=$(realpath "$(dirname "$0")/patches/vsim-76418c0-to-514a6b3.patch")
test -d "$assets/pin/lib"
test -f "$src/vsim/3rdparty/gecko/CMakeLists.txt"
mkdir "${2:?new build directory}"
work=$(realpath "$2")
mkdir "$work/source"
cp -a "$src/CMakeLists.txt" "$src/vsim" "$work/source/"
(cd "$work/source" && git apply --whitespace=error "$patch")
# Reproduce the line endings embedded in the frozen debug information.
# The LLDB-based vdb debugger is not a dependency of vsim-tool.
python3 - "$work/source" <<'PY'
from pathlib import Path
import sys
root = Path(sys.argv[1])
cmake = root/'CMakeLists.txt'
assert cmake.read_text().count('add_subdirectory(vdb)') == 1
cmake.write_text(cmake.read_text().replace('add_subdirectory(vdb)', ''))
for p in (root/'vsim').rglob('*'):
    if not p.is_file() or {'gecko','test'} & set(p.relative_to(root).parts):
        continue
    if p.name in ('PackedTypes.h','PackedTypes.cpp','bridge_nexus_seq.py','LoadSeq.cpp'):
        continue
    if p.relative_to(root).as_posix() in ('vsim/include/CMakeLists.txt','vsim/perf/perf/CMakeLists.txt'):
        continue
    if p.suffix in ('.td','.h','.cpp','.txt'):
        p.write_bytes(p.read_bytes().replace(b'\r\n',b'\n').replace(b'\n',b'\r\n'))
PY
image=sha256:0b1f2772fb2be24229172cdd24e86da4d19bc23889031912d7d94cd69b973d49
docker run --rm --network=none --user "$(id -u):$(id -g)" -v "$work:/fix" -v "$assets/pin:/pin:ro" \
  -e LD_LIBRARY_PATH=/pin/lib "$image" bash -euc '
    cmake -S /fix/source -B /fix/build -DCMAKE_PREFIX_PATH="/pin;/opt/nexus-toolchain" \
        -DMLIR_DIR=/pin/lib/cmake/mlir -DLLVM_DIR=/pin/lib/cmake/llvm \
        -DCIRCT_DIR=/pin/lib/cmake/circt -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_C_COMPILER=/opt/nexus-toolchain/bin/clang \
        -DCMAKE_CXX_COMPILER=/opt/nexus-toolchain/bin/clang++
    cmake --build /fix/build --target vsim-tool --parallel 4
    python3 /fix/source/vsim/test/runtime-driver.py /fix/build/bin/vsim-tool \
        /opt/nexus-toolchain/bin/clang /fix/source/vsim/test/runtime-driver.mlir
'
cd "$work/build/bin"
sha256sum -c <<'END'
fe0a422b6d44bcf5d8253b8566849748338924181665bdc2f046a05d4b94a444  vsim-tool
b14500fd5c854bebebc7684f840e94b001df8bfa64710017c85f0982c4d2940c  bridge_nexus_seq.py
END
echo "VSIM_BUILD_OK $work/build"
