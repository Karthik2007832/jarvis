param(
    [switch]$Pair
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$EnvFile = Join-Path $ProjectRoot ".env"
$RelayDir = "e:\backup\Desktop\agentring\relay"
$AgentRingConfig = Join-Path $env:USERPROFILE ".agentring\config.yaml"
$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$AgentRingExe = Join-Path $ProjectRoot ".venv\Scripts\agentring.exe"

# 1. Detect current Wi-Fi IPv4 address (fallback to any non-loopback IPv4)
function Get-LocalWiFiIP {
    try {
        $ip = (Get-NetIPAddress -AddressFamily IPv4 -InterfaceAlias "*Wi-Fi*" -ErrorAction SilentlyContinue |
               Where-Object { $_.IPAddress -notlike "169.254.*" } |
               Select-Object -First 1 -ExpandProperty IPAddress)
        if ($ip) { return $ip }
    } catch {}

    $ipconfigLines = ipconfig
    $inWifi = $false
    foreach ($line in $ipconfigLines) {
        if ($line -match "Wi-Fi") { $inWifi = $true; continue }
        if ($inWifi -and $line -match "^\S") { $inWifi = $false }
        if ($inWifi -and $line -match "IPv4 Address[.\s]*:\s*([0-9]+\.[0-9]+\.[0-9]+\.[0-9]+)") {
            return $Matches[1]
        }
    }
    return "127.0.0.1"
}

$CurrentIP = Get-LocalWiFiIP
$RelayUrl = "http://$CurrentIP`:8080"
Write-Host "Detected local IP: $CurrentIP -> Relay URL: $RelayUrl" -ForegroundColor Cyan

# 2. Update AGENTRING_RELAY_URL in .env and load variables
$EnvMap = @{}
if (Test-Path $EnvFile) {
    $lines = Get-Content $EnvFile
    $updatedLines = @()
    $foundRelayUrl = $false
    foreach ($line in $lines) {
        if ($line -match "^AGENTRING_RELAY_URL=") {
            $updatedLines += "AGENTRING_RELAY_URL=$RelayUrl"
            $foundRelayUrl = $true
        } else {
            $updatedLines += $line
        }
        if ($line -match "^\s*([A-Za-z_][A-Za-z0-9_]*)=(.*)$") {
            $EnvMap[$Matches[1]] = $Matches[2].Trim()
        }
    }
    if (-not $foundRelayUrl) {
        $updatedLines += "AGENTRING_RELAY_URL=$RelayUrl"
    }
    $updatedLines | Set-Content $EnvFile -Encoding UTF8
    $EnvMap["AGENTRING_RELAY_URL"] = $RelayUrl
}

# 3. Update ~/.agentring/config.yaml if present
if (Test-Path $AgentRingConfig) {
    $cfg = Get-Content $AgentRingConfig
    $cfg = $cfg | ForEach-Object {
        if ($_ -match "^relay_url:") { "relay_url: $RelayUrl" } else { $_ }
    }
    $cfg | Set-Content $AgentRingConfig -Encoding UTF8
}

# 4. Start AgentRing Relay (with LiveKit keys from .env if configured)
$relayEnvCmd = @(
    "`$env:AGENTRING_INSECURE_DEV='1'",
    "`$env:AGENTRING_PUBLIC_URL='$RelayUrl'"
)
foreach ($key in @("AGENTRING_API_KEY", "LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET")) {
    if ($EnvMap.ContainsKey($key) -and $EnvMap[$key]) {
        $val = $EnvMap[$key].Replace("'", "''")
        $relayEnvCmd += "`$env:$key='$val'"
    }
}
$relayCmd = ($relayEnvCmd -join "; ") + "; Set-Location '$RelayDir'; node --disable-warning=ExperimentalWarning dist/main.js"
Start-Process powershell -ArgumentList "-NoExit", "-Command", $relayCmd
Write-Host "Started AgentRing Relay window on $RelayUrl" -ForegroundColor Green

Start-Sleep -Seconds 2

# 5. Start AgentRing Daemon (agentring serve --ai with Aoede female voice & MCP tools)
$daemonCmd = "Set-Location '$ProjectRoot'; & '$PythonExe' -c `"import subprocess; from integrations.agentring import _build_subprocess_env, _resolve_agentring_cli; subprocess.run([_resolve_agentring_cli('agentring'), 'serve', '--ai', '--voice', 'Aoede', '--mcp', 'http://127.0.0.1:8000/mcp', '--tools', 'create_task,get_tasks,reschedule_task,complete_task,delete_task,cancel_task', '--instructions', '@deploy/jarvis_persona.txt'], env=_build_subprocess_env())`""
Start-Process powershell -ArgumentList "-NoExit", "-Command", $daemonCmd
Write-Host "Started AgentRing Daemon (serve --ai) window" -ForegroundColor Green

# 6. Start JARVIS FastAPI Dashboard
$apiCmd = "Set-Location '$ProjectRoot'; & '$PythonExe' -m uvicorn backend.app:app --host 127.0.0.1 --port 8000"
Start-Process powershell -ArgumentList "-NoExit", "-Command", $apiCmd
Write-Host "Started JARVIS Dashboard on http://localhost:8000" -ForegroundColor Green

if ($Pair) {
    Start-Sleep -Seconds 2
    & $AgentRingExe pair
} else {
    Write-Host "`nAll services started! Open http://localhost:8000 in your browser." -ForegroundColor Yellow
    Write-Host "If your IP changed and your phone is disconnected, run: .\.venv\Scripts\agentring.exe pair" -ForegroundColor Yellow
}
