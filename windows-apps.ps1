$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$request = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::ReadLine())) | ConvertFrom-Json
$catalog = @(Get-StartApps)
if ($request.operation -ceq 'find_app') {
    $target = [string]$request.target
    if ($target.Length -lt 1 -or $target.Length -gt 60) { exit 1 }
    $names = @($catalog | Where-Object {
        $_.Name.IndexOf($target, [StringComparison]::OrdinalIgnoreCase) -ge 0 -and
        $_.AppID -notmatch '^[a-z][a-z0-9+.-]*:'
    } | Select-Object -ExpandProperty Name -Unique -First 6)
    @{status = $(if ($names.Count) {'ok'} else {'missing'}); names = $names} | ConvertTo-Json -Compress
    exit 0
}
$allowed = @{
    calculator = @('^Microsoft\.WindowsCalculator_8wekyb3d8bbwe!App$', 'CalculatorApp')
    notepad = @('^Microsoft\.WindowsNotepad_8wekyb3d8bbwe!App$', 'Notepad')
    steam = @('^\{7C5A40EF-A0FB-4BFC-874A-C0F2E0B9FA8E\}\\Steam\\Steam\.exe$', 'steam')
    discord = @('^com\.squirrel\.Discord\.Discord$', 'Discord')
    telegram = @('^TelegramMessengerLLP\.TelegramDesktop_t4vj0pshhgkwm!Telegram\.TelegramDesktop\.Store$', 'Telegram')
    chrome = @('^Chrome$', 'chrome')
    edge = @('^MSEdge$', 'msedge')
    firefox = @('^Mozilla\.Firefox\.[0-9A-F]+$', 'firefox')
}
if ($request.operation -cin @('minimize_app', 'maximize_app', 'restore_app', 'switch_app', 'prepare_close', 'close_app')) {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class JarvisWindows {
    private delegate bool WindowCallback(IntPtr hwnd, IntPtr data);
    [DllImport("user32.dll")] private static extern bool EnumWindows(WindowCallback callback, IntPtr data);
    [DllImport("user32.dll")] private static extern bool EnumChildWindows(IntPtr hwnd, WindowCallback callback, IntPtr data);
    [DllImport("user32.dll")] private static extern bool IsWindowVisible(IntPtr hwnd);
    [DllImport("dwmapi.dll")] private static extern int DwmGetWindowAttribute(IntPtr hwnd, int attribute, out int value, int size);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] private static extern int GetClassName(IntPtr hwnd, System.Text.StringBuilder name, int capacity);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] private static extern int GetWindowText(IntPtr hwnd, System.Text.StringBuilder title, int capacity);
    public static IntPtr[] HostedFrames(uint pid, string title = null) {
        var frames = new System.Collections.Generic.List<IntPtr>();
        var titledFrames = new System.Collections.Generic.List<IntPtr>();
        EnumWindows((frame, ignored) => {
            var name = new System.Text.StringBuilder(64);
            GetClassName(frame, name, name.Capacity);
            int cloaked;
            if (!IsWindowVisible(frame) || name.ToString() != "ApplicationFrameWindow" ||
                (DwmGetWindowAttribute(frame, 14, out cloaked, 4) == 0 && cloaked != 0)) return true;
            if (!String.IsNullOrEmpty(title)) {
                var caption = new System.Text.StringBuilder(256);
                GetWindowText(frame, caption, caption.Capacity);
                if (String.Equals(caption.ToString(), title, StringComparison.OrdinalIgnoreCase)) titledFrames.Add(frame);
            }
            EnumChildWindows(frame, (child, data) => {
                uint owner;
                GetWindowThreadProcessId(child, out owner);
                if (owner != pid) return true;
                frames.Add(frame);
                return false;
            }, IntPtr.Zero);
            return true;
        }, IntPtr.Zero);
        return (frames.Count == 0 ? titledFrames : frames).ToArray();
    }
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
    [DllImport("user32.dll")] public static extern bool ShowWindowAsync(IntPtr hwnd, int command);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hwnd);
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hwnd);
    [DllImport("user32.dll")] public static extern bool IsZoomed(IntPtr hwnd);
    [DllImport("user32.dll")] public static extern bool IsWindow(IntPtr hwnd);
    [DllImport("user32.dll", EntryPoint = "PostMessageW")] public static extern bool PostMessage(IntPtr hwnd, uint message, IntPtr wparam, IntPtr lparam);
    [DllImport("user32.dll", EntryPoint = "GetWindowLongW")] public static extern int GetWindowStyle(IntPtr hwnd, int index);
}
'@
    if ($request.target -ceq 'active') {
        $hwnd = [JarvisWindows]::GetForegroundWindow()
        $windowPid = [uint32]0
        $null = [JarvisWindows]::GetWindowThreadProcessId($hwnd, [ref]$windowPid)
        $process = Get-Process -Id $windowPid -ErrorAction SilentlyContinue
        if ($process -and $process.ProcessName -eq 'ApplicationFrameHost') {
            $process = Get-Process -Name CalculatorApp -ErrorAction SilentlyContinue |
                Where-Object { [JarvisWindows]::HostedFrames($_.Id, $null) -contains $hwnd } |
                Select-Object -First 1
        }
        if (-not $process -or -not ($allowed.Values | Where-Object { $_[1] -eq $process.ProcessName })) {
            @{status = 'blocked'} | ConvertTo-Json -Compress
            exit 0
        }
    } else {
        if (-not $allowed.ContainsKey([string]$request.target)) { exit 1 }
        $windows = @(Get-Process -Name $allowed[$request.target][1] -ErrorAction SilentlyContinue |
            Where-Object { $_.MainWindowHandle.ToInt64() -ne 0 -or $request.target -ceq 'calculator' })
        $calculatorFrame = $request.target -ceq 'calculator' -and $request.operation -cnotin @('prepare_close', 'close_app')
        if ($windows.Count -eq 0 -or ($windows.Count -ne 1 -and -not $calculatorFrame)) {
            @{status = 'missing'} | ConvertTo-Json -Compress
            exit 0
        }
        $process = $windows[0]
        $hwnd = $process.MainWindowHandle
        if ($request.target -ceq 'calculator') {
            $caption = $null
            if ($calculatorFrame) {
                $caption = ($catalog | Where-Object AppID -Match $allowed.calculator[0] | Select-Object -First 1).Name
            }
            $frames = @($windows | ForEach-Object { [JarvisWindows]::HostedFrames($_.Id, $caption) } |
                Select-Object -Unique)
            if ($calculatorFrame -and $frames.Count -gt 1) {
                $foreground = [JarvisWindows]::GetForegroundWindow()
                if ($frames -contains $foreground) { $frames = @($foreground) }
            }
            if ($frames.Count -eq 1) { $hwnd = $frames[0] }
            if ($frames.Count -gt 1) {
                @{status = 'missing'} | ConvertTo-Json -Compress
                exit 0
            }
        }
    }
    if ($request.operation -cin @('prepare_close', 'close_app')) {
        if ($request.target -cnotin @('notepad', 'calculator') -or -not [JarvisWindows]::IsWindow($hwnd)) {
            @{status = 'missing'} | ConvertTo-Json -Compress
            exit 0
        }
        $opened = $process.StartTime.ToUniversalTime().Ticks.ToString()
        if ($request.operation -ceq 'prepare_close') {
            @{status = 'ready'; pid = $process.Id; hwnd = $hwnd.ToInt64(); started = $opened} | ConvertTo-Json -Compress
            exit 0
        }
        $ticket = $request.ticket
        $status = 'unconfirmed'
        if ($ticket.pid -eq $process.Id -and $ticket.hwnd -eq $hwnd.ToInt64() -and $ticket.started -ceq $opened) {
            if ([JarvisWindows]::PostMessage($hwnd, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero)) {
                Start-Sleep -Milliseconds 500
                $status = if ([JarvisWindows]::IsWindow($hwnd)) {'pending'} else {'ok'}
            }
        }
        @{status = $status} | ConvertTo-Json -Compress
        exit 0
    }
    switch ($request.operation) {
        'minimize_app' { $null = [JarvisWindows]::ShowWindowAsync($hwnd, 6) }
        'maximize_app' {
            if (-not ([JarvisWindows]::GetWindowStyle($hwnd, -16) -band 0x10000)) {
                @{status = 'unsupported'} | ConvertTo-Json -Compress
                exit 0
            }
            if ([JarvisWindows]::IsIconic($hwnd)) {
                $null = [JarvisWindows]::ShowWindowAsync($hwnd, 9)
                Start-Sleep -Milliseconds 150
            }
            $null = [JarvisWindows]::ShowWindowAsync($hwnd, 3)
        }
        'restore_app' { $null = [JarvisWindows]::ShowWindowAsync($hwnd, 9) }
        'switch_app' {
            if ([JarvisWindows]::IsIconic($hwnd)) { $null = [JarvisWindows]::ShowWindowAsync($hwnd, 9) }
            $null = [JarvisWindows]::SetForegroundWindow($hwnd)
        }
    }
    $clock = [Diagnostics.Stopwatch]::StartNew()
    do {
        Start-Sleep -Milliseconds 120
        $confirmed = switch ($request.operation) {
            'minimize_app' { [JarvisWindows]::IsIconic($hwnd) }
            'maximize_app' { [JarvisWindows]::IsZoomed($hwnd) }
            'restore_app' { -not [JarvisWindows]::IsIconic($hwnd) -and -not [JarvisWindows]::IsZoomed($hwnd) }
            'switch_app' { [JarvisWindows]::GetForegroundWindow() -eq $hwnd }
        }
    } while (-not $confirmed -and [JarvisWindows]::IsWindow($hwnd) -and $clock.ElapsedMilliseconds -lt 1800)
    @{status = $(if ($confirmed -and [JarvisWindows]::IsWindow($hwnd)) {'ok'} else {'unconfirmed'}); name = $process.ProcessName} | ConvertTo-Json -Compress
    exit 0
}
if ($request.operation -cne 'launch_app') { exit 1 }
$keys = @([string]$request.target)
if ($request.target -ceq 'browser') { $keys = @('edge', 'chrome', 'firefox') }
foreach ($key in $keys) {
    if (-not $allowed.ContainsKey($key)) { exit 1 }
    $appid, $processName = $allowed[$key]
    $app = $catalog | Where-Object AppID -Match $appid | Select-Object -First 1
    if (-not $app) { continue }
    $status = 'unconfirmed'
    if (Get-Process -Name $processName -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle.ToInt64() -ne 0 }) {
        $status = 'already_running'
    } else {
        $shell = New-Object -ComObject Shell.Application
        $item = $shell.NameSpace('shell:AppsFolder').ParseName($app.AppID)
        if ($item) {
            $item.InvokeVerb('open')
            $limit = [Diagnostics.Stopwatch]::StartNew()
            do {
                if (Get-Process -Name $processName -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle.ToInt64() -ne 0 }) {
                    $status = 'ok'
                    break
                }
                Start-Sleep -Milliseconds 250
            } while ($limit.Elapsed.TotalSeconds -lt 7)
        }
    }
    @{status = $status; name = $app.Name} | ConvertTo-Json -Compress
    exit 0
}
@{status = 'missing'} | ConvertTo-Json -Compress
