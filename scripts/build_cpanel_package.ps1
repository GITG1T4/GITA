param(
    [string]$ProjectDir = "",
    [string]$OutputPath = ""
)

$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($ProjectDir)) {
    $ProjectDir = Split-Path -Parent $PSScriptRoot
}
$ProjectDir = (Resolve-Path -LiteralPath $ProjectDir).Path

if ([string]::IsNullOrWhiteSpace($OutputPath)) {
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $OutputPath = Join-Path $ProjectDir "artifacts\sa-palangkaraya-cpanel-$stamp.zip"
}

$stageRoot = Join-Path $env:TEMP ("sa-palangkaraya-cpanel-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $stageRoot -Force | Out-Null

$files = @(
    "passenger_wsgi.py",
    "web_app.py",
    "report_snapshot_cache.py",
    "bot.py",
    "postgres_store.py",
    "bima_client.py",
    "kpro_client.py",
    "kpro_otp_relay.py",
    "kpro_n8n_bot.py",
    "kpro_n8n_sync.py",
    "tactical_client.py",
    "requirements-cpanel.txt",
    ".env.cpanel.example",
    "WEB_GUIDE.md",
    "DEPLOY_SERVER.md"
)

$directories = @(
    "static",
    "templates",
    "migrations"
)

try {
    foreach ($relativePath in $files) {
        $source = Join-Path $ProjectDir $relativePath
        if (Test-Path -LiteralPath $source) {
            Copy-Item -LiteralPath $source -Destination (Join-Path $stageRoot $relativePath) -Force
        }
    }

    foreach ($relativePath in $directories) {
        $source = Join-Path $ProjectDir $relativePath
        if (Test-Path -LiteralPath $source) {
            Copy-Item -LiteralPath $source -Destination (Join-Path $stageRoot $relativePath) -Recurse -Force
        }
    }

    $outputDirectory = Split-Path -Parent $OutputPath
    New-Item -ItemType Directory -Path $outputDirectory -Force | Out-Null
    if (Test-Path -LiteralPath $OutputPath) {
        Remove-Item -LiteralPath $OutputPath -Force
    }

    Compress-Archive -Path (Join-Path $stageRoot "*") -DestinationPath $OutputPath -CompressionLevel Optimal
    Write-Output $OutputPath
}
finally {
    if (Test-Path -LiteralPath $stageRoot) {
        Remove-Item -LiteralPath $stageRoot -Recurse -Force
    }
}
