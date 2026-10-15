#!/usr/bin/env bash
# Start Nimble (Ollama) and Qwen (vLLM) on the Lightning L4 Studio, the way
# docs/model-tunnel.md describes, and wait until both answer.
#
# scripts/start_bom_ops.ps1 pipes this file over SSH; it can also be run in a
# Studio terminal: bash start_models.sh. Running it again is safe: a model that
# already answers with the right settings is left alone.
#
# The Studio's own on_start.sh may launch vLLM without the L4 memory share and
# the tool-call flags, which leaves no room for Nimble. That vLLM is stopped and
# started again with the right command.
set -u

OLLAMA_VERSION=0.40.3
OLLAMA_DIR="$HOME/ollama-$OLLAMA_VERSION"
OLLAMA_BIN="$OLLAMA_DIR/bin/ollama"
VLLM_ENV="$HOME/vllm-env"
VLLM_FLAG="--gpu-memory-utilization 0.45"
mkdir -p "$HOME/ollama-logs" "$HOME/vllm-logs"

fail() { echo "FAILED: $*"; exit 1; }
answers() { curl -sf -m 5 "$1" 2>/dev/null; }

# ---------- Nimble on Ollama ----------
if [ ! -x "$OLLAMA_BIN" ]; then
  # Only the home folder survives a Studio restart, so the pinned build lives there.
  echo "Installing Ollama $OLLAMA_VERSION in $OLLAMA_DIR"
  mkdir -p "$OLLAMA_DIR" && cd "$OLLAMA_DIR" || fail "cannot create $OLLAMA_DIR"
  curl -fsSL -o pkg.tar.zst \
    "https://github.com/ollama/ollama/releases/download/v$OLLAMA_VERSION/ollama-linux-amd64.tar.zst" \
    || fail "could not download Ollama $OLLAMA_VERSION"
  command -v unzstd >/dev/null || sudo apt-get install -y -qq zstd >/dev/null || fail "zstd is missing"
  tar --use-compress-program=unzstd -xf pkg.tar.zst && rm pkg.tar.zst || fail "could not unpack Ollama"
  cd "$HOME" || true
fi
ls "$HOME"/.ollama/models/manifests/*/*/nimble >/dev/null 2>&1 \
  || fail "the Nimble weights are not in ~/.ollama/models"

if answers http://127.0.0.1:11434/api/tags >/dev/null; then
  echo "Nimble: Ollama already running"
else
  echo "Nimble: starting Ollama"
  OLLAMA_HOST=127.0.0.1:11434 OLLAMA_MODELS="$HOME/.ollama/models" \
    nohup "$OLLAMA_BIN" serve > "$HOME/ollama-logs/serve.log" 2>&1 &
fi

# ---------- Qwen on vLLM ----------
if pgrep -f "vllm serve" >/dev/null && ! pgrep -af "vllm serve" | grep -q -- "$VLLM_FLAG"; then
  echo "Qwen: stopping the vLLM that on_start.sh launched without the L4 settings"
  pkill -f "vllm serve"
  for _ in $(seq 1 30); do pgrep -f "vllm serve" >/dev/null || break; sleep 2; done
  pkill -9 -f "vllm serve" 2>/dev/null
  pkill -9 -f "VLLM::EngineCore" 2>/dev/null
  sleep 5  # let the GPU memory go
fi
if pgrep -f "vllm serve" >/dev/null; then
  echo "Qwen: vLLM already running with the L4 settings"
else
  echo "Qwen: starting vLLM"
  [ -x "$VLLM_ENV/bin/vllm" ] || fail "vLLM is not installed in $VLLM_ENV"
  # Activated, not just called: vLLM compiles kernels with the ninja in this
  # environment, and fails with "No such file or directory: 'ninja'" without it.
  # shellcheck disable=SC1091
  source "$VLLM_ENV/bin/activate"
  nohup vllm serve Qwen/Qwen3-8B-AWQ --host 127.0.0.1 --port 8000 \
    --max-model-len 8192 --max-num-seqs 1 --dtype half \
    $VLLM_FLAG --enable-auto-tool-choice --tool-call-parser hermes \
    > "$HOME/vllm-logs/serve.log" 2>&1 &
fi

# ---------- wait for both ----------
echo "Waiting for both models (a cold vLLM start takes a few minutes)"
for i in $(seq 1 120); do
  nimble=$(answers http://127.0.0.1:11434/api/tags | grep -c nimble)
  qwen=$(answers http://127.0.0.1:8000/v1/models | grep -c Qwen3-8B-AWQ)
  [ "$nimble" -gt 0 ] && [ "$qwen" -gt 0 ] && break
  if ! pgrep -f "vllm serve" >/dev/null; then
    tail -20 "$HOME/vllm-logs/serve.log"; fail "vLLM stopped while starting (log above)"
  fi
  [ $((i % 6)) -eq 0 ] && echo "  still waiting ($((i * 5)) s)"
  sleep 5
done
[ "$nimble" -gt 0 ] || { tail -20 "$HOME/ollama-logs/serve.log"; fail "Ollama does not list Nimble"; }
[ "$qwen" -gt 0 ] || { tail -20 "$HOME/vllm-logs/serve.log"; fail "vLLM did not answer within 10 minutes"; }
nvidia-smi --query-gpu=name,memory.used,memory.total --format=csv,noheader | sed 's/^/GPU: /'
echo "MODELS READY"
exit 0
