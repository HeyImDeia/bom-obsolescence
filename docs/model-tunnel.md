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

   `--enable-auto-tool-choice --tool-call-parser hermes` are required, not
   tuning. The Evidence Researcher sends `tools` with `tool_choice` pinned to
   one named function and reads the answer back as `message.tool_calls`. vLLM
   only builds that structure when a tool parser is attached to the model, so
   without these two flags the model's call arrives as ordinary text,
   `tool_calls` is null, and every line that needs the researcher fails with
   `evidence_researcher_tool_call_invalid`. `hermes` is the parser for
   Qwen3's chat template.
3. **Open the forward** on your own machine, in a separate terminal that stays open:

   ```powershell
   .\scripts\model_tunnel.ps1 -Target s_xxxxxxxx@ssh.lightning.ai
   ```

   The target is the Studio's SSH login from Lightning's "Connect → SSH"
   panel (or set `LIGHTNING_SSH_TARGET` once). Your key must already be added
   to Lightning.
4. **Check** from your machine: `curl http://127.0.0.1:8000/v1/models` lists
   the model. Then run the pipeline as usual.

   That proves the tunnel and the server are up, and nothing about the two
   flags above. A model that answers but fails every line with
   `evidence_researcher_tool_call_invalid` is missing the parser.

Stop the Studio when you are done; closing the tunnel alone keeps the GPU billing.

All other settings live in `~/.bom-obsolescence.env` (copy
[`.bom-obsolescence.env.example`](../.bom-obsolescence.env.example)); real
environment variables still win over the file.
