# Start everything for BOM Ops from this PC: the models on the Lightning L4
# Studio, the SSH tunnel to them, and the web app.
#
#   Double-click start-bom-ops.cmd in the repository folder, or:
#   powershell -ExecutionPolicy Bypass -File scripts\start_bom_ops.ps1 [-Target s_xxx@ssh.lightning.ai] [-Light]
#
# It asks for the Studio's SSH command; paste either "ssh s_xxx@ssh.lightning.ai"
# from the Studio's Connect panel, or Lightning's whole Windows setup command
# (iwr "https://lightning.ai/setup/ssh-windows?..." -useb | iex), which also
# installs the SSH key on a new computer. Start the Studio on lightning.ai first.
#
# -Light skips reading change notices for every BOM line (faster, fewer DigiKey calls).
# Ctrl+C stops the app and closes the tunnel. The Studio keeps running (and
# billing) until you stop it on lightning.ai.
param(
    [string]$Target = $env:LIGHTNING_SSH_TARGET,
    [switch]$Light
)

$ErrorActionPreference = 'Stop'
$Repo = Split-Path -Parent $PSScriptRoot
Set-Location $Repo
$SshOptions = @('-o', 'BatchMode=yes', '-o', 'ConnectTimeout=30', '-o', 'LogLevel=ERROR',
                '-o', 'ServerAliveInterval=30')

function Step($message) { Write-Host "`n== $message" -ForegroundColor Cyan }
function Stop-WithError($message) {
    Write-Host "`n$message" -ForegroundColor Red
    exit 1
}

# ---------- 1. Which Studio ----------
if (-not $Target) {
    Write-Host "Paste the Studio's SSH command (ssh s_...@ssh.lightning.ai from its Connect panel),"
    Write-Host "or Lightning's Windows setup command (iwr ""https://lightning.ai/setup/ssh-windows?..."" -useb | iex):"
    $Target = Read-Host ">"
}
$text = $Target.Trim()
if ($text -match 'https://lightning\.ai/setup/ssh-windows[^"''\s]*') {
    $setupUrl = $Matches[0]
    Step "Installing Lightning's SSH key on this computer"
    $setup = (Invoke-WebRequest $setupUrl -UseBasicParsing).Content
    Invoke-Expression $setup | Out-Host
    if ($setupUrl -notmatch '[?&]s=([A-Za-z0-9]+)') { Stop-WithError "The setup command does not name a Studio (no s=...)." }
    $Target = "s_$($Matches[1])@ssh.lightning.ai"
} elseif ($text -match 's_[A-Za-z0-9]+@ssh\.lightning\.ai') {
    $Target = $Matches[0]
} else {
    Stop-WithError "That is not a Lightning SSH command. It looks like: ssh s_xxxxxxxx@ssh.lightning.ai"
}
if (-not (Test-Path "$HOME\.ssh\lightning_rsa")) {
    Stop-WithError ("This computer has no Lightning SSH key yet. Run this again and paste Lightning's " +
                    "Windows setup command (Studio > Connect > SSH > Windows) instead of the ssh line.")
}
Write-Host "Studio: $Target"

# ---------- 2. Models on the Studio ----------
Step "Starting Nimble and Qwen on the Studio (first start can take a few minutes)"
# Sent as base64 on the command line: Windows PowerShell's pipe to ssh adds a
# byte-order mark and a CRLF, which bash would try to run.
$remote = ((Get-Content "$Repo\scripts\lightning\start_models.sh" -Raw) -replace "`r", "").TrimStart([char]0xFEFF)
$encoded = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($remote))
& ssh @SshOptions $Target "echo $encoded | base64 -d | bash" | Out-Host
if ($LASTEXITCODE -ne 0) {
    Stop-WithError ("The Studio did not get both models running (see above). If SSH could not connect, " +
                    "check that the Studio is started on lightning.ai.")
}

# ---------- 3. Tunnel ----------
Step "Opening the tunnel (ports 11434 and 8000)"
foreach ($port in 11434, 8000) {
    $listener = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $listener) { continue }
    $owner = Get-Process -Id $listener.OwningProcess -ErrorAction SilentlyContinue
    if ($owner -and $owner.ProcessName -match '^(ssh|ollama|ollama app)$') {
        # an old tunnel, or the desktop Ollama, which would answer instead of Nimble
        Write-Host "Port $port is held by $($owner.ProcessName); stopping it."
        Stop-Process -Id $owner.Id -Force
        Get-Process -Name 'ollama app' -ErrorAction SilentlyContinue | Stop-Process -Force
        Start-Sleep -Seconds 2
    } else {
        Stop-WithError "Port $port is in use by $($owner.ProcessName) (pid $($listener.OwningProcess)). Close it and run this again."
    }
}
$tunnel = Start-Process ssh -PassThru -WindowStyle Hidden -ArgumentList (
    $SshOptions + @('-N', '-o', 'ExitOnForwardFailure=yes',
                    '-L', '127.0.0.1:8000:127.0.0.1:8000', '-L', '127.0.0.1:11434:127.0.0.1:11434', $Target))

try {
    $ready = $false
    for ($i = 0; $i -lt 30 -and -not $ready; $i++) {
        Start-Sleep -Seconds 2
        if ($tunnel.HasExited) { Stop-WithError "The tunnel closed straight away. Check the Studio is running." }
        try {
            $null = Invoke-RestMethod http://127.0.0.1:11434/api/tags -TimeoutSec 5
            $null = Invoke-RestMethod http://127.0.0.1:8000/v1/models -TimeoutSec 5
            $ready = $true
        } catch { }
    }
    if (-not $ready) { Stop-WithError "The models do not answer through the tunnel." }
    Write-Host "Both models answer on this computer."

    # ---------- 4. Warm up Nimble ----------
    Step "Loading Nimble into GPU memory (up to a minute the first time)"
    @'
from bom_scaffold.clients.model_client import DecisionModelClient
model = DecisionModelClient.from_environment()
model.timeout_seconds = 600
answer = model({"note": "This is a warm-up request."}, {"ready": {"type": "choice", "instructions": "Is this a warm-up request?", "criteria": {"yes": "it is", "no": "it is not"}}})
print("Nimble answered:", answer["ready"]["choice"])
'@ | python -
    if ($LASTEXITCODE -ne 0) { Write-Host "Nimble did not answer the warm-up; the first upload will be slower." -ForegroundColor Yellow }

    # ---------- 5. Check the setup and start the app ----------
    Step "Checking the setup and starting the app"
    $appArgs = @('-m', 'scripts.start_app')
    if (-not $Light) { $appArgs += '--full-checks' }
    & python @appArgs
} finally {
    if ($tunnel -and -not $tunnel.HasExited) { Stop-Process -Id $tunnel.Id -Force -ErrorAction SilentlyContinue }
    Write-Host "`nTunnel closed. Remember to stop the Studio on lightning.ai; it bills until you do." -ForegroundColor Yellow
}
