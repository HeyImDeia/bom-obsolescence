"""Qwen3-8B-AWQ behind vLLM's OpenAI-compatible server on Modal, for recording the finder.

The same model and serve flags as the Lightning Studio (docs/model-tunnel.md), on the
same GPU type (L4), so the recorded answers match what the Studio would give. Only the
throughput settings differ (--max-num-seqs, --gpu-memory-utilization): the GPU is not
shared here.

Once, create the API key the server checks (any long random string):
    uvx modal secret create bom-qwen-key VLLM_API_KEY=<key>

Then deploy, record with the endpoint, and stop it so it costs nothing while idle:
    uvx modal deploy scripts/alternatives/modal_qwen.py
    VLLM_BASE_URL=https://<workspace>--bom-qwen-serve.<region>.modal.run/v1 VLLM_API_KEY=<key> \\
        uv run python -m scripts.alternatives.record
    uvx modal app stop bom-qwen --yes

The deploy prints the URL. The first request after a cold start waits for the weights
(cached in a Modal volume after the first run) and for vLLM to load, a few minutes;
poll `<url>/v1/models` with the key until it answers 200 before recording.
"""
import subprocess

import modal

MODEL = "Qwen/Qwen3-8B-AWQ"
PORT = 8000

image = (
    modal.Image.debian_slim(python_version="3.12")
    .uv_pip_install("vllm==0.11.0", "huggingface_hub[hf_transfer]==0.35.3")
    .env({"HF_HUB_ENABLE_HF_TRANSFER": "1"})
)
hf_cache = modal.Volume.from_name("bom-qwen-hf-cache", create_if_missing=True)
vllm_cache = modal.Volume.from_name("bom-qwen-vllm-cache", create_if_missing=True)

app = modal.App("bom-qwen")


@app.function(
    image=image,
    gpu="L4",
    secrets=[modal.Secret.from_name("bom-qwen-key")],
    volumes={"/root/.cache/huggingface": hf_cache, "/root/.cache/vllm": vllm_cache},
    scaledown_window=10 * 60,
    timeout=60 * 60,
)
@modal.concurrent(max_inputs=4)
@modal.web_server(port=PORT, startup_timeout=15 * 60)
def serve() -> None:
    subprocess.Popen(
        f"vllm serve {MODEL} --host 0.0.0.0 --port {PORT} "
        "--max-model-len 8192 --max-num-seqs 4 --dtype half "
        "--gpu-memory-utilization 0.90 "
        "--enable-auto-tool-choice --tool-call-parser hermes "
        '--api-key "$VLLM_API_KEY"',
        shell=True,
    )
