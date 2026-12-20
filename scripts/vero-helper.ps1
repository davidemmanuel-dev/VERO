<#
.SYNOPSIS
  Vero Helper: lets Vero do a few jobs on this PC, only the ones you switch on in Vero
  (Settings -> Devices), and only after you approve each request.

.DESCRIPTION
  The easy way: double-click "Vero Helper.cmd" in the Vero folder.

  First time: it asks for Vero's address and a pairing code (Vero -> Settings -> Devices ->
  Pair a PC), installs itself for your Windows user only (no administrator), and adds
  itself to Startup so it runs when you sign in. Then it sits by the clock.

  The jobs, and their limits on this PC:
    notify      a pop-up message by the clock
    open        an app or https website from the list you made in Vero
    files       read, list and save text files in Documents\Vero, and nowhere else;
                never files that look like passwords or keys
    screenshot  one picture of the screen, saved in Documents\Vero\Screenshots (never sent)
    lock        locks the screen
    media       play/pause, next, previous, volume up/down, mute

  It never runs commands, types, clicks, installs or deletes anything, and never runs as
  administrator. Its key is kept with Windows' DPAPI, readable only by your Windows user.
  Pause from its icon by the clock. To remove it: run this with -Uninstall, and remove the
  PC in Vero's Settings -> Devices.

  -Run is how Startup starts it; -Uninstall removes it from this PC.
#>
[CmdletBinding()]
param(
    [switch]$Run,
    [switch]$Uninstall
)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

$HelperDir = Join-Path $env:LOCALAPPDATA "VeroHelper"
$ConfigFile = Join-Path $HelperDir "device.json"
$LogFile = Join-Path $HelperDir "helper.log"
$InstalledScript = Join-Path $HelperDir "vero-helper.ps1"
$Startup = [Environment]::GetFolderPath("Startup")
$Shortcut = Join-Path $Startup "Vero Helper.lnk"
$VeroFolder = Join-Path ([Environment]::GetFolderPath("MyDocuments")) "Vero"
$Jobs = @("notify", "open", "files", "screenshot", "lock", "media")
$MaxFile = 200000
$SecretName = '(?i)(^\.env|\.(pem|key|pfx|p12|kdbx|ovpn|ppk)$|^id_(rsa|ed25519|ecdsa)|password|passwd|secret|credential)'

function Write-Log([string]$text) {
    try {
        if (-not (Test-Path $HelperDir)) { New-Item -ItemType Directory -Path $HelperDir | Out-Null }
        Add-Content -Path $LogFile -Value ("{0:u} {1}" -f (Get-Date), $text) -Encoding UTF8
    } catch { }
}

function Test-Admin {
    if (-not $IsWindows -and $PSVersionTable.PSEdition -eq "Core") { return $false }
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    return (New-Object Security.Principal.WindowsPrincipal($id)).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
}

