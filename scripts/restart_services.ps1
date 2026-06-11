param(
    [ValidateSet("bot", "web", "otp", "kpro-worker", "all")]
    [string]$Mode = "all",

    [string]$ProjectDir = "",

    [int]$DelaySeconds = 3
)

$ErrorActionPreference = "Continue"

if ([string]::IsNullOrWhiteSpace($ProjectDir)) {
    $ProjectDir = Split-Path -Parent $PSScriptRoot
}

$ProjectDir = (Resolve-Path -LiteralPath $ProjectDir).Path
$LogDir = Join-Path $ProjectDir "logs"
New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
$LogFile = Join-Path $LogDir "restart_services.log"

function Write-RestartLog {
    param([string]$Message)
    $stamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    Add-Content -LiteralPath $LogFile -Value "[$stamp] $Message"
}

function Get-ProjectPython {
    $candidates = @(
        (Join-Path $ProjectDir "venv\Scripts\python.exe"),
        (Join-Path $ProjectDir ".venv\Scripts\python.exe")
    )
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate) {
            return $candidate
        }
    }
    return "python"
}

function Get-ServiceProcesses {
    param([string]$ScriptName)
    $projectPattern = [regex]::Escape($ProjectDir)
    $venvPython = [regex]::Escape((Join-Path $ProjectDir "venv\Scripts\python.exe"))
    $dotVenvPython = [regex]::Escape((Join-Path $ProjectDir ".venv\Scripts\python.exe"))
    $scriptPattern = "(^|\s|`")" + [regex]::Escape($ScriptName) + "($|\s|`")"
    Get-CimInstance Win32_Process | Where-Object {
        $_.CommandLine -and
        $_.CommandLine -match "python(\.exe)?" -and
        $_.CommandLine -match $scriptPattern -and
        (
            $_.CommandLine -match $projectPattern -or
            $_.CommandLine -match $venvPython -or
            $_.CommandLine -match $dotVenvPython
        )
    }
}

function Stop-ServiceScript {
    param([string]$ScriptName)
    $processes = @(Get-ServiceProcesses -ScriptName $ScriptName)
    foreach ($process in $processes) {
        try {
            Write-RestartLog "Stopping $ScriptName pid=$($process.ProcessId)"
            Stop-Process -Id $process.ProcessId -Force
        } catch {
            Write-RestartLog "Failed stopping $ScriptName pid=$($process.ProcessId): $($_.Exception.Message)"
        }
    }
}

function Start-ServiceScript {
    param(
        [string]$ScriptName,
        [string]$WindowTitle
    )
    $python = Get-ProjectPython
    try {
        Write-RestartLog "Starting $ScriptName with $python"
        Start-Process -FilePath $python -ArgumentList $ScriptName -WorkingDirectory $ProjectDir -WindowStyle Hidden
    } catch {
        Write-RestartLog "Failed starting ${ScriptName}: $($_.Exception.Message)"
    }
}

Write-RestartLog "Restart requested mode=$Mode project=$ProjectDir"
Start-Sleep -Seconds ([Math]::Max(0, $DelaySeconds))

if ($Mode -eq "bot" -or $Mode -eq "all") {
    Stop-ServiceScript -ScriptName "bot.py"
}
if ($Mode -eq "web" -or $Mode -eq "all") {
    Stop-ServiceScript -ScriptName "web_app.py"
}
if ($Mode -eq "otp" -or $Mode -eq "all") {
    Stop-ServiceScript -ScriptName "otp_relay.py"
}
if ($Mode -eq "kpro-worker" -or $Mode -eq "all") {
    Stop-ServiceScript -ScriptName "kpro_worker.py"
}

Start-Sleep -Seconds 2

if ($Mode -eq "web" -or $Mode -eq "all") {
    Start-ServiceScript -ScriptName "web_app.py" -WindowTitle "SA Web"
}
if ($Mode -eq "otp" -or $Mode -eq "all") {
    Start-ServiceScript -ScriptName "otp_relay.py" -WindowTitle "SA OTP Relay"
}
if ($Mode -eq "kpro-worker" -or $Mode -eq "all") {
    Start-ServiceScript -ScriptName "kpro_worker.py" -WindowTitle "SA KPRO VPN Worker"
}
if ($Mode -eq "bot" -or $Mode -eq "all") {
    Start-ServiceScript -ScriptName "bot.py" -WindowTitle "SA Bot"
}

Write-RestartLog "Restart finished mode=$Mode"
