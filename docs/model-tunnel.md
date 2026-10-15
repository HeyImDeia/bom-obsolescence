# Starting the models

The Evidence Researcher uses Nimble on Ollama. The Alternative Finder continues
to use `Qwen/Qwen3-8B-AWQ` on vLLM, with its existing prompts and settings.
Python connects through loopback SSH forwards and never starts SSH itself.
Model or source failures appear as operational issues in the result.

The 2026-10-12 benchmark ran both models on one Lightning L4 with Ollama 0.40.3
and vLLM 0.31.0. Both loaded models used 18,974 MiB of its 23,034 MiB GPU memory.
The old T4 instructions covered Qwen alone; that measurement does not establish
that both models fit on a T4. Use the existing benchmark Studio configuration.

## Start Nimble in the Studio

Use the pinned Ollama 0.40.3 executable from the benchmark installation, with
the Studio user's existing model directory. Bind it to loopback:

```bash
OLLAMA_HOST=127.0.0.1:11434 OLLAMA_MODELS=$HOME/.ollama/models ollama serve
```

Keep this process running. In another Studio terminal, `ollama list` should show
`nimble:latest`. The benchmark's model digest is
`9b953de7a5336756ece1cb1e8632e374b3dbdabe3d02d405cf8291da2d43a131`.
Reuse those weights rather than updating the model while testing improvements.
The client uses `/v1/systemone`, which requires Ollama's decision-model support.

## Keep Qwen for the Alternative Finder

Activate the Studio's existing vLLM environment before starting the server.
The benchmark used this command on the L4 so both models had room:

```bash
source "$HOME/vllm-env/bin/activate"
vllm serve Qwen/Qwen3-8B-AWQ --host 127.0.0.1 --port 8000 \
  --max-model-len 8192 --max-num-seqs 1 --dtype half \
  --gpu-memory-utilization 0.45 \
  --enable-auto-tool-choice --tool-call-parser hermes
```

Wait for `Application startup complete`. The Alternative Finder retains its
`VLLM_*` settings, structured generation and validation. The researcher no longer
uses this endpoint. The historical Qwen benchmark runner still needs the tool
flags shown above.

`--enable-auto-tool-choice --tool-call-parser hermes` are required, not
tuning. The Qwen researcher used by the benchmark sends `tools` with
`tool_choice` pinned to one named function and reads the answer back as
`message.tool_calls`. vLLM only builds that structure when a tool parser is
attached to the model, so without these two flags the model's call arrives as
ordinary text, `tool_calls` is null, and every line it researches fails with
`evidence_researcher_tool_call_invalid`. `hermes` is the parser for Qwen3's
chat template.

## Forward both ports from Windows

In a separate terminal that stays open:

```powershell
.\scripts\model_tunnel.ps1 -Target s_xxxxxxxx@ssh.lightning.ai
```

Use the Studio's SSH login from its Connect panel, or set `LIGHTNING_SSH_TARGET`.
The script forwards ports 11434 and 8000 and fails if either local port is occupied.
Your SSH key must already be configured in Lightning.

Check both endpoints from your computer:

```powershell
Invoke-RestMethod http://127.0.0.1:11434/api/tags
Invoke-RestMethod http://127.0.0.1:8000/v1/models
```

The first should list Nimble; the second should list Qwen. The setup helper checks
these lists separately. Listing the model does not load its weights or prove that
classification works. Nor does it prove that vLLM was started with the tool
flags above: a Qwen server that answers but fails every researched line with
`evidence_researcher_tool_call_invalid` is missing the parser. Warm Nimble once before processing notices:

```powershell
python -c 'from bom_scaffold.clients.model_client import DecisionModelClient; model = DecisionModelClient.from_environment(); model.timeout_seconds = 600; print(model({"note": "This is a warm-up request."}, {"ready": {"type": "choice", "instructions": "Is this a warm-up request?", "criteria": {"yes": "it is", "no": "it is not"}}}))'
```

Then run `python -m scripts.start_app`. The researcher keeps Nimble loaded for
30 minutes between requests. Its default per-request timeout is 60 seconds; a cold
load can take longer, which is why the warm-up uses 600 seconds.

## Settings

Copy [the example](../.bom-obsolescence.env.example) to `~/.bom-obsolescence.env`.
Real environment variables take precedence. Existing settings files need no rewrite
to enable the researcher because its defaults are:

```dotenv
NIMBLE_BASE_URL=http://127.0.0.1:11434
NIMBLE_MODEL=nimble
NIMBLE_TIMEOUT_SECONDS=60
```

Leave the Alternative Finder's `VLLM_*` values as configured. There is no fallback
from Nimble to Qwen when research fails.

Stop the Studio when done. Closing the tunnel alone leaves GPU billing running.
