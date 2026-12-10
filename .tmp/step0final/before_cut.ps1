$ErrorActionPreference = 'Continue'
$env:PYTHONIOENCODING = 'utf-8'
Set-Location 'D:\project\palatium-ai'
$log = '.tmp\step0final\before_cut.log'
$target = 'src\palatium_ai\application\agents\formatter\prompts.py'
"=== swap to pre-cut prompt ===" | Add-Content $log
Copy-Item '.tmp\prompt_cut\prompts_head.py' $target -Force
uv run python -c "from palatium_ai.application.agents.formatter.prompts import FORMATTER_SCHEMA_PROMPT as P; from palatium_ai.core.context.tokens import count_tokens; print('pre-cut tokens', count_tokens(P))" *>> $log
"=== G dev (pre-cut) ===" | Add-Content $log
uv run python scripts/run_agent_g_live.py --mode live --runs 5 --suite dev --write docs/AGENT_G_BEFORE_CUT_DEV.md *>> $log
"=== G test (pre-cut) ===" | Add-Content $log
uv run python scripts/run_agent_g_live.py --mode live --runs 5 --suite test --write docs/AGENT_G_BEFORE_CUT_TEST.md *>> $log
"=== N live (pre-cut) ===" | Add-Content $log
uv run python scripts/run_agent_n_live.py --mode live --runs 5 --write docs/AGENT_N_BEFORE_CUT.md *>> $log
"=== restore post-cut prompt ===" | Add-Content $log
Copy-Item '.tmp\prompts_measured.py' $target -Force
uv run python -c "from palatium_ai.application.agents.evals.prompt_revisions import file_sha256; print('restored', file_sha256('application/agents/formatter/prompts.py'))" *>> $log
"=== DONE ===" | Add-Content $log
