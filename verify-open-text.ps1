$ErrorActionPreference = 'Stop'
$path = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::ReadLine()))
if (-not [IO.Path]::IsPathRooted($path) -or $path.Contains('"') -or -not [IO.File]::Exists($path)) { exit 1 }
$name = [IO.Path]::GetFileName($path)
$title = '^' + [regex]::Escape($name) + '(?:\s*[-\u2013\u2014]|$)'
if (Get-Process Notepad -ErrorAction SilentlyContinue | Where-Object MainWindowTitle -Match $title) { exit 2 }
Start-Process -FilePath (Join-Path ([Environment]::GetFolderPath('System')) 'notepad.exe') -ArgumentList ('"' + $path + '"')
$timer = [Diagnostics.Stopwatch]::StartNew()
do {
    if (Get-Process Notepad -ErrorAction SilentlyContinue | Where-Object MainWindowTitle -Match $title) { exit 0 }
    Start-Sleep -Milliseconds 150
} while ($timer.ElapsedMilliseconds -lt 6000)
exit 2
