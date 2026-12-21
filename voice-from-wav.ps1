param(
    [Parameter(Mandatory)][string]$Wav,
    [Parameter(Mandatory)][string]$VoskPython,
    [Parameter(Mandatory)][string]$VoskModel
)

$ErrorActionPreference = 'Stop'
$inputFile = Get-Item -LiteralPath $Wav
if ($inputFile.PSIsContainer -or $inputFile.Length -gt 6MB) {
    throw 'Укажите WAV-файл размером до 6 МБ.'
}
$python = (Resolve-Path -LiteralPath $VoskPython).Path
$model = (Resolve-Path -LiteralPath $VoskModel).Path
$recognizer = Join-Path $PSScriptRoot '..\experiments\recognize_question.py'
$lines = & $python -B -X utf8 $recognizer $model --wav $inputFile.FullName
if ($LASTEXITCODE -ne 0) { throw 'Vosk не смог прочитать запись.' }
$question = ($lines -join ' ').Trim()
if (-not $question) { throw 'В записи не распознана речь.' }
$reply = & (Join-Path $PSScriptRoot 'voice.ps1') -Question $question
[pscustomobject]@{
    Transcript = $question
    Answer = $reply.Answer
    Voice = $reply.Voice
    Wav = $reply.Wav
}
