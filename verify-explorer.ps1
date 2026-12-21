$ErrorActionPreference = 'Stop'
$target = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::ReadLine()))
if (-not $target -or -not [IO.Path]::IsPathRooted($target)) { exit 1 }
$target = [IO.Path]::GetFullPath($target)
$shell = New-Object -ComObject Shell.Application
$shell.Explore($target)
$limit = [Diagnostics.Stopwatch]::StartNew()
do {
    foreach ($window in $shell.Windows()) {
        try {
            if ([IO.Path]::GetFileName($window.FullName) -ine 'explorer.exe') { continue }
            $current = $window.Document.Folder.Self.Path
            if ($current -and $current.TrimEnd('\') -ieq $target.TrimEnd('\')) { exit 0 }
        } catch { continue }
    }
    Start-Sleep -Milliseconds 150
} while ($limit.Elapsed.TotalSeconds -lt 7)
exit 2
