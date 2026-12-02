# Melli Nachtarbeit: richtet auf einem Windows-Rechner ein Linux (WSL, Ubuntu) ein, in dem OpenCode
# Programmier-Auftraege von Hermes annimmt. Als Administrator in PowerShell starten (als der normale Benutzer
# des Rechners, nur "Als Administrator ausfuehren"). Kann gefahrlos mehrmals laufen, z. B. nach einem Neustart.
#
# Was es tut:
#  - WSL 2 mit Ubuntu, gespiegeltes Netzwerk (WSL ist unter der Adresse des Rechners erreichbar), bleibt dauerhaft an
#  - Linux-Benutzer "agent" ohne Passwort, nur mit dem SSH-Schluessel von Hermes erreichbar, SSH auf Port 2222
#    (der normale Windows-SSH auf Port 22 bleibt unveraendert)
#  - Firewall: Port 2222 nur fuer den Pool-Rechner (HoasIp)
#  - OpenCode, Git und das Werkzeug "nachtarbeit" fuer den Benutzer agent
#  - Aufgabe "Melli Nachtarbeit (WSL)" haelt WSL ab dem Start von Windows wach; Ruhezustand am Netzteil aus
param(
  [Parameter(Mandatory = $true)][string]$HermesKey,
  [string]$HoasIp = "192.168.178.55",
  [string]$Distro = "Ubuntu",
  [string]$ToolUrl = "https://raw.githubusercontent.com/strhwste/melli/main/scripts/nachtarbeit"
)
# "Continue": Windows PowerShell 5.1 would treat any stderr line of wsl/apt as a fatal error. Important cmdlets use -ErrorAction Stop.
$ErrorActionPreference = "Continue"
$env:WSL_UTF8 = "1"
function Say($t) { Write-Host "==> $t" -ForegroundColor Cyan }
function Stop-With($t) { Write-Host "ABBRUCH: $t" -ForegroundColor Red; throw "Einrichtung abgebrochen" }   # throw, not exit: exit would close the window when run as a one-liner

# ---------------------------------------------------------------- Voraussetzungen
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { Stop-With "Bitte PowerShell mit 'Als Administrator ausfuehren' starten." }
$build = [Environment]::OSVersion.Version.Build
if ($build -lt 22621) { Stop-With "Windows-Build $build ist zu alt. Noetig ist Windows 11 22H2 (Build 22621) oder neuer, sonst ist WSL im Heimnetz nicht erreichbar." }
$HermesKey = $HermesKey.Trim()
if ($HermesKey -notmatch '^ssh-ed25519 [A-Za-z0-9+/=]+( [A-Za-z0-9@._-]+)?$') { Stop-With "Der Schluessel sieht nicht aus wie 'ssh-ed25519 AAAA... name'." }
if ($HoasIp -notmatch '^\d{1,3}(\.\d{1,3}){3}$') { Stop-With "HoasIp ist keine IPv4-Adresse." }
if ($Distro -notmatch '^[A-Za-z0-9.-]+$') { Stop-With "Ungueltiger Distro-Name." }
$user = "$env:USERDOMAIN\$env:USERNAME"
Say "Windows-Build $build, Benutzer $user"

# ---------------------------------------------------------------- WSL und Ubuntu
Say "WSL aktualisieren"
wsl.exe --update 2>&1 | Out-Host
wsl.exe --set-default-version 2 2>&1 | Out-Null

function Test-Distro { (wsl.exe -l -q 2>$null) -replace "`0", "" | ForEach-Object { $_.Trim() } | Where-Object { $_ -eq $Distro } }
function Test-Root { wsl.exe -d $Distro -u root -- true 2>$null; return ($LASTEXITCODE -eq 0) }

if (-not (Test-Distro)) {
  Say "$Distro installieren (dauert ein paar Minuten)"
  wsl.exe --install -d $Distro --no-launch 2>&1 | Out-Host
}
if (-not (Test-Root)) {
  $exe = Get-Command "$($Distro.ToLower() -replace '[^a-z0-9]', '')*.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($exe) { & $exe.Source install --root 2>&1 | Out-Host }
}
if (-not (Test-Root)) {
  Write-Host ""
  Write-Host "WSL ist installiert, braucht aber einen Neustart von Windows." -ForegroundColor Yellow
  Write-Host "Bitte neu starten und dieses Skript danach genauso noch einmal ausfuehren." -ForegroundColor Yellow
  return
}

