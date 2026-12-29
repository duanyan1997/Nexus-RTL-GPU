#!/usr/bin/env bash
#SBATCH --partition=gpu
#SBATCH --gres=gpu:1
#SBATCH --cpus-per-task=1
#SBATCH --mem=16G
#SBATCH --time=00:05:00
#SBATCH --job-name=current-nexus
#SBATCH --output=%j-current-nexus.log
set -euo pipefail
cd "$SLURM_SUBMIT_DIR"
export PATH=$HOME/edatools-eda/bin:/usr/local/cuda-13.4/bin:$PATH
export CUDA_PATH=/usr/local/cuda-13.4
export LD_LIBRARY_PATH=/usr/local/cuda-13.4/lib64:${LD_LIBRARY_PATH:-}
python3 run_gpu_job.py