# -- the Vero folder: every file job stays inside it ---------------------------------------
function Resolve-VeroPath([string]$rel, [switch]$AllowRoot) {
    if (-not (Test-Path $VeroFolder)) { New-Item -ItemType Directory -Path $VeroFolder | Out-Null }
    $root = [IO.Path]::GetFullPath($VeroFolder).TrimEnd('\', '/')
    $rel = ("" + $rel).Trim().Replace('/', '\').Trim('\')
    if ($rel -eq "" -or $rel -eq ".") {
        if ($AllowRoot) { return $root }
        throw "Give a file name inside the Vero folder."
    }
    if ($rel -match '[\x00-\x1f:*?"<>|]' -or $rel.StartsWith("~")) { throw "That path isn't allowed." }
    foreach ($part in $rel.Split('\')) {
        if ($part -eq ".." -or $part -eq "") { throw "That path isn't allowed." }
        if ($part -match $SecretName) { throw "The helper doesn't open files that look like passwords or keys." }
    }
    $full = [IO.Path]::GetFullPath((Join-Path $root $rel))
    if (-not $full.StartsWith($root + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
        throw "That path is outside the Vero folder."
    }
    # No links out of the folder: refuse any junction or symbolic link on the way.
    $p = $full
    while ($p.Length -gt $root.Length) {
        if ((Test-Path -LiteralPath $p) -and ((Get-Item -LiteralPath $p -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "That path goes through a link, which the helper doesn't follow."
        }
        $p = Split-Path -Parent $p
    }
    return $full
}

function Invoke-FilesJob($a) {
    switch ("" + $a.op) {
        "list" {
            $dir = Resolve-VeroPath $a.path -AllowRoot
            if (-not (Test-Path -LiteralPath $dir -PathType Container)) { throw "No such folder in the Vero folder." }
            $items = Get-ChildItem -LiteralPath $dir -Force | Where-Object { -not ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) } |
                Select-Object -First 200
            if (-not $items) { return "The folder is empty." }
            return (($items | ForEach-Object {
                if ($_.PSIsContainer) { "$($_.Name)\" } else { "$($_.Name) ($($_.Length) bytes)" }
            }) -join "`n")
        }
        "read" {
            $file = Resolve-VeroPath $a.path
            if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "No such file in the Vero folder." }
            if ((Get-Item -LiteralPath $file).Length -gt $MaxFile) { throw "That file is too big (over 200 KB)." }
            return [IO.File]::ReadAllText($file, [Text.Encoding]::UTF8)
        }
        "write" {
            $file = Resolve-VeroPath $a.path
            $text = "" + $a.content
            if ($text.Length -gt $MaxFile) { throw "That's too much text for one file." }
            $parent = Split-Path -Parent $file
            if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Path $parent | Out-Null }
            [IO.File]::WriteAllText($file, $text, (New-Object Text.UTF8Encoding($false)))
            return "Saved $($a.path) in the Vero folder."
        }
        default { throw "Unknown file job." }
    }
}

# -- the other jobs (Windows only) ---------------------------------------------------------
function Initialize-Windows {
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    if (-not ("VeroKeys" -as [type])) {
        Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class VeroKeys {
    [DllImport("user32.dll")] static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
    [DllImport("user32.dll")] public static extern bool LockWorkStation();
    public static void Press(byte vk) { keybd_event(vk, 0, 1, UIntPtr.Zero); keybd_event(vk, 0, 3, UIntPtr.Zero); }
}
"@
    }
}

$MediaKeys = @{ play_pause = 0xB3; next = 0xB0; previous = 0xB1; volume_up = 0xAF; volume_down = 0xAE; mute = 0xAD }

function Invoke-Job($action) {
    $job = "" + $action.job
    $a = $action.args
    if ($Jobs -notcontains $job) { throw "The helper doesn't do that." }
    switch ($job) {
        "notify" {
            $title = ("" + $a.title).Trim(); if (-not $title) { $title = "Vero" }
            $script:Tray.ShowBalloonTip(10000, $title.Substring(0, [Math]::Min(60, $title.Length)),
                ("" + $a.message).Substring(0, [Math]::Min(300, ("" + $a.message).Length)),
                [System.Windows.Forms.ToolTipIcon]::Info)
            return "Shown."
        }
        "open" {
            $target = ("" + $a.target).Trim()
            if ($target -match '^(?i)(file|javascript|data|ms-|shell):' -or $target.StartsWith("\\")) { throw "That target isn't allowed." }
            if ($target -match '^(?i)http:') { throw "Only https websites can be opened." }
            Start-Process -FilePath $target   # no arguments, ever
            return "Opened $($a.name)."
        }
        "files" { return Invoke-FilesJob $a }
        "screenshot" {
            $dir = Resolve-VeroPath "Screenshots" -AllowRoot
            if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir | Out-Null }
            $bounds = [System.Windows.Forms.SystemInformation]::VirtualScreen
            $bmp = New-Object System.Drawing.Bitmap($bounds.Width, $bounds.Height)
            $g = [System.Drawing.Graphics]::FromImage($bmp)
            try {
                $g.CopyFromScreen($bounds.Location, [System.Drawing.Point]::Empty, $bounds.Size)
                $name = "Screenshot {0:yyyy-MM-dd HHmmss}.png" -f (Get-Date)
                $bmp.Save((Join-Path $dir $name), [System.Drawing.Imaging.ImageFormat]::Png)
            } finally { $g.Dispose(); $bmp.Dispose() }
            return "Saved Screenshots\$name in the Vero folder on this PC (not sent anywhere)."
        }
        "lock" { [void][VeroKeys]::LockWorkStation(); return "Locked." }
        "media" {
            $vk = $MediaKeys["" + $a.action]
            if ($null -eq $vk) { throw "Unknown media button." }
            [VeroKeys]::Press([byte]$vk)
            return "Pressed $($a.action -replace '_', ' ')."
        }
    }
}

# -- talking to Vero -------------------------------------------------------------------------
function Get-Config {
    if (-not (Test-Path $ConfigFile)) { return $null }
    $c = Get-Content -Raw -Path $ConfigFile | ConvertFrom-Json
    $secure = ConvertTo-SecureString $c.token   # DPAPI: only this Windows user can read it
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { $token = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
    return @{ url = $c.url; name = $c.name; token = $token }
}

function Test-VeroUrl([string]$url) {
    if ($url -match '^https://[A-Za-z0-9.-]+(:\d+)?$') { return $true }
    # Plain http only on this PC itself: the key would otherwise travel unencrypted.
    return ($url -match '^http://(localhost|127\.0\.0\.1)(:\d+)?$')
}

function Invoke-Vero([hashtable]$cfg, [string]$method, [string]$path, $body) {
    $h = @{ Authorization = "Bearer $($cfg.token)" }
    if ($null -ne $body) {
        $json = $body | ConvertTo-Json -Depth 5 -Compress
        return Invoke-RestMethod -Method $method -Uri ($cfg.url + $path) -Headers $h -ContentType "application/json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes($json)) -TimeoutSec 15
    }
    return Invoke-RestMethod -Method $method -Uri ($cfg.url + $path) -Headers $h -TimeoutSec 15
}

function Get-Status($err) {
    try { return [int]$err.Exception.Response.StatusCode } catch { return 0 }
}

# -- first run: pair and install ------------------------------------------------------------
function Install-Helper {
    Write-Host "Vero Helper setup" -ForegroundColor Cyan
    Write-Host "It lets Vero do only the jobs you switch on in Vero (Settings -> Devices), and asks you first every time."
    Write-Host ""
    $url = (Read-Host "Vero's address (Enter for http://localhost:3000; on a laptop, your https://...ts.net address)").Trim().TrimEnd('/')
    if (-not $url) { $url = "http://localhost:3000" }
    if (-not (Test-VeroUrl $url)) {
        throw "Use http://localhost:3000 on the PC that runs Vero, or Vero's https:// address (Phone Access shows it)."
    }
    $code = (Read-Host "Pairing code (Vero -> Settings -> Devices -> Pair a PC)").Trim()
    $name = (Read-Host "A name for this PC (Enter for $env:COMPUTERNAME)").Trim()
    if (-not $name) { $name = $env:COMPUTERNAME }
    try {
        $r = Invoke-RestMethod -Method Post -Uri "$url/api/helper/pair" -ContentType "application/json" `
            -Body (@{ code = $code; name = $name } | ConvertTo-Json -Compress) -TimeoutSec 20
    } catch {
        $s = Get-Status $_
        if ($s -eq 403) { throw "That code is wrong or has expired. Make a new one in Vero and try again." }
        if ($s -eq 429) { throw "Too many tries. Wait a few minutes and try again." }
        throw "Couldn't reach Vero at $url. Is it running? ($($_.Exception.Message))"
    }
    Stop-RunningHelper   # one helper per PC, with the new key
    if (-not (Test-Path $HelperDir)) { New-Item -ItemType Directory -Path $HelperDir | Out-Null }
    $protected = ConvertFrom-SecureString (ConvertTo-SecureString $r.token -AsPlainText -Force)
    @{ url = $url; name = $r.name; device_id = $r.device_id; token = $protected } | ConvertTo-Json | Set-Content -Path $ConfigFile -Encoding UTF8
    Copy-Item -Path $PSCommandPath -Destination $InstalledScript -Force
    if (-not (Test-Path $VeroFolder)) { New-Item -ItemType Directory -Path $VeroFolder | Out-Null }

    $ws = New-Object -ComObject WScript.Shell
    $lnk = $ws.CreateShortcut($Shortcut)
    $lnk.TargetPath = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
    $lnk.Arguments = "-NoProfile -STA -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$InstalledScript`" -Run"
    $lnk.Description = "Vero Helper"
    $lnk.Save()
    Write-Log "paired as $($r.name)"
    Write-Host ""
    Write-Host "Done: this PC is paired as '$($r.name)'." -ForegroundColor Green
    Write-Host "Only 'Show a message' is on. Switch on other jobs in Vero -> Settings -> Devices."
    Write-Host "Files Vero may use go in: $VeroFolder"
    Write-Host "It starts by itself when you sign in. Its icon is by the clock (Pause, Quit)."
    Start-Process -FilePath $lnk.TargetPath -ArgumentList $lnk.Arguments -WindowStyle Hidden
}

function Stop-RunningHelper {
    Get-CimInstance Win32_Process -Filter "Name = 'powershell.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like "*VeroHelper*vero-helper.ps1*-Run*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

function Uninstall-Helper {
    Stop-RunningHelper
    Remove-Item -Path $Shortcut -Force -ErrorAction SilentlyContinue
    Remove-Item -Path $HelperDir -Recurse -Force -ErrorAction SilentlyContinue
    Write-Host "Vero Helper is removed from this PC. Your Documents\Vero folder is kept."
    Write-Host "Also remove this PC in Vero -> Settings -> Devices."
}

# -- running: tray icon and a short poll every 3 seconds ---------------------------------------
function Start-Helper {
    Initialize-Windows
    $script:Cfg = Get-Config
    if ($null -eq $script:Cfg) { throw "Not paired yet: double-click 'Vero Helper' in the Vero folder." }
    $script:Paused = $false
    $script:Stopped = $false

    $script:Tray = New-Object System.Windows.Forms.NotifyIcon
    $script:Tray.Icon = [System.Drawing.SystemIcons]::Shield
    $script:Tray.Text = "Vero Helper ($($script:Cfg.name))"
    $script:Tray.Visible = $true
    $menu = New-Object System.Windows.Forms.ContextMenuStrip
    $script:Status = $menu.Items.Add("Vero Helper: starting")
    $script:Status.Enabled = $false
    $script:PauseItem = $menu.Items.Add("Pause")
    $script:PauseItem.add_Click({
        $script:Paused = -not $script:Paused
        $script:PauseItem.Text = if ($script:Paused) { "Resume" } else { "Pause" }
        $script:Status.Text = if ($script:Paused) { "Vero Helper: paused" } else { "Vero Helper: on" }
        Write-Log ("paused=" + $script:Paused)
    })
    $folder = $menu.Items.Add("Open the Vero folder")
    $folder.add_Click({ if (-not (Test-Path $VeroFolder)) { New-Item -ItemType Directory -Path $VeroFolder | Out-Null }; Start-Process explorer.exe $VeroFolder })
    $quit = $menu.Items.Add("Quit")
    $quit.add_Click({ $script:Tray.Visible = $false; [System.Windows.Forms.Application]::Exit() })
    $script:Tray.ContextMenuStrip = $menu

    $script:Timer = New-Object System.Windows.Forms.Timer
    $script:Timer.Interval = 3000
    $script:Timer.add_Tick({
        if ($script:Paused -or $script:Stopped) { return }
        $script:Timer.Stop()
        try {
            $r = Invoke-Vero $script:Cfg "GET" "/api/helper/poll?wait=0" $null
            $script:Status.Text = if ($r.paused) { "Vero Helper: paused in Vero" } else { "Vero Helper: on" }
            if ($r.action -and -not $r.paused) {
                $ok = $true
                try { $text = Invoke-Job $r.action } catch { $ok = $false; $text = $_.Exception.Message }
                Write-Log ("job {0} {1}" -f $r.action.job, $(if ($ok) { "done" } else { "failed: $text" }))
                Invoke-Vero $script:Cfg "POST" "/api/helper/result" @{ action_id = $r.action.id; ok = $ok; text = "" + $text } | Out-Null
            }
        } catch {
            if ((Get-Status $_) -eq 401) {
                $script:Stopped = $true
                $script:Status.Text = "Vero Helper: removed in Vero"
                $script:Tray.ShowBalloonTip(10000, "Vero Helper", "This PC was removed in Vero. Double-click Vero Helper to pair it again.", [System.Windows.Forms.ToolTipIcon]::Warning)
                Write-Log "key refused: stopped"
            } else {
                $script:Status.Text = "Vero Helper: can't reach Vero"
            }
        } finally {
            if (-not $script:Stopped) { $script:Timer.Start() }
        }
    })
    $script:Timer.Start()
    Write-Log "started"
    [System.Windows.Forms.Application]::Run()
    $script:Timer.Stop()
    $script:Tray.Dispose()
    Write-Log "quit"
}

# -- main -----------------------------------------------------------------------------------
if ($env:VERO_HELPER_TEST -eq "1") { return }   # tests load the functions only
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
if (Test-Admin) {
    Write-Host "Please run Vero Helper as your normal Windows user, not as administrator." -ForegroundColor Yellow
    exit 1
}
if ($Uninstall) { Uninstall-Helper; exit 0 }
if ($Run) { Start-Helper; exit 0 }
if (Test-Path $ConfigFile) {
    $again = Read-Host "This PC is already paired. Pair it again (for example after 'Disconnect all')? [y/N]"
    if ($again -notmatch '^(y|yes)$') {
        Write-Host "Starting the helper (its icon is by the clock)."
        if (Test-Path $InstalledScript) {
            Start-Process -FilePath (Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe") `
                -ArgumentList "-NoProfile -STA -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$InstalledScript`" -Run" -WindowStyle Hidden
        }
        exit 0
    }
}
try { Install-Helper } catch { Write-Host ""; Write-Host $_.Exception.Message -ForegroundColor Yellow; exit 1 }
