<#
.SYNOPSIS
  Starts Vero on this Windows PC, step by step, and opens it in your browser.

.DESCRIPTION
  The easy way: double-click "Start Vero.cmd" in the Vero folder. Or run:
      powershell -ExecutionPolicy Bypass -File scripts\start-vero.ps1

  What it does:
  1. Checks that Docker Desktop is installed, and starts it if it isn't running.
  2. Makes the .env settings file if there isn't one, and asks for your Claude API key
     (typed hidden, written only to .env, never printed or sent anywhere else).
  3. Builds and starts Vero (the first time takes 5 to 15 minutes).
  4. Runs "vero doctor" to check the setup.
  5. Shows your one-time setup code if you haven't made your account yet.
  6. Opens http://localhost:3000.

  Running it again is safe: it only does what is still missing.
#>
[CmdletBinding()]
param(
    [switch]$NoBrowser
)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"   # no progress bars over the messages

$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$envFile = Join-Path $root ".env"
$url = "http://localhost:3000"

function Say([string]$text) { Write-Host $text }
function Step([string]$text) { Write-Host ""; Write-Host "== $text" -ForegroundColor Cyan }
function Good([string]$text) { Write-Host "   OK: $text" -ForegroundColor Green }
function Stop-WithHelp([string]$text) {
    Write-Host ""
    Write-Host $text -ForegroundColor Yellow
    Write-Host ""
    exit 1
}

# Runs docker with the given arguments; returns its exit code. Output is shown unless -Quiet.
function Invoke-Docker([string[]]$arguments, [switch]$Quiet) {
    $old = $ErrorActionPreference
    $ErrorActionPreference = "Continue"   # docker writes progress to stderr; that is not an error
    try {
        if ($Quiet) { & docker @arguments *> $null } else { & docker @arguments 2>&1 | ForEach-Object { "$_" } | Write-Host }
        return $LASTEXITCODE
    } finally { $ErrorActionPreference = $old }
}

function Get-DockerOutput([string[]]$arguments) {
    $old = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try { return (& docker @arguments 2>$null | Out-String) } finally { $ErrorActionPreference = $old }
}

if (-not (Test-Path (Join-Path $root "docker-compose.yml"))) {
    Stop-WithHelp "Can't find docker-compose.yml in $root. Keep this script in the 'scripts' folder inside the Vero folder."
}

# -- 1. Docker Desktop ---------------------------------------------------------------------
Step "1 of 5: Checking Docker Desktop"
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Say "Docker Desktop is not installed. Vero runs inside it."
    Say "Opening the download page: https://www.docker.com/products/docker-desktop/"
    Start-Process "https://www.docker.com/products/docker-desktop/"
    Stop-WithHelp ("Install Docker Desktop (keep the default options), restart your PC when it asks,`n" +
        "open Docker Desktop once and accept its terms, then double-click 'Start Vero' again.")
}

if ((Invoke-Docker @("info") -Quiet) -ne 0) {
    $exe = Join-Path $env:ProgramFiles "Docker\Docker\Docker Desktop.exe"
    if (Test-Path $exe) {
        Say "Docker Desktop isn't running yet. Starting it..."
        Start-Process $exe
    } else {
        Say "Docker Desktop isn't running. Please open it from the Start menu."
    }
    Say "Waiting for Docker to be ready (this can take a minute or two)..."
    $ready = $false
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Seconds 5
        if ((Invoke-Docker @("info") -Quiet) -eq 0) { $ready = $true; break }
    }
    if (-not $ready) {
        Stop-WithHelp ("Docker Desktop didn't become ready. Open Docker Desktop and wait until it says`n" +
            "'Engine running' at the bottom left (accept its terms if it asks), then try again.")
    }
}
Good "Docker Desktop is running."

# -- 2. Settings file (.env) and the Claude key ---------------------------------------------
Step "2 of 5: Checking your settings"
$txt = Join-Path $root ".env.txt"
if (-not (Test-Path $envFile) -and (Test-Path $txt)) {
    # Notepad likes to save ".env" as ".env.txt".
    Rename-Item $txt ".env"
    Say "Renamed .env.txt to .env (Notepad adds .txt by itself)."
}
if (-not (Test-Path $envFile)) {
    Copy-Item (Join-Path $root ".env.example") $envFile
    Say "Made your settings file (.env)."
}

# .env is read and written as UTF-8 without a BOM, with LF line ends (what Docker expects).
$utf8 = New-Object System.Text.UTF8Encoding($false)
$text = [IO.File]::ReadAllText($envFile, $utf8)
$lines = New-Object System.Collections.Generic.List[string]
foreach ($l in ($text.TrimStart([char]0xFEFF) -replace "`r`n", "`n").Split("`n")) { $lines.Add($l) }

# Older versions wrote their low limits (8 steps, $0.50) into .env, where they would hide
# today's defaults. Only when both are still exactly as shipped: your own numbers stay.
$oldTurns = $lines.FindIndex({ param($l) $l -match "^VERO_MAX_TURNS=8\s*$" })
$oldBudget = $lines.FindIndex({ param($l) $l -match "^VERO_MAX_BUDGET_USD=0\.50\s*$" })
if ($oldTurns -ge 0 -and $oldBudget -ge 0) {
    $lines[$oldTurns] = "# VERO_MAX_TURNS=25"
    $lines[$oldBudget] = "# VERO_MAX_BUDGET_USD=1.00"
    [IO.File]::WriteAllText($envFile, (($lines -join "`n").TrimEnd("`n") + "`n"), $utf8)
    Good "Raised the old task limits in .env (8 steps, `$0.50) to the new defaults."
}

