param(
    [Parameter(Mandatory)][ValidatePattern('^nexus-p2-[a-z0-9-]{1,52}$')][string]$Run,
    [Parameter(Mandatory)][string]$Bundle
)
$ErrorActionPreference='Stop'
$server='nexus-campus'
$flags=@('-o','BatchMode=yes','-o','ConnectTimeout=7')
$h=(Get-FileHash -LiteralPath $Bundle -Algorithm SHA256).Hash.ToLowerInvariant()
$phase=ssh @flags $server "set -eu; mkdir -p $Run; cd $Run; if test -s submitted.job; then cat submitted.job; elif test -e launch.intent; then echo UNKNOWN; else echo READY; fi"
if($LASTEXITCODE){throw 'Remote state not observable'}
if($phase -match '^\d+$'){
    ssh @flags $server "cd $Run && echo '$h  inputs.tar.gz' | sha256sum -c --status && cat submitted.job"
    if($LASTEXITCODE){throw 'Cannot verify previous run'}
    exit 0
}
if($phase -ne 'READY'){throw 'Prior intent unresolved; do not resubmit'}
scp @flags $Bundle "${server}:$Run/$h.part"
if($LASTEXITCODE){throw 'Stage failed'}
$script=@'
set -eu
cd "$HOME"/__RUN__
exec 9>submit.lock
flock -n 9
test ! -e launch.intent
test ! -e submitted.job
test ! -e inputs.tar.gz
active=$(squeue -h -u "$USER")
test -z "$active"
printf '%s  %s\n' __HASH__ __HASH__.part | sha256sum -c
mv __HASH__.part inputs.tar.gz
tar -xzf inputs.tar.gz
sha256sum --quiet -c inputs.sha256
bash -n job.sh
(set -C; date -Iseconds > launch.intent)
job=$(sbatch --parsable --chdir="$PWD" --output="$PWD/slurm-%j.log" job.sh)
printf '%s\n' "$job" > submitted.job
echo "P2_SUBMITTED $job"
'@.Replace('__RUN__',$Run).Replace('__HASH__',$h)
$script.Replace("`r",'') | ssh @flags $server 'tr -d "\r" | bash -s'
if($LASTEXITCODE){throw 'Inspect this run and Slurm; do not submit again without status'}
