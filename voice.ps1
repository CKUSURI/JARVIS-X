param(
    [Parameter(Mandatory)][ValidateLength(1, 1500)][string]$Question
)

$ErrorActionPreference = 'Stop'
if (-not $Question.Trim()) { throw 'Введите вопрос.' }

$request = @{
    model = 'qwen2.5:3b'
    system = 'Ответь по-русски одним или двумя короткими предложениями для озвучивания. Используй обычный текст.'
    prompt = $Question.Trim()
    stream = $false
    options = @{ num_predict = 100; num_gpu = 0 }
} | ConvertTo-Json -Depth 3

$result = Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/generate' -Method Post `
    -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($request)) `
    -TimeoutSec 60 -MaximumRedirection 0 -NoProxy
$answer = ([string]$result.response).Trim()
if (-not $result.done -or -not $answer -or $answer.Length -gt 1500) {
    throw 'Локальная модель не вернула пригодный ответ.'
}

$outputDir = Join-Path $PSScriptRoot 'state\voice'
New-Item -ItemType Directory -Force -Path $outputDir | Out-Null
$output = Join-Path $outputDir ("reply-{0}.wav" -f [Guid]::NewGuid().ToString('N'))
Add-Type -AssemblyName System.Speech
$voice = [System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
    $voice.SelectVoiceByHints(
        [System.Speech.Synthesis.VoiceGender]::NotSet,
        [System.Speech.Synthesis.VoiceAge]::NotSet, 0,
        [Globalization.CultureInfo]::GetCultureInfo('ru-RU')
    )
    if ($voice.Voice.Culture.TwoLetterISOLanguageName -ne 'ru') {
        throw 'В Windows отсутствует установленный русский голос.'
    }
    $voiceName = $voice.Voice.Name
    $voice.SetOutputToWaveFile($output)
    $voice.Speak($answer)
}
finally {
    $voice.Dispose()
}

[pscustomobject]@{ Answer = $answer; Voice = $voiceName; Wav = $output }
