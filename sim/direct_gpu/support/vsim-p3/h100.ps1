param(
    [Parameter(Mandatory)][ValidateSet('collect','submit')][string]$Action,
    [Parameter(Mandatory)][ValidatePattern('^nexus-p3-[a-z0-9-]{1,52}$')][string]$Run,
    [Parameter(Mandatory)][string]$Path
)
$ErrorActionPreference='Stop'
# Pin the two existing Slurm clients. Change only their server and allowed run prefix.
$base=Join-Path $PSScriptRoot '../vsim-p2-server'
$client=Join-Path $base "$Action.ps1"
$expected=Get-Content "$base/SHA256SUMS" | Where-Object { $_.EndsWith("  $Action.ps1") }
if(!$expected -or (Get-FileHash $client).Hash -ne $expected.Split(' ')[0]){throw 'client identity'}
$body=Get-Content -Raw $client
if(!$body.Contains("nexus-campus") -or !$body.Contains('^nexus-p2-')){throw 'client drift'}
$body=$body.Replace("nexus-campus","h100").Replace('^nexus-p2-','^nexus-p3-')
& ([scriptblock]::Create($body)) $Run $Path
