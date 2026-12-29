#!/usr/bin/env bash
#SBATCH --partition=gpu
#SBATCH --gres=gpu:1
#SBATCH --cpus-per-task=2
#SBATCH --mem=8G
#SBATCH --time=00:20:00
#SBATCH --job-name=nexus-p3
set -euo pipefail
: "${SLURM_JOB_ID:?requires Slurm}"
: "${SLURM_JOB_GPUS:?missing Slurm GPU grant}"
cd "$SLURM_SUBMIT_DIR"
root=$PWD
dst="result-$SLURM_JOB_ID"
mkdir "$dst"
exec > >(tee "$dst/console.log") 2>&1
echo "SLURM_JOB_ID=$SLURM_JOB_ID SLURM_JOB_GPUS=$SLURM_JOB_GPUS"
scontrol show job -o "$SLURM_JOB_ID" > "$dst/allocation.log"
grep -Fq 'JobState=RUNNING' "$dst/allocation.log"
sha256sum --quiet -c inputs.sha256
cp inputs.sha256 build.json loads.txt "$dst/"
py=/usr/bin/python3
ptxas=/usr/local/cuda-13.0/bin/ptxas
echo 'daba837a68265cae38c832d13399b61dab811891de9b8914defddef143b849f2  /usr/local/cuda-13.0/bin/ptxas' | sha256sum -c
"$py" -V
"$ptxas" --version
sha256sum "$py" "$ptxas" > "$dst/tools.sha256"
nvidia-smi --query-gpu=name,uuid,driver_version,compute_cap --format=csv,noheader | tee "$dst/gpu.txt"
test "$(wc -l < "$dst/gpu.txt")" -eq 1
gpu=$(cut -d, -f2 "$dst/gpu.txt" | tr -d ' ')
arch=$(cut -d, -f4 "$dst/gpu.txt" | tr -d ' .')
[[ "$gpu" == GPU-* && "$arch" == 90 ]]
export CUDA_VISIBLE_DEVICES="$gpu"
export LD_LIBRARY_PATH="/usr/local/cuda-13.0/lib64:${LD_LIBRARY_PATH:-}"
export PYTHONPATH="$root"
while IFS= read -r n; do
    [[ $n =~ ^[a-z0-9][a-z0-9_-]*$ ]]
    d="$dst/$n"
    mkdir "$d"
    cp "$n"/{case.json,runtime.json} "$d/"
    "$ptxas" -arch=sm_90 --verbose "$n/device.ptx" -o "$d/device.cubin" 2>"$d/ptxas.log"
done < loads.txt
"$py" -B -u - "$dst" <<'PY'
import sys
from pathlib import Path
from replay_gpu import run
for n in Path('loads.txt').read_text().splitlines():
    folder=Path(sys.argv[1])/n
    print('BEGIN',n)
    run(folder,folder/'verified','GPU-45b62fbb-f294-7abc-2497-00019d0ecf5b',1,True)
    print('PASS',n)
PY
sha256sum --quiet -c inputs.sha256
cd "$dst"
find . -type f ! -name SHA256SUMS ! -name console.log -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS
sha256sum --quiet -c SHA256SUMS
echo P3_REPLAY_DONE