# ---------------------------------------------------------------- .wslconfig: gespiegeltes Netzwerk, nie schlafen
Say ".wslconfig setzen"
$cfg = Join-Path $env:USERPROFILE ".wslconfig"
$lines = @(); if (Test-Path $cfg) { $lines = @(Get-Content $cfg) }
$want = [ordered]@{ "networkingMode" = "mirrored"; "vmIdleTimeout" = "-1" }
$out = New-Object System.Collections.Generic.List[string]; $inWsl2 = $false; $seen = @{}; $hadSection = $false
foreach ($l in $lines) {
  if ($l -match '^\s*\[(.+)\]\s*$') {
    if ($inWsl2) { foreach ($k in $want.Keys) { if (-not $seen[$k]) { $out.Add("$k=$($want[$k])"); $seen[$k] = $true } } }
    $inWsl2 = ($Matches[1].Trim().ToLower() -eq "wsl2"); if ($inWsl2) { $hadSection = $true }
    $out.Add($l); continue
  }
  if ($inWsl2 -and $l -match '^\s*([A-Za-z]+)\s*=') {
    $k = $want.Keys | Where-Object { $_ -ieq $Matches[1] } | Select-Object -First 1
    if ($k) { $out.Add("$k=$($want[$k])"); $seen[$k] = $true; continue }
  }
  $out.Add($l)
}
if ($inWsl2) { foreach ($k in $want.Keys) { if (-not $seen[$k]) { $out.Add("$k=$($want[$k])") } } }
if (-not $hadSection) { $out.Add("[wsl2]"); foreach ($k in $want.Keys) { $out.Add("$k=$($want[$k])") } }
[IO.File]::WriteAllText($cfg, (($out -join "`n") + "`n"), (New-Object Text.UTF8Encoding $false))

# ---------------------------------------------------------------- Einrichtung im Linux
Say "Linux einrichten: Benutzer agent, SSH auf Port 2222, Git, OpenCode, nachtarbeit"
$bash = @'
set -e
export DEBIAN_FRONTEND=noninteractive
grep -qs '^systemd=true' /etc/wsl.conf || printf '[boot]\nsystemd=true\n' >> /etc/wsl.conf
apt-get update -qq
apt-get install -y -qq openssh-server git curl ca-certificates unzip tar util-linux procps >/dev/null
id agent >/dev/null 2>&1 || useradd -m -s /bin/bash agent
passwd -l agent >/dev/null
install -d -m 700 -o agent -g agent /home/agent/.ssh
touch /home/agent/.ssh/authorized_keys
grep -qxF '__KEY__' /home/agent/.ssh/authorized_keys || echo '__KEY__' >> /home/agent/.ssh/authorized_keys
chown agent:agent /home/agent/.ssh/authorized_keys; chmod 600 /home/agent/.ssh/authorized_keys
cat > /etc/ssh/sshd_config.d/10-melli-nachtarbeit.conf <<'EOF'
# Melli Nachtarbeit: nur Hermes (vom Pool-Rechner) mit Schluessel, nur Benutzer agent
Port 2222
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
AllowUsers agent@__HOAS__ agent@127.0.0.1
ClientAliveInterval 60
EOF
systemctl disable ssh.socket >/dev/null 2>&1 || true
systemctl enable ssh.service >/dev/null 2>&1 || true
curl -fsSL '__TOOL__' -o /usr/local/bin/nachtarbeit
head -1 /usr/local/bin/nachtarbeit | grep -q '^#!/bin/bash' || { echo "nachtarbeit konnte nicht geladen werden"; exit 1; }
chmod 755 /usr/local/bin/nachtarbeit
su - agent -c 'test -x ~/.opencode/bin/opencode || curl -fsSL https://opencode.ai/install | bash' >/dev/null
test -x /home/agent/.opencode/bin/opencode || { echo "OpenCode-Installation fehlgeschlagen"; exit 1; }
grep -qs 'opencode/bin' /home/agent/.profile || echo 'export PATH="$HOME/.opencode/bin:$PATH"' >> /home/agent/.profile
su - agent -c 'mkdir -p ~/projekte ~/nachtarbeit && git config --global init.defaultBranch main && git config --global user.name "Nachtarbeit (Hermes)" && git config --global user.email nachtarbeit@localhost'
echo LINUX-OK
'@
$bash = $bash.Replace("__KEY__", $HermesKey).Replace("__HOAS__", $HoasIp).Replace("__TOOL__", $ToolUrl) -replace "`r", ""
$tmp = Join-Path $env:TEMP "melli-nachtarbeit-setup.sh"
[IO.File]::WriteAllText($tmp, $bash, (New-Object Text.UTF8Encoding $false))
$wslTmp = (wsl.exe -d $Distro -u root -- wslpath -a ($tmp -replace '\\', '/')).Trim()
$res = wsl.exe -d $Distro -u root -- bash $wslTmp 2>&1
$res | Out-Host
Remove-Item $tmp -Force
if (-not ($res -match 'LINUX-OK')) { Stop-With "Die Einrichtung im Linux hat nicht geklappt (siehe oben)." }

