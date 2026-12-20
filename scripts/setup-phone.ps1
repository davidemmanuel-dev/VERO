<#
.SYNOPSIS
  Lets you open Vero on your phone, from anywhere, for free, using Tailscale.

.DESCRIPTION
  The easy way: double-click "Phone Access.cmd" in the Vero folder. Or run:
      powershell -ExecutionPolicy Bypass -File scripts\setup-phone.ps1

  What it does:
  1. Checks that Tailscale is installed and signed in on this PC.
  2. Runs "tailscale serve" so this PC's private https address
     (https://<pc-name>.<tailnet>.ts.net) shows Vero. Only devices signed in to
     YOUR Tailscale account can open it. Nothing is opened to the internet, and
     Vero's port stays on 127.0.0.1.
  3. Sets VERO_PUBLIC_ORIGIN in .env to that address, and VERO_EXTRA_ORIGINS to
     http://localhost:3000 so this PC can keep using the old address.
  4. Restarts Vero so it uses the new address.

  Undo: run  tailscale serve reset  and remove the two lines from .env.
  Running it again is safe.
#>
[CmdletBinding()]
param()
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$envFile = Join-Path $root ".env"

function Say([string]$text) { Write-Host $text }
function Step([string]$text) { Write-Host ""; Write-Host "== $text" -ForegroundColor Cyan }
function Good([string]$text) { Write-Host "   OK: $text" -ForegroundColor Green }
function Stop-WithHelp([string]$text) {
    Write-Host ""
    Write-Host $text -ForegroundColor Yellow
    Write-Host ""
    exit 1
}

if (-not (Test-Path $envFile)) {
    Stop-WithHelp "Vero isn't set up yet. Double-click 'Start Vero' first, then run this again."
}

# -- 1. Tailscale ----------------------------------------------------------------------------
Step "1 of 4: Checking Tailscale"
$ts = (Get-Command tailscale -ErrorAction SilentlyContinue).Source
if (-not $ts) {
    $guess = Join-Path $env:ProgramFiles "Tailscale\tailscale.exe"
    if (Test-Path $guess) { $ts = $guess }
}
if (-not $ts) {
    Say "Tailscale is not installed. It's free, and it links your phone to this PC privately."
    Say "Opening the download page: https://tailscale.com/download/windows"
    Start-Process "https://tailscale.com/download/windows"
    Stop-WithHelp ("Install Tailscale, sign in (a Google account is fine), then double-click`n" +
        "'Phone Access' again.")
}

function Get-TailscaleStatus {
    $old = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try { $raw = & $ts status --json 2>$null | Out-String } finally { $ErrorActionPreference = $old }
    if (-not $raw.Trim()) { return $null }
    try { return $raw | ConvertFrom-Json } catch { return $null }
}

$status = Get-TailscaleStatus
if (-not $status -or $status.BackendState -ne "Running") {
    Say "Tailscale isn't signed in yet. Starting the sign-in in your browser..."
    $old = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    try { & $ts up 2>&1 | ForEach-Object { "$_" } | Write-Host } finally { $ErrorActionPreference = $old }
    $status = Get-TailscaleStatus
}
if (-not $status -or $status.BackendState -ne "Running") {
    Stop-WithHelp ("Tailscale still isn't connected. Click the Tailscale icon by the clock,`n" +
        "choose 'Log in', finish in the browser, then run 'Phone Access' again.")
}
$dns = ("" + $status.Self.DNSName).TrimEnd(".")
if ($dns -notmatch "^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+\.ts\.net$") {
    Stop-WithHelp ("This PC has no .ts.net name yet. In the Tailscale admin console, open DNS`n" +
        "(https://login.tailscale.com/admin/dns), turn on MagicDNS, then run this again.")
}
$origin = "https://$dns"
Good "This PC is $dns"

# -- 2. tailscale serve ------------------------------------------------------------------------
Step "2 of 4: Sharing Vero privately at $origin"
Say "If a link appears below, open it, click Enable (it turns on free https certificates"
Say "for your Tailscale devices), and come back: this window carries on by itself."
$old = $ErrorActionPreference; $ErrorActionPreference = "Continue"
try {
    & $ts serve --bg http://127.0.0.1:3000 2>&1 | ForEach-Object { "$_" } | Write-Host
    $code = $LASTEXITCODE
} finally { $ErrorActionPreference = $old }
if ($code -ne 0) {
    Stop-WithHelp ("'tailscale serve' didn't work. Make sure HTTPS is on at`n" +
        "https://login.tailscale.com/admin/dns (HTTPS Certificates: Enable), then run this again.")
}
Good "Tailscale now passes $origin to Vero on this PC"

# -- 3. .env ----------------------------------------------------------------------------------
Step "3 of 4: Telling Vero its new address"
$utf8 = New-Object System.Text.UTF8Encoding($false)
$text = [IO.File]::ReadAllText($envFile, $utf8)
$lines = New-Object System.Collections.Generic.List[string]
foreach ($l in ($text -replace "`r`n", "`n").Split("`n")) { $lines.Add($l) }
while ($lines.Count -gt 0 -and $lines[$lines.Count - 1] -eq "") { $lines.RemoveAt($lines.Count - 1) }
$original = ($lines -join "`n")

function Find-Setting([string]$name) {
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match ("^\s*" + [regex]::Escape($name) + "\s*=(.*)$")) { return $i }
    }
    return -1
}
function Set-Setting([string]$name, [string]$value) {
    $i = Find-Setting $name
    if ($i -ge 0) { $lines[$i] = "$name=$value" } else { $lines.Add("$name=$value") }
}

