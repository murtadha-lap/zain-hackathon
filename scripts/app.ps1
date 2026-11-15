# Run the app on this Windows machine in the background (no Docker).
#
#   start.bat   or   powershell -File scripts\app.ps1 start
#   stop.bat    or   powershell -File scripts\app.ps1 stop
#                    powershell -File scripts\app.ps1 status
#
#   start.bat -Production    run it the way the Docker image does: APP_ENV=production for the backend
#                            (no demo logins, no sample models) and a built frontend (next build + next start)
#
# The backend and the frontend each start in their own hidden console, so they keep running after the
# window that started them is closed. Their output goes to .run\backend.log and .run\frontend.log.
param(
    [ValidateSet("start", "stop", "status")]
    [string]$Action = "start",
    [switch]$NoBrowser,
    [switch]$Production
)

$ErrorActionPreference = "Stop"

$Repo = Split-Path -Parent $PSScriptRoot
$RunDir = Join-Path $Repo ".run"
$Python = Join-Path $Repo "backend\.venv\Scripts\python.exe"
$BackendCommand = "`"$Python`" -m uvicorn app.main:app --port 8000"
$FrontendCommand = "pnpm dev"
if ($Production) {
    # The uvicorn flags of docker/entrypoint.sh: local address only, and the client address from the UI's proxy.
    $BackendCommand += " --host 127.0.0.1 --no-server-header --proxy-headers --forwarded-allow-ips 127.0.0.1"
    $FrontendCommand = "pnpm start"
}
$Services = @(
    @{ Name = "backend"; Port = 8000; Dir = Join-Path $Repo "backend"; Url = "http://127.0.0.1:8000/api/health"
       Command = $BackendCommand },
    @{ Name = "frontend"; Port = 3000; Dir = Join-Path $Repo "frontend"; Url = "http://localhost:3000/login"
       Command = $FrontendCommand }
)

function Get-LogPath($service) { Join-Path $RunDir "$($service.Name).log" }

function Get-Listener($port) {
    Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue | Select-Object -First 1
}

# The hidden console that this script started for a service: its command line ends with the log path.
function Get-Wrapper($service) {
    $log = Get-LogPath $service
    Get-CimInstance Win32_Process -Filter "Name='cmd.exe'" |
        Where-Object { $_.CommandLine -and $_.CommandLine.Contains($log) }
}

function Test-Url($url) {
    try {
        $null = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 5
        return $true
    } catch {
        return $false
    }
}

function Wait-Url($service, $seconds) {
    $deadline = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $deadline) {
        if (Test-Url $service.Url) { return $true }
        if (-not (Get-Wrapper $service)) { return $false }  # the process ended: no point in waiting
        Start-Sleep -Seconds 1
    }
    return $false
}

function Start-AppService($service) {
    if (Get-Listener $service.Port) {
        Write-Host "$($service.Name): already running on port $($service.Port)"
        return $true
    }
    $log = Get-LogPath $service
    "" | Set-Content -Path $log -Encoding ascii  # a new log for every start
    $line = "/d /s /c `"$($service.Command) >> `"$log`" 2>&1`""
    Start-Process -FilePath $env:ComSpec -ArgumentList $line -WorkingDirectory $service.Dir -WindowStyle Hidden
    Write-Host "$($service.Name): starting ..."
    if (Wait-Url $service 90) {
        Write-Host "$($service.Name): running on port $($service.Port)"
        return $true
    }
    Write-Host "$($service.Name): did not start. Last lines of $log :" -ForegroundColor Red
    Get-Content -Path $log -Tail 25 -ErrorAction SilentlyContinue | ForEach-Object { Write-Host "    $_" }
    return $false
}

function Stop-AppService($service) {
    $wrappers = @(Get-Wrapper $service)
    foreach ($w in $wrappers) {
        & taskkill.exe /PID $w.ProcessId /T /F | Out-Null  # the console and everything it started
    }
    for ($i = 0; $i -lt 10 -and (Get-Listener $service.Port); $i++) { Start-Sleep -Milliseconds 500 }
    $left = Get-Listener $service.Port
    if ($left) {
        $owner = Get-Process -Id $left.OwningProcess -ErrorAction SilentlyContinue
        Write-Host ("$($service.Name): port $($service.Port) is still used by $($owner.ProcessName) (PID $($left.OwningProcess)), " +
            "which this script did not start. Close it in its own terminal.") -ForegroundColor Yellow
    } elseif ($wrappers) {
        Write-Host "$($service.Name): stopped"
    } else {
        Write-Host "$($service.Name): was not running"
    }
}

switch ($Action) {
    "start" {
        if (-not (Test-Path $Python)) {
            Write-Host "backend\.venv is missing. Follow 'Quick start (no Docker)' in README.md once, then run this again." -ForegroundColor Red
            exit 1
        }
        if (-not (Test-Path (Join-Path $Repo "frontend\node_modules"))) {
            Write-Host "frontend\node_modules is missing. Run 'pnpm install' in the frontend folder once, then run this again." -ForegroundColor Red
            exit 1
        }
        if (-not (Get-Command pnpm -ErrorAction SilentlyContinue)) {
            Write-Host "pnpm was not found. Install it (npm install -g pnpm), then run this again." -ForegroundColor Red
            exit 1
        }
        New-Item -ItemType Directory -Force -Path $RunDir | Out-Null
        # The logs are files, not a console: Python must write UTF-8 (Arabic ticket text) and must not buffer.
        $env:PYTHONUTF8 = "1"
        $env:PYTHONUNBUFFERED = "1"
        if ($Production) {
            # What the Docker image sets. The servers started below inherit these variables.
            $env:APP_ENV = "production"
            # http://localhost is not HTTPS: a Secure cookie would not be sent back by every browser.
            if (-not $env:COOKIE_SECURE) { $env:COOKIE_SECURE = "false" }
            # Production has no built-in place for the signing secret: keep it next to the database.
            if (-not $env:JWT_SECRET -and -not $env:JWT_SECRET_FILE) {
                $env:JWT_SECRET_FILE = Join-Path $Repo "backend\.jwt_secret"
            }
            if (-not (Get-Listener 3000)) {
                Write-Host "frontend: building (next build), this takes a minute ..."
                Push-Location (Join-Path $Repo "frontend")
                try {
                    & pnpm build | Out-Host
                    $built = $LASTEXITCODE -eq 0
                } finally {
                    Pop-Location
                }
                if (-not $built) {
                    Write-Host "frontend: the build failed, nothing was started." -ForegroundColor Red
                    exit 1
                }
            }
        }
        $ok = $true
        foreach ($service in $Services) {
            if (-not (Start-AppService $service)) { $ok = $false }
        }
        if (-not $ok) { exit 1 }
        Write-Host ""
        $mode = if ($Production) { " in production mode" } else { "" }
        Write-Host "The app is running$mode at http://localhost:3000 and keeps running after this window is closed."
        Write-Host "Stop it with stop.bat. Logs: $RunDir"
        if (-not $NoBrowser) { Start-Process "http://localhost:3000" }
    }
    "stop" {
        foreach ($service in $Services) { Stop-AppService $service }
    }
    "status" {
        foreach ($service in $Services) {
            $state = if (Test-Url $service.Url) { "running on port $($service.Port)" } else { "not running" }
            Write-Host "$($service.Name): $state"
        }
    }
}
