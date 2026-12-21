param(
    [string]$RuntimeRoot = (Join-Path $env:USERPROFILE 'Desktop\bat\jarvis'),
    [switch]$CheckVoice,
    [switch]$CheckVoiceCommand,
    [switch]$CheckScreen,
    [ValidateSet('small', 'medium', 'off')]
    [string]$WhisperGpuModel = 'small'
)

$ErrorActionPreference = 'Stop'
$runtime = (Resolve-Path -LiteralPath $RuntimeRoot).Path
$qtPython = Join-Path $runtime '.venv\Scripts\python.exe'
$env:JARVIS_WHISPER_PYTHON = Join-Path $runtime '.venv_stt\Scripts\python.exe'
$env:JARVIS_WHISPER_MODEL = Join-Path $runtime 'models\faster-whisper-small'
$env:JARVIS_WHISPER_GPU_MODEL = $null
$nvidia = Join-Path $PSScriptRoot 'state\whisper-gpu\nvidia'
if ($WhisperGpuModel -ne 'off' -and
    (Test-Path -LiteralPath (Join-Path $nvidia 'cublas\bin\cublas64_12.dll') -PathType Leaf -ErrorAction SilentlyContinue) -and
    (Test-Path -LiteralPath (Join-Path $nvidia 'cudnn\bin\cudnn64_9.dll') -PathType Leaf -ErrorAction SilentlyContinue)) {
    $gpuModel = Join-Path $runtime "models\faster-whisper-$WhisperGpuModel"
    if (Test-Path -LiteralPath (Join-Path $gpuModel 'model.bin') -PathType Leaf -ErrorAction SilentlyContinue) {
        $env:JARVIS_WHISPER_GPU_MODEL = $gpuModel
    }
}
$env:JARVIS_HARDWARE_PYTHON = $qtPython
$env:JARVIS_VOSK_MODEL = Join-Path $runtime 'vosk-model-small-ru-0.22'
$arguments = @('-B', '-X', 'utf8', (Join-Path $PSScriptRoot 'hud.py'))
if ($CheckVoiceCommand) {
    & $qtPython -B -X utf8 (Join-Path $PSScriptRoot 'verify_voice_command.py')
    exit $LASTEXITCODE
}
if ($CheckVoice) {
    & $qtPython @arguments --check-voice
    exit $LASTEXITCODE
}

if (-not (Test-Path -LiteralPath $qtPython -PathType Leaf)) {
    throw 'The configured PySide6 Python was not found.'
}

function Test-LocalOllama {
    try {
        $null = Invoke-RestMethod 'http://127.0.0.1:11434/api/tags' -TimeoutSec 2 -ErrorAction Stop
        return $true
    } catch {
        return $false
    }
}

if (-not (Test-LocalOllama)) {
    $ollama = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe'
    try {
        if (-not (Test-Path -LiteralPath $ollama -PathType Leaf)) {
            Write-Warning 'Ollama was not found. Local Windows commands remain available.'
        } elseif (-not (Get-Process -Name ollama -ErrorAction SilentlyContinue)) {
            $env:OLLAMA_NO_CLOUD = '1'
            Start-Process -FilePath $ollama -ArgumentList 'serve' -WindowStyle Hidden
        } else {
            Write-Warning 'Ollama is running but did not answer. Local Windows commands remain available.'
        }
    } catch {
        Write-Warning 'Ollama could not be started. Local Windows commands remain available.'
    }
}

if ($CheckScreen) {
    & $qtPython @arguments --check-screen
    exit $LASTEXITCODE
}

$queuePython = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\experiments\python\cpython-3.10.22-windows-x86_64-none\python.exe')).Path
$state = Join-Path $PSScriptRoot 'state'
$queue = Join-Path $PSScriptRoot 'jarvis.py'
$health = & $queuePython -X utf8 $queue --state $state health | ConvertFrom-Json
if ($LASTEXITCODE -ne 0) { throw 'Could not read the JARVIS X queue state.' }
if ($health.state -ne 'stopped' -and (-not $health.pid -or -not (Get-Process -Id $health.pid -ErrorAction SilentlyContinue))) {
    & (Join-Path $PSScriptRoot 'worker.ps1') -Python $queuePython
}
& $qtPython @arguments
exit $LASTEXITCODE
