param(
    [string]$Mode = "menu",
    [string]$Message = "",
    [string]$Branch = ""
)

$ErrorActionPreference = "Stop"

function Get-ProjectRoot {
    return (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
}

function Read-DotEnvSafe {
    param([string]$Path)
    $map = @{}
    if (!(Test-Path -LiteralPath $Path)) {
        return $map
    }
    foreach ($raw in Get-Content -LiteralPath $Path -Encoding UTF8) {
        $line = $raw.Trim()
        if (!$line -or $line.StartsWith("#")) { continue }
        if ($line -match "^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$") {
            $key = $matches[1]
            $value = $matches[2].Trim()
            if (($value.StartsWith('"') -and $value.EndsWith('"')) -or ($value.StartsWith("'") -and $value.EndsWith("'"))) {
                $value = $value.Substring(1, $value.Length - 2)
            }
            $map[$key] = $value
        } elseif ($line -match "^\s*hostname\s*:\s*(.+?)\s*$") {
            $map["AREN_HOSTNAME_RAW"] = $matches[1].Trim()
        } elseif ($line -match "^\s*username\s*:\s*(.+?)\s*$") {
            $map["AREN_USERNAME_RAW"] = $matches[1].Trim()
        }
    }
    if (!$map.ContainsKey("AREN_SSH_TARGET") -and $map.ContainsKey("AREN_HOSTNAME_RAW")) {
        $hostRaw = $map["AREN_HOSTNAME_RAW"]
        $hostName = $hostRaw
        if ($hostRaw.Contains("@")) {
            $hostName = $hostRaw.Split("@")[-1]
        }
        if ($map.ContainsKey("AREN_USERNAME_RAW") -and $map["AREN_USERNAME_RAW"]) {
            $map["AREN_SSH_TARGET"] = "$($map["AREN_USERNAME_RAW"])@$hostName"
        } else {
            $map["AREN_SSH_TARGET"] = $hostRaw
        }
    }
    return $map
}

function Get-EnvOrDefault {
    param(
        [hashtable]$EnvMap,
        [string[]]$Keys,
        [string]$Default = ""
    )
    foreach ($key in $Keys) {
        if ($EnvMap.ContainsKey($key) -and $EnvMap[$key]) {
            return $EnvMap[$key]
        }
        $live = [Environment]::GetEnvironmentVariable($key)
        if ($live) {
            return $live
        }
    }
    return $Default
}

function Invoke-Step {
    param(
        [string]$Title,
        [scriptblock]$Block
    )
    Write-Host ""
    Write-Host "==> $Title" -ForegroundColor Cyan
    & $Block
}

function Invoke-GitStatus {
    git status --short --branch
    git log -1 --oneline
}

function Invoke-CompileCheck {
    $files = @(
        "bot.py",
        "web_app.py",
        "postgres_store.py",
        "tactical_client.py",
        "bima_client.py",
        "kpro_client.py",
        "kpro_worker.py",
        "wfm_downloader.py",
        "otp_relay.py"
    )
    $existing = $files | Where-Object { Test-Path -LiteralPath $_ }
    python -m py_compile @existing
}

function Invoke-CommitPush {
    param([string]$CommitMessage, [string]$TargetBranch)
    if (!$TargetBranch) {
        $TargetBranch = "main"
    }
    if (!$CommitMessage) {
        $CommitMessage = Read-Host "Commit message"
    }
    if (!$CommitMessage) {
        throw "Commit message kosong."
    }

    Invoke-Step "Compile check" { Invoke-CompileCheck }

    $porcelain = (git status --porcelain)
    if ($porcelain) {
        Invoke-Step "Stage tracked runtime files" {
            git add bot.py web_app.py postgres_store.py tactical_client.py `
                bima_client.py kpro_client.py kpro_worker.py wfm_downloader.py otp_relay.py `
                requirements.txt requirements-cpanel.txt .env.example .env.cpanel.example `
                templates static scripts .cpanel.yml DEPLOY_SERVER.md WEB_GUIDE.md
        }
        $staged = (git diff --cached --name-only)
        if ($staged) {
            Invoke-Step "Commit" { git commit -m $CommitMessage }
        } else {
            Write-Host "Tidak ada perubahan runtime yang masuk staging." -ForegroundColor Yellow
        }
    } else {
        Write-Host "Working tree tidak punya perubahan tracked." -ForegroundColor Yellow
    }

    Invoke-Step "Push HEAD ke origin/$TargetBranch" { git push origin "HEAD:$TargetBranch" }
}

function Invoke-ArenDeploy {
    param([hashtable]$EnvMap, [string]$TargetBranch)
    if (!$TargetBranch) {
        $TargetBranch = (git branch --show-current).Trim()
    }
    $sshTarget = Get-EnvOrDefault $EnvMap @("AREN_SSH_TARGET", "ARENHOST_SSH_TARGET", "DEPLOY_SSH_TARGET", "CPANEL_SSH_TARGET", "SSH_TARGET") ""
    $sshKeyPath = Get-EnvOrDefault $EnvMap @("AREN_SSH_KEY_PATH", "ARENHOST_SSH_KEY_PATH", "DEPLOY_SSH_KEY_PATH") ""
    $appDir = Get-EnvOrDefault $EnvMap @("AREN_APP_DIR", "ARENHOST_APP_DIR", "DEPLOY_PATH", "CPANEL_APP_DIR", "SA_APP_DIR") ""
    $venvActivate = Get-EnvOrDefault $EnvMap @("AREN_VENV_ACTIVATE", "ARENHOST_VENV_ACTIVATE", "CPANEL_VENV_ACTIVATE") ""

    if (!$sshTarget) {
        throw "SSH target belum ada. Isi .env dengan AREN_SSH_TARGET=user@host atau hostname : user@host."
    }
    if (!$appDir) {
        throw "Folder aplikasi di server belum ada. Isi .env dengan AREN_APP_DIR=/path/aplikasi."
    }
    if ($sshKeyPath -and !(Test-Path -LiteralPath $sshKeyPath)) {
        throw "SSH private key tidak ditemukan: $sshKeyPath"
    }

    $remote = @"
set -e
cd "$appDir"
git fetch origin
git checkout "$TargetBranch"
git pull --ff-only origin "$TargetBranch"
if [ -f "$venvActivate" ]; then . "$venvActivate"; fi
python -m pip install --disable-pip-version-check -q -r requirements.txt
python -m py_compile bot.py web_app.py postgres_store.py tactical_client.py kpro_worker.py
python scripts/apply_database_migrations.py
chmod 700 scripts/app_paths.sh scripts/cpanel_service.sh scripts/restart_services.sh scripts/cpanel_watchdog.sh || true
mkdir -p tmp run logs
if systemctl cat sa-bot.service >/dev/null 2>&1; then
  sudo -n /bin/systemctl restart sa-bot.service sa-web.service sa-otp-relay.service
  systemctl is-active sa-bot.service sa-web.service sa-otp-relay.service
else
  touch tmp/restart.txt
  if [ -x scripts/cpanel_service.sh ]; then
    scripts/cpanel_service.sh restart all || true
  fi
fi
git log -1 --oneline
"@

    Invoke-Step "Deploy ke server via SSH: $sshTarget" {
        $sshArgs = @("-o", "BatchMode=yes", "-o", "ConnectTimeout=15")
        if ($sshKeyPath) {
            $sshArgs += @("-i", $sshKeyPath)
        }
        $remoteBytes = [System.Text.Encoding]::UTF8.GetBytes(($remote -replace "`r", ""))
        $remoteBase64 = [Convert]::ToBase64String($remoteBytes)
        $sshArgs += @($sshTarget, "echo '$remoteBase64' | base64 -d | bash")
        & ssh @sshArgs
        if ($LASTEXITCODE -ne 0) {
            throw "Deploy SSH gagal. Pastikan public key laptop sudah diizinkan di server tujuan."
        }
    }
}

function Invoke-HealthCheck {
    $baseUrl = Get-EnvOrDefault $envMap @("WEB_PUBLIC_BASE_URL") "https://sa-palangkaraya.telkomakses-borneo.id"
    $url = $baseUrl.TrimEnd("/") + "/health"
    Invoke-Step "Health check $url" {
        try {
            $res = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 20
            Write-Host $res.Content
        } catch {
            Write-Host "Health check gagal: $($_.Exception.Message)" -ForegroundColor Yellow
        }
    }
}

function Show-Menu {
    Write-Host ""
    Write-Host "SA PALANGKARAYA - Push ke server" -ForegroundColor Green
    Write-Host "1. Cek status Git"
    Write-Host "2. Compile check"
    Write-Host "3. Commit + push ke GitHub"
    Write-Host "4. Deploy server saja"
    Write-Host "5. Full: compile + commit/push + deploy server"
    Write-Host "6. Health check web"
    Write-Host "0. Keluar"
}

$root = Get-ProjectRoot
Set-Location -LiteralPath $root
$envMap = Read-DotEnvSafe (Join-Path $root ".env")
if (!$Branch) {
    $Branch = Get-EnvOrDefault $envMap @("AREN_DEPLOY_BRANCH", "DEPLOY_BRANCH", "CPANEL_DEPLOY_BRANCH") "main"
}

switch ($Mode.ToLowerInvariant()) {
    "status" { Invoke-GitStatus; break }
    "compile" { Invoke-CompileCheck; break }
    "push" { Invoke-CommitPush -CommitMessage $Message -TargetBranch $Branch; break }
    "deploy" { Invoke-ArenDeploy -EnvMap $envMap -TargetBranch $Branch; Invoke-HealthCheck; break }
    "full" {
        Invoke-CommitPush -CommitMessage $Message -TargetBranch $Branch
        Invoke-ArenDeploy -EnvMap $envMap -TargetBranch $Branch
        Invoke-HealthCheck
        break
    }
    default {
        while ($true) {
            Show-Menu
            $choice = Read-Host "Pilih"
            switch ($choice) {
                "1" { Invoke-GitStatus }
                "2" { Invoke-CompileCheck; Write-Host "Compile OK" -ForegroundColor Green }
                "3" { Invoke-CommitPush -CommitMessage "" -TargetBranch $Branch }
                "4" { Invoke-ArenDeploy -EnvMap $envMap -TargetBranch $Branch; Invoke-HealthCheck }
                "5" { Invoke-CommitPush -CommitMessage "" -TargetBranch $Branch; Invoke-ArenDeploy -EnvMap $envMap -TargetBranch $Branch; Invoke-HealthCheck }
                "6" { Invoke-HealthCheck }
                "0" { return }
                default { Write-Host "Pilihan tidak dikenal." -ForegroundColor Yellow }
            }
        }
    }
}