# ---------------------------------------------------------------- Firewall: Port 2222 nur vom Pool-Rechner
Say "Firewall: Port 2222 nur fuer $HoasIp"
$wslId = "{40E0AC32-46A5-438A-A0B2-2B479E8F2E90}"
if (Get-Command New-NetFirewallHyperVRule -ErrorAction SilentlyContinue) {
  Remove-NetFirewallHyperVRule -Name "MelliNachtarbeitSSH" -ErrorAction SilentlyContinue
  New-NetFirewallHyperVRule -Name "MelliNachtarbeitSSH" -DisplayName "Melli Nachtarbeit SSH (WSL)" -Direction Inbound `
    -VMCreatorId $wslId -Protocol TCP -LocalPorts 2222 -RemoteAddresses $HoasIp -Action Allow -ErrorAction Stop | Out-Null
}
Remove-NetFirewallRule -Name "MelliNachtarbeitSSH" -ErrorAction SilentlyContinue
New-NetFirewallRule -Name "MelliNachtarbeitSSH" -DisplayName "Melli Nachtarbeit SSH (WSL)" -Direction Inbound `
  -Protocol TCP -LocalPort 2222 -RemoteAddress $HoasIp -Action Allow -Profile Any -ErrorAction Stop | Out-Null

# ---------------------------------------------------------------- nie schlafen am Netzteil
Say "Energie: am Netzteil kein Ruhezustand"
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0

# ---------------------------------------------------------------- WSL ab Windows-Start wach halten
Say "Aufgabe 'Melli Nachtarbeit (WSL)' anlegen"
$act = New-ScheduledTaskAction -Execute "$env:WINDIR\System32\wsl.exe" -Argument "-d $Distro -u root -- /bin/sleep infinity"
$trg = @((New-ScheduledTaskTrigger -AtStartup), (New-ScheduledTaskTrigger -AtLogOn -User $user))
$pr = New-ScheduledTaskPrincipal -UserId $user -LogonType S4U -RunLevel Limited
$set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) `
  -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "Melli Nachtarbeit (WSL)" -Action $act -Trigger $trg -Principal $pr -Settings $set -Force -ErrorAction Stop | Out-Null

# ---------------------------------------------------------------- neu starten, damit .wslconfig und systemd gelten
Say "WSL neu starten"
Stop-ScheduledTask -TaskName "Melli Nachtarbeit (WSL)" -ErrorAction SilentlyContinue
wsl.exe --shutdown
Start-Sleep -Seconds 3
Start-ScheduledTask -TaskName "Melli Nachtarbeit (WSL)"
Start-Sleep -Seconds 10
$listen = wsl.exe -d $Distro -u root -- sh -c "systemctl is-active ssh; ss -ltn | grep -c ':2222 '" 2>&1
$listen | Out-Host
$net = (wsl.exe -d $Distro -u root -- sh -c "ip -4 -o addr show scope global | head -3") 2>&1
$net | Out-Host

Write-Host ""
if (($listen -join " ") -match 'active' -and ($listen -join " ") -match '\b[1-9]\b') {
  Write-Host "FERTIG. SSH fuer Hermes laeuft auf Port 2222. Sag Claude Bescheid, dann wird der Rest von HOAS aus erledigt." -ForegroundColor Green
} else {
  Write-Host "Fast fertig, aber SSH auf Port 2222 laeuft noch nicht. Bitte Windows neu starten und das Skript noch einmal ausfuehren." -ForegroundColor Yellow
}
