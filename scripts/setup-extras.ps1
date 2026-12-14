<#
.SYNOPSIS
  Turns on Vero's extras in .env: private web search (SearXNG), local AI (Ollama), and,
  if you want, Telegram and Google (Gmail, Calendar, Drive).

.DESCRIPTION
  Run it from the folder that holds docker-compose.yml:
      powershell -ExecutionPolicy Bypass -File scripts\setup-extras.ps1

  - Adds only settings that are missing; a setting you already have is left alone.
  - Copies .env to .env.backup-<date> before changing it.
  - Keys are typed here, hidden, and go only into .env. Nothing is printed or sent anywhere.
  - Then start Vero with: docker compose up -d --build
#>
[CmdletBinding()]
param(
    [switch]$SkipSearch,
    [switch]$SkipLocalAI,
    [switch]$NoPrompts
)
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$envFile = Join-Path $root ".env"
if (-not (Test-Path (Join-Path $root "docker-compose.yml"))) {
    throw "Can't find docker-compose.yml next to the scripts folder ($root)."
}
if (-not (Test-Path $envFile)) {
    Copy-Item (Join-Path $root ".env.example") $envFile
    Write-Host "Created .env from .env.example."
}

# .env is read and written as UTF-8 without a BOM, with LF line ends (what Docker expects).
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

function Test-Setting([string]$name) {
    $i = Find-Setting $name
    return ($i -ge 0 -and ($lines[$i] -replace "^[^=]*=", "").Trim() -ne "")
}

$added = New-Object System.Collections.Generic.List[string]
function Set-Missing([string]$name, [string]$value) {
    if (Test-Setting $name) { return }
    $i = Find-Setting $name
    if ($i -ge 0) { $lines[$i] = "$name=$value" } else { $lines.Add("$name=$value") }
    $added.Add($name)
}

function Read-Secret([string]$prompt) {
    $secure = Read-Host -Prompt $prompt -AsSecureString
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr).Trim() }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
}

function Ask-YesNo([string]$question) {
    if ($NoPrompts) { return $false }
    $a = Read-Host "$question [y/N]"
    return $a -match "^(y|yes)$"
}

# -- Containers: which extras Docker starts ----------------------------------------------
$profiles = @()
$current = Find-Setting "COMPOSE_PROFILES"
if ($current -ge 0) {
    $profiles = @((($lines[$current] -replace "^[^=]*=", "").Split(",") | ForEach-Object { $_.Trim() }) | Where-Object { $_ })
}
if (-not $SkipSearch -and $profiles -notcontains "search") { $profiles += "search" }
if (-not $SkipLocalAI -and $profiles -notcontains "local-ai") { $profiles += "local-ai" }
$joined = "COMPOSE_PROFILES=" + ($profiles -join ",")
if ($current -ge 0) {
    if ($lines[$current] -ne $joined) { $lines[$current] = $joined; $added.Add("COMPOSE_PROFILES") }
} elseif ($profiles.Count -gt 0) {
    $lines.Add($joined); $added.Add("COMPOSE_PROFILES")
}

if (-not $SkipSearch) {
    Set-Missing "VERO_SEARCH_PROVIDER" "searxng"
    Set-Missing "VERO_SEARXNG_URL" "http://searxng:8080"
}
if (-not $SkipLocalAI) {
    Set-Missing "VERO_OPENAI_COMPAT" '[{"name":"ollama","base_url":"http://ollama:11434/v1","models":["llama3.2:3b"],"local":true}]'
    Set-Missing "VERO_PRIVATE_MODEL" "ollama:llama3.2:3b"
    Set-Missing "VERO_EMBEDDING_PROVIDER" "openai_compat"
    Set-Missing "VERO_EMBEDDING_BASE_URL" "http://ollama:11434/v1"
    Set-Missing "VERO_EMBEDDING_MODEL" "nomic-embed-text"
}

# -- Telegram (optional) -------------------------------------------------------------------
if (-not (Test-Setting "VERO_TELEGRAM_BOT_TOKEN") -and (Ask-YesNo "Set up Telegram now? (you need a bot token from @BotFather)")) {
    $token = Read-Secret "Paste the bot token (hidden)"
    if ($token -match "^\d{5,}:[A-Za-z0-9_-]{30,}$") {
        Set-Missing "VERO_TELEGRAM_BOT_TOKEN" $token
        $name = (Read-Host "The bot's username, without @ (Enter to skip)").Trim().TrimStart("@")
        if ($name -match "^[A-Za-z0-9_]{5,32}$") { Set-Missing "VERO_TELEGRAM_BOT_USERNAME" $name }
    } else {
        Write-Warning "That doesn't look like a bot token (digits, a colon, then letters). Telegram skipped."
    }
    $token = $null
}

# -- Google (optional) ---------------------------------------------------------------------
if (-not (Test-Setting "VERO_GOOGLE_CLIENT_ID") -and (Ask-YesNo "Set up Gmail and Calendar now? (you need your Google OAuth client, see docs\extras.md)")) {
    $id = (Read-Host "Client ID (ends in .apps.googleusercontent.com)").Trim()
    $secret = Read-Secret "Client secret (hidden)"
    if ($id -match "^[A-Za-z0-9-]+\.apps\.googleusercontent\.com$" -and $secret -match "^[A-Za-z0-9_-]{10,}$") {
        Set-Missing "VERO_GOOGLE_CLIENT_ID" $id
        Set-Missing "VERO_GOOGLE_CLIENT_SECRET" $secret
    } else {
        Write-Warning "That client ID or secret doesn't look right. Google skipped."
    }
    $secret = $null
}

# -- Save ------------------------------------------------------------------------------------
$updated = ($lines -join "`n")
if ($updated -eq $original) {
    Write-Host "Nothing to change: .env already has these settings."
} else {
    $backup = "$envFile.backup-" + (Get-Date -Format "yyyyMMdd-HHmmss")
    Copy-Item $envFile $backup
    [IO.File]::WriteAllText($envFile, $updated + "`n", $utf8)
    Write-Host ("Updated .env (backup: " + (Split-Path -Leaf $backup) + "). Set: " + (($added | Select-Object -Unique) -join ", "))
}
Write-Host ""
Write-Host "Next: docker compose up -d --build"
if (-not $SkipLocalAI) {
    Write-Host "The first start downloads the local AI models (a few GB). Watch it with: docker compose logs -f ollama-models"
}
