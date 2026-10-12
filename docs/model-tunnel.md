# Starting the model

Both runtime roles (Evidence Researcher, Alternative Finder) share one
`Qwen/Qwen3-8B-AWQ` server on vLLM in the Lightning Studio (T4 GPU). Python
only talks to `VLLM_BASE_URL` (default `http://127.0.0.1:8000/v1`) and never
starts SSH; the forward is opened by hand. The Studio is billed by the hour, and
without it the pipeline still runs and reports `partial` with an operational issue.

1. **Start the Studio** in Lightning and open its terminal.
2. **Start vLLM** there, bound to loopback only:

   ```bash
   vllm serve Qwen/Qwen3-8B-AWQ --host 127.0.0.1 --port 8000 \
     --max-model-len 8192 --max-num-seqs 1 --dtype half \
     --enable-auto-tool-choice --tool-call-parser hermes
   ```

   8,192 tokens of context and one request at a time are what the prompts are
   sized for (`--dtype half` because the T4 has no bfloat16). Thinking is
   turned off per request by the client, not on the server. Wait for
   `Application startup complete`.

   The two tool flags are needed by the Evidence Researcher's tool request. On
   2026-10-12 a server started without them answered that request with HTTP 400
   ("tool_choice=function ... requires --tool-call-parser to be set") and every
   part's research failed with `evidence_researcher_transport_failed`. The
   command without the flags worked in September; whether the vLLM version in
   the Studio changed since then was not checked.
3. **Open the forward** on your own machine, in a separate terminal that stays open:

   ```powershell
   .\scripts\model_tunnel.ps1 -Target s_xxxxxxxx@ssh.lightning.ai
   ```

   The target is the Studio's SSH login from Lightning's "Connect → SSH"
   panel (or set `LIGHTNING_SSH_TARGET` once). Your key must already be added
   to Lightning.
4. **Check** from your machine: `curl http://127.0.0.1:8000/v1/models` lists
   the model. Then run the pipeline as usual.

Stop the Studio when you are done; closing the tunnel alone keeps the GPU billing.

All other settings live in `~/.bom-obsolescence.env` (copy
[`.bom-obsolescence.env.example`](../.bom-obsolescence.env.example)); real
environment variables still win over the file.
