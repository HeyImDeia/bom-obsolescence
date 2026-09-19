# Open the SSH port forward to the Qwen/vLLM server on the Lightning Studio.
#
# Python only ever talks to http://127.0.0.1:8000/v1 (VLLM_BASE_URL) and never
# starts SSH itself; run this in its own terminal and leave it open while the
# pipeline runs. Ctrl+C closes the forward. See docs/model-tunnel.md.
#
#   .\scripts\model_tunnel.ps1 -Target s_xxxxxxxx@ssh.lightning.ai
#
# The target can also come from LIGHTNING_SSH_TARGET (the Studio's SSH login
# as shown under "Connect -> SSH" in Lightning).
param(
    [string]$Target = $env:LIGHTNING_SSH_TARGET
)

if (-not $Target) {
    Write-Error "Give the Studio's SSH login: -Target s_xxxxxxxx@ssh.lightning.ai (or set LIGHTNING_SSH_TARGET)."
    exit 2
}

# -N: forward only, no remote shell. Both ends bind to loopback, so the model
# server is never exposed beyond this machine or the Studio.
# ExitOnForwardFailure: fail loudly if port 8000 is already taken locally.
Write-Host "Forwarding 127.0.0.1:8000 -> $Target 127.0.0.1:8000 (Ctrl+C to stop)"
ssh -N `
    -o ExitOnForwardFailure=yes `
    -o ServerAliveInterval=30 `
    -L 127.0.0.1:8000:127.0.0.1:8000 `
    $Target
exit $LASTEXITCODE