Set-Setting "VERO_PUBLIC_ORIGIN" $origin
$extra = @("http://localhost:3000")
$i = Find-Setting "VERO_EXTRA_ORIGINS"
if ($i -ge 0) {
    $have = @((($lines[$i] -replace "^[^=]*=", "").Split(",") | ForEach-Object { $_.Trim() }) | Where-Object { $_ -and $_ -ne $origin })
    $extra = @($have + $extra | Select-Object -Unique)
}
Set-Setting "VERO_EXTRA_ORIGINS" ($extra -join ",")

$updated = ($lines -join "`n")
if ($updated -ne $original) {
    $backup = "$envFile.backup-" + (Get-Date -Format "yyyyMMdd-HHmmss")
    Copy-Item $envFile $backup
    [IO.File]::WriteAllText($envFile, $updated + "`n", $utf8)
    Good ("Updated .env (backup: " + (Split-Path -Leaf $backup) + ")")
} else {
    Good ".env already had this address"
}

# -- 4. Restart Vero ----------------------------------------------------------------------------
Step "4 of 4: Restarting Vero"
$old = $ErrorActionPreference; $ErrorActionPreference = "Continue"
try {
    & docker compose up -d 2>&1 | ForEach-Object { "$_" } | Write-Host
    $code = $LASTEXITCODE
} finally { $ErrorActionPreference = $old }
if ($code -ne 0) {
    Stop-WithHelp "Vero didn't restart. Open Docker Desktop, wait until it's running, then double-click 'Start Vero'."
}
Good "Vero restarted"

try { Set-Clipboard -Value $origin } catch { }
Write-Host ""
Write-Host "Done. Vero's phone address is:" -ForegroundColor Green
Write-Host ""
Write-Host "   $origin" -ForegroundColor White
Write-Host ""
Say "(It's copied, so you can paste it into a message to yourself.)"
Say ""
Say "On your phone:"
Say "  1. Install the Tailscale app and sign in with the SAME account as on this PC."
Say "  2. Open Chrome and go to the address above. Sign in to Vero as usual."
Say "  3. Chrome menu (three dots) > Add to Home screen > Install, to get the Vero app icon."
Say ""
Say "This PC must be on, with Docker Desktop and Tailscale running, for the phone to reach Vero."
