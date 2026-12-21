param([string]$Python, [string]$State = 'state')
$ErrorActionPreference = 'Stop'
if (-not $Python) {
    $Python = Join-Path $PSScriptRoot '..\experiments\python\cpython-3.10.22-windows-x86_64-none\python.exe'
}
$Python = (Resolve-Path -LiteralPath $Python).Path
if ($State -notmatch '^[A-Za-z0-9_-]+$') {
    throw 'State must be a directory name with letters, digits, hyphens or underscores.'
}
$arguments = '-X utf8 "{0}" --state {1} guard' -f (Join-Path $PSScriptRoot 'jarvis.py'), $State
$process = Start-Process -FilePath $Python -ArgumentList $arguments -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru
"JARVIS guard PID $($process.Id)"
