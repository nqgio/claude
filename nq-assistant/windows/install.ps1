<#
Installs or updates NQ Assistant for the current Windows user. Needs no administrator rights.
Everything goes in %LOCALAPPDATA%\NQAssistant: app (code), venv (Python packages), data (yours).
  -NoSchedule   do not start it automatically on weekday mornings
  -NoOpen       do not start it when the installation is done
#>
param([switch]$NoSchedule, [switch]$NoOpen)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$Source = Split-Path -Parent $PSScriptRoot
$Root = Join-Path $env:LOCALAPPDATA 'NQAssistant'
$App = Join-Path $Root 'app'
$Venv = Join-Path $Root 'venv'
$Python = Join-Path $Venv 'Scripts\python.exe'
$PythonW = Join-Path $Venv 'Scripts\pythonw.exe'
$TaskName = 'NQ Assistant'

function Invoke-Native([string]$What, [scriptblock]$Command) {
    # Windows PowerShell treats anything a program writes to its error stream as a failure.
    $ErrorActionPreference = 'Continue'
    & $Command 2>&1 | ForEach-Object { "$_" }
    if ($LASTEXITCODE -ne 0) { throw "$What failed (exit code $LASTEXITCODE)." }
}

function Find-Python {
    $ErrorActionPreference = 'Continue'
    foreach ($v in '3.12', '3.13') {
        if (Get-Command py -ErrorAction SilentlyContinue) {
            $p = & py "-$v" -c 'import sys; print(sys.executable)' 2>$null
            if ($LASTEXITCODE -eq 0 -and $p) { return "$p".Trim() }
        }
        $p = Join-Path $env:LOCALAPPDATA ('Programs\Python\Python' + $v.Replace('.', '') + '\python.exe')
        if (Test-Path $p) { return $p }
    }
    throw "Python 3.12 or 3.13 was not found. Install it with:  winget install Python.Python.3.12  and run this again."
}

Write-Host 'Installing NQ Assistant'
New-Item -ItemType Directory -Force $Root | Out-Null

if (-not (Test-Path $Python)) {
    $base = Find-Python
    Write-Host "  Creating its own Python environment from $base"
    Invoke-Native 'Creating the Python environment' { & $base -m venv $Venv }
}
elseif (Test-Path (Join-Path $App 'nqa')) {
    Write-Host '  Stopping the running copy'
    Push-Location $App
    try { Invoke-Native 'Stopping the app' { & $Python -m nqa stop } | Out-Null } finally { Pop-Location }
}

if ($Source -ne $App) {
    Write-Host '  Copying the app'
    for ($try = 1; Test-Path $App; $try++) {                     # code only; your data is in data
        try { Remove-Item -Recurse -Force $App }
        catch { if ($try -ge 10) { throw } else { Start-Sleep -Milliseconds 500 } }
    }
    New-Item -ItemType Directory $App | Out-Null
    foreach ($item in 'nqa', 'windows', 'docs', 'tests', 'requirements.txt', 'requirements-dev.txt',
                      'pytest.ini', 'README.md', 'PROJECT_PLAN.md', 'PROGRESS.md') {
        $from = Join-Path $Source $item
        if (Test-Path $from) { Copy-Item -Recurse $from $App }
    }
    Get-ChildItem $App -Recurse -Directory -Filter '__pycache__' | Remove-Item -Recurse -Force
}

Write-Host '  Installing Python packages'
Invoke-Native 'Installing the Python packages' {
    & $Python -m pip install --quiet --disable-pip-version-check -r (Join-Path $App 'requirements.txt') }

Write-Host '  Checking that it loads'
Push-Location $App
try { Invoke-Native 'Loading the app' { & $Python -c 'import nqa.server, nqa.supervisor, windows_toasts, keyring' } }
finally { Pop-Location }

$shell = New-Object -ComObject WScript.Shell
$startMenu = Join-Path ([Environment]::GetFolderPath('Programs')) 'NQ Assistant'
New-Item -ItemType Directory -Force $startMenu | Out-Null
function Set-Shortcut([string]$Path, [string]$Arguments, [string]$Description) {
    $s = $shell.CreateShortcut($Path)
    $s.TargetPath = $PythonW
    $s.Arguments = $Arguments
    $s.WorkingDirectory = $App
    $s.IconLocation = Join-Path $App 'windows\nqa.ico'
    $s.Description = $Description
    $s.Save()
}
Set-Shortcut (Join-Path ([Environment]::GetFolderPath('Desktop')) 'NQ Assistant.lnk') '-m nqa open' 'Start NQ Assistant and open the dashboard'
Set-Shortcut (Join-Path $startMenu 'NQ Assistant.lnk') '-m nqa open' 'Start NQ Assistant and open the dashboard'
Set-Shortcut (Join-Path $startMenu 'Stop NQ Assistant.lnk') '-m nqa stop' 'Stop NQ Assistant until you start it again or the next trading day'

if ($NoSchedule) {
    Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue | Unregister-ScheduledTask -Confirm:$false
}
else {
    # 8:55 AM Eastern, repeated so that a late boot or a crash still gets the app running.
    # The app itself decides from Eastern time, weekends, holidays and daylight saving what to do.
    $eastern = [TimeZoneInfo]::FindSystemTimeZoneById('Eastern Standard Time')
    $et = [TimeZoneInfo]::ConvertTimeFromUtc([DateTime]::UtcNow, $eastern).Date.AddHours(8).AddMinutes(55)
    $at = [TimeZoneInfo]::ConvertTime($et, $eastern, [TimeZoneInfo]::Local)
    if ([TimeZoneInfo]::Local.Id -ne $eastern.Id) {
        Write-Warning "This PC is not set to Eastern time. The app will start at $($at.ToString('HH:mm')) local time; run this again if your time zone or daylight saving changes."
    }
    $trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday, Tuesday, Wednesday, Thursday, Friday -At $at
    $trigger.Repetition = (New-ScheduledTaskTrigger -Once -At $at -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Hours 3)).Repetition
    $action = New-ScheduledTaskAction -Execute $PythonW -Argument '-m nqa supervise --scheduled' -WorkingDirectory $App
    # Priority 4 is normal. The default, 7, would run the app behind everything else on the PC.
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -WakeToRun `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -Priority 4
    $user = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $TaskName -Trigger $trigger -Action $action -Settings $settings -Principal $user `
        -Description 'Starts NQ Assistant at 8:55 AM Eastern on weekdays. It shows alerts only and cannot trade.' -Force | Out-Null
    Write-Host "  Scheduled for weekdays at $($at.ToString('h:mm tt')), while you are signed in to Windows"
}

$stopped = Join-Path $Root 'data\stopped.txt'      # left by stopping the old copy above
if (Test-Path $stopped) { Remove-Item $stopped }

Write-Host 'Done. Use the NQ Assistant shortcut on your desktop.'
if (-not $NoOpen) { Start-Process $PythonW -ArgumentList '-m nqa open' -WorkingDirectory $App }
