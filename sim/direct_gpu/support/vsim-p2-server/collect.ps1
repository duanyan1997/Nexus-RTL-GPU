param(
    [Parameter(Mandatory)][ValidatePattern('^nexus-p2-[a-z0-9-]{1,52}$')][string]$Run,
    [Parameter(Mandatory)][string]$OutDirectory
)
$ErrorActionPreference='Stop'
$flags=@('-o','BatchMode=yes','-o','ConnectTimeout=7')
$server='nexus-campus'
$script=@'
set -euo pipefail
cd "$HOME"/__RUN__
exec 8>collect.lock
flock -n 8
j=$(cat submitted.job)
[[ "$j" =~ ^[0-9]+$ ]]
rec=$(sacct -X -n -P -j "$j" -o JobID,State,ExitCode,ElapsedRaw,AllocTRES,NodeList,Start,End)
[[ "$rec" == "$j|"* && "$rec" != *$'\n'* ]]
state=$(cut -d'|' -f2 <<<"$rec")
echo "PARENT $rec"
case "$state" in
 COMPLETED|FAILED|CANCELLED*|TIMEOUT|OUT_OF_MEMORY|NODE_FAIL) ;;
 *) exit 3 ;;
esac
if test ! -f "receipt-$j.tgz"; then
    dir="result-$j"
    if test "$state" = COMPLETED; then
        [[ "$rec" == "$j|COMPLETED|0:0|"* ]]
        sha256sum --quiet -c inputs.sha256
        (cd "$dir" && sha256sum --quiet -c SHA256SUMS)
    fi
    printf '%s\n' "$rec" > "parent-$j.psv"
    tar -czf "receipt-$j.partial" "parent-$j.psv" launch.intent submitted.job inputs.tar.gz "slurm-$j.log" "$dir"
    mv "receipt-$j.partial" "receipt-$j.tgz"
fi
sha256sum "receipt-$j.tgz"
'@.Replace('__RUN__',$Run)
$reply=$script.Replace("`r",'') | ssh @flags $server 'tr -d "\r" | bash -s'
$rc=$LASTEXITCODE
$reply
if($rc -eq 3){throw 'Not terminal; query the same job later'}
if($rc -ne 0){throw 'Cannot establish receipt status'}
if($reply[-1] -notmatch '^([0-9a-f]{64})  (receipt-[0-9]+\.tgz)$'){throw 'Missing archive identity'}
$sha=$Matches[1]
$name=$Matches[2]
$file=Join-Path $OutDirectory $name
if(!(Test-Path -LiteralPath $OutDirectory -PathType Container)){throw 'Output directory missing'}
if(!(Test-Path -LiteralPath $file)){
    scp @flags "${server}:$Run/$name" "$file.partial"
    if($LASTEXITCODE){throw 'Incomplete download'}
    if((Get-FileHash -LiteralPath "$file.partial").Hash -ne $sha){throw 'Download digest mismatch'}
    Move-Item -LiteralPath "$file.partial" -Destination $file
}
if((Get-FileHash -LiteralPath $file).Hash -ne $sha){throw 'Wrong local receipt'}
Write-Output "RECEIPT_VERIFIED $file"
if($reply[0] -notmatch '^PARENT \d+\|COMPLETED\|0:0\|'){throw 'Failure evidence only'}
