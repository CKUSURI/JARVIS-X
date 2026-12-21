$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$action = [Console]::ReadLine()
if ($action -cnotin @('play','pause','next','previous','status')) { exit 1 }
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$managerType = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType=WindowsRuntime]
$propertiesType = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties, Windows.Media.Control, ContentType=WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethodDefinition -and
    $_.GetParameters().Length -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
function Await-WinRT($Operation, [type]$ResultType) {
    $task = $asTask.MakeGenericMethod($ResultType).Invoke($null, @($Operation))
    if (-not $task.Wait(2500)) { throw 'WinRT operation timed out' }
    return $task.Result
}
$manager = Await-WinRT ($managerType::RequestAsync()) $managerType
$session = $manager.GetCurrentSession()
if (-not $session) {
    @{status = 'missing'} | ConvertTo-Json -Compress
    exit 0
}
function Read-MediaState($Current) {
    $properties = Await-WinRT ($Current.TryGetMediaPropertiesAsync()) $propertiesType
    $info = $Current.GetPlaybackInfo()
    @{playback = [string]$info.PlaybackStatus; title = [string]$properties.Title;
      artist = [string]$properties.Artist; album = [string]$properties.AlbumTitle}
}
$before = Read-MediaState $session
if ($action -eq 'status') {
    @{status = 'ok'; playback = $before.playback; title = $before.title} | ConvertTo-Json -Compress
    exit 0
}
$pending = switch ($action) {
    'play' { $session.TryPlayAsync() }
    'pause' { $session.TryPauseAsync() }
    'next' { $session.TrySkipNextAsync() }
    'previous' { $session.TrySkipPreviousAsync() }
}
$sent = Await-WinRT $pending ([bool])
$verified = $false
$after = $before
if ($sent) {
    for ($i = 0; $i -lt 6 -and -not $verified; $i++) {
        Start-Sleep -Milliseconds 180
        $after = Read-MediaState $session
        $verified = switch ($action) {
            'play' { $after.playback -eq 'Playing' }
            'pause' { $after.playback -eq 'Paused' }
            default { $after.title -cne $before.title -or $after.artist -cne $before.artist -or $after.album -cne $before.album }
        }
    }
}
@{status = $(if ($verified) {'ok'} else {'unconfirmed'}); playback = $after.playback; title = $after.title} |
    ConvertTo-Json -Compress
