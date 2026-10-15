# Open SSH forwards to Nimble/Ollama and Qwen/vLLM on the Lightning Studio.
#
# Python talks to ports 11434 (NIMBLE_BASE_URL) and 8000 (VLLM_BASE_URL) and never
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
# ExitOnForwardFailure: fail loudly if either local port is already taken.
Write-Host "Forwarding Nimble on 11434 and Qwen on 8000 -> $Target (Ctrl+C to stop)"
ssh -N `
    -o ExitOnForwardFailure=yes `
    -o ServerAliveInterval=30 `
    -L 127.0.0.1:8000:127.0.0.1:8000 `
    -L 127.0.0.1:11434:127.0.0.1:11434 `
    $Target
exit $LASTEXITCODE
