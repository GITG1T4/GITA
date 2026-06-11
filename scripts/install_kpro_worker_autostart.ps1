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

$TaskName = "SA Palangkaraya KPRO VPN Worker"
$WorkerScript = Join-Path $ProjectDir "kpro_worker.py"
$Action = New-ScheduledTaskAction `
    -Execute $PythonW `
    -Argument "`"$WorkerScript`"" `
    -WorkingDirectory $ProjectDir
$Trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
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
    -Description "Worker KPRO lokal melalui VPN/WARP untuk bot SA Palangkaraya." `
    -Force | Out-Null

Write-Output "KPRO_WORKER_AUTOSTART_OK $TaskName"
