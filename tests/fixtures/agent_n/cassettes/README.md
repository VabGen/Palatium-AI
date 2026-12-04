# Agent-N LLM cassettes (P1b)

Per-case JSONL recordings for CI replay:

```
cassettes/N1/run_1.jsonl
…
cassettes/N7/run_5.jsonl
```

- Record manually (gateway up):  
  `uv run python scripts/run_agent_n_live.py --mode record --runs 5 --write-trajectories`
- CI uses `--mode replay` only (no secrets, no SED).
- Files store completion text + usage counts — never prompts, never API keys.
- `scrub_secrets` redacts `sk-…` / `Bearer …` if a model ever echoes them.
