<#
Removes NQ Assistant. Your journal, recordings and settings stay in %LOCALAPPDATA%\NQAssistant\data
unless you add -DeleteData, which also removes the saved keys from Windows Credential Manager.
#>
param([switch]$DeleteData)
$ErrorActionPreference = 'Stop'
$Root = Join-Path $env:LOCALAPPDATA 'NQAssistant'
$App = Join-Path $Root 'app'
$Python = Join-Path $Root 'venv\Scripts\python.exe'

Get-ScheduledTask -TaskName 'NQ Assistant' -ErrorAction SilentlyContinue | Unregister-ScheduledTask -Confirm:$false
if ((Test-Path $Python) -and (Test-Path $App)) {
    Push-Location $App
    try {
        & $Python -m nqa stop
        if ($DeleteData) { & $Python -c 'from nqa import secrets; [secrets.put(n, "") for n in secrets.NAMES]' }
    }
    finally { Pop-Location }
}
$remove = @((Join-Path ([Environment]::GetFolderPath('Desktop')) 'NQ Assistant.lnk'),
            (Join-Path ([Environment]::GetFolderPath('Programs')) 'NQ Assistant'),
            'HKCU:\Software\Classes\AppUserModelId\NQAssistant.TradingAlerts',
            $App, (Join-Path $Root 'venv'))
if ($DeleteData) { $remove += (Join-Path $Root 'data') }
Set-Location $env:TEMP
foreach ($path in $remove) { if (Test-Path $path) { Remove-Item -Recurse -Force $path } }
if ($DeleteData) { Write-Host 'Removed, including your data.' }
else { Write-Host "Removed. Your data is still in $(Join-Path $Root 'data')" }
