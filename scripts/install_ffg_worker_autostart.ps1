param(
    [string]$ProjectDir = ""
)

$ErrorActionPreference = "Stop"
if ([string]::IsNullOrWhiteSpace($ProjectDir)) {
    $ProjectDir = Split-Path -Parent $PSScriptRoot
}
$ProjectDir = (Resolve-Path -LiteralPath $ProjectDir).Path
$PythonW = Join-Path $ProjectDir "venv\Scripts\pythonw.exe"
if (-not (Test-Path -LiteralPath $PythonW)) {
    $PythonW = Join-Path $ProjectDir ".venv\Scripts\pythonw.exe"
}
if (-not (Test-Path -LiteralPath $PythonW)) {
    throw "pythonw.exe virtualenv tidak ditemukan."
}

$TaskName = "SA Palangkaraya FFG VPN Worker"
$WorkerScript = Join-Path $ProjectDir "ffg_worker.py"
$Action = New-ScheduledTaskAction `
    -Execute $PythonW `
    -Argument "`"$WorkerScript`"" `
    -WorkingDirectory $ProjectDir
$Trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit (New-TimeSpan -Days 3650) `
    -MultipleInstances IgnoreNew
$Principal = New-ScheduledTaskPrincipal `
    -UserId $env:USERNAME `
    -LogonType Interactive `
    -RunLevel Limited

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -Principal $Principal `
    -Description "Worker Ukur Massal FFG lokal melalui VPN untuk bot SA Palangkaraya." `
    -Force | Out-Null

Start-ScheduledTask -TaskName $TaskName
Write-Output "FFG_WORKER_AUTOSTART_OK $TaskName"