$keyLine = -1
for ($i = 0; $i -lt $lines.Count; $i++) {
    if ($lines[$i] -match "^\s*ANTHROPIC_API_KEY\s*=") { $keyLine = $i; break }
}
$key = ""
if ($keyLine -ge 0) { $key = ($lines[$keyLine] -replace "^[^=]*=", "").Trim().Trim('"').Trim("'") }

if (-not $key.StartsWith("sk-ant-")) {
    Say "Vero needs a Claude API key. Get one here (you can copy it from the page):"
    Say "   https://console.anthropic.com/settings/keys"
    Say "It starts with sk-ant-. Paste it below (right-click pastes). It stays hidden."
    for ($try = 0; $try -lt 3; $try++) {
        $secure = Read-Host -Prompt "Claude API key" -AsSecureString
        $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
        try { $key = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr).Trim().Trim('"').Trim("'") }
        finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
        if ($key.StartsWith("sk-ant-") -and $key -notmatch "\s") { break }
        Say "That doesn't look like a Claude key (it should start with sk-ant- and have no spaces). Try again."
        $key = ""
    }
    if (-not $key) { Stop-WithHelp "No key saved. Get your key from the page above and run Start Vero again." }
    if ($keyLine -ge 0) { $lines[$keyLine] = "ANTHROPIC_API_KEY=$key" } else { $lines.Insert(0, "ANTHROPIC_API_KEY=$key") }
    [IO.File]::WriteAllText($envFile, (($lines -join "`n").TrimEnd("`n") + "`n"), $utf8)
    Good "Key saved in .env."
} else {
    Good "Claude API key is set."
}

# -- 3. Build and start ---------------------------------------------------------------------
Step "3 of 5: Starting Vero (the first time takes 5 to 15 minutes; later starts take seconds)"
if ((Invoke-Docker @("compose", "up", "-d", "--build")) -ne 0) {
    Stop-WithHelp ("Vero didn't start. The lines above say why. Common fixes:`n" +
        " - No internet: the first start downloads parts of Vero. Connect and try again.`n" +
        " - 'port is already allocated': something else uses port 3000. Restart your PC and try again.`n" +
        " - Not enough disk space: free a few GB and try again.")
}

Say "Waiting for Vero to answer..."
$up = $false
for ($i = 0; $i -lt 60; $i++) {
    try {
        $r = Invoke-WebRequest -Uri "$url/api/auth/status" -UseBasicParsing -TimeoutSec 5
        if ($r.StatusCode -eq 200) { $up = $true; break }
    } catch { }
    Start-Sleep -Seconds 3
}
if (-not $up) {
    Invoke-Docker @("compose", "logs", "--tail", "30", "api") | Out-Null
    Stop-WithHelp "Vero started but isn't answering yet. Wait a minute and run Start Vero again. The lines above may say why."
}
Good "Vero is running."

# -- 4. vero doctor ------------------------------------------------------------------------
Step "4 of 5: Checking the setup (vero doctor)"
$code = Invoke-Docker @("compose", "exec", "-T", "api", "vero", "doctor")
if ($code -ne 0) {
    Say ""
    Write-Host "A FAIL above means something needs fixing: follow its 'Fix:' line, then run Start Vero again." -ForegroundColor Yellow
    Say "WARN lines are optional extras (voice, web search, backups). Vero works without them."
} else {
    Good "Nothing is broken. WARN lines, if any, are optional extras."
}

# -- 5. Setup code and browser ---------------------------------------------------------------
Step "5 of 5: Opening Vero"
$setupRequired = $false
try {
    $status = Invoke-RestMethod -Uri "$url/api/auth/status" -TimeoutSec 5
    $setupRequired = [bool]$status.setup_required
} catch { }
if ($setupRequired) {
    $logs = Get-DockerOutput @("compose", "logs", "--no-log-prefix", "api")
    $m = [regex]::Matches($logs, "SETUP CODE[^>]*>>>\s*(\S+)")
    if ($m.Count -gt 0) {
        $setupCode = $m[$m.Count - 1].Groups[1].Value
        Say ""
        Write-Host "First time? Make your account with this one-time setup code:" -ForegroundColor Green
        Say ""
        Write-Host "     $setupCode" -ForegroundColor White
        Say ""
        try { Set-Clipboard -Value $setupCode -ErrorAction Stop; Say "(It's copied: press Ctrl+V on the setup page to paste it.)" } catch { }
    } elseif (Select-String -Path $envFile -Pattern "^\s*VERO_SETUP_TOKEN\s*=\s*\S" -Quiet) {
        Say "Make your account with the setup code you set as VERO_SETUP_TOKEN in .env."
    }
}
if (-not $NoBrowser) { Start-Process $url }
Say ""
Write-Host "Vero is at $url  (bookmark it)." -ForegroundColor Green
Say "It keeps running in the background while Docker Desktop is open, and starts again"
Say "by itself when Docker Desktop starts. To turn it off, double-click 'Stop Vero'."
Say ""
