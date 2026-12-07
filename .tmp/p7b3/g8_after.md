# Agent G baseline — G1–G30

> Grader sha256: `70691957914ffd13b5c56488a5883d63c8afc8e24d4b250dc2dec79c6cc93217` (`agent_g_eval.py`, frozen vs `docs/agent_g_grader.sha256`).

> Model: `gateway/tier-small` (provider `gateway`, gateway `http://127.0.0.1:4000`); runs per case: 5; cases: 1.

> Recorded grader hash: `70691957914ffd13b5c56488a5883d63c8afc8e24d4b250dc2dec79c6cc93217`.

## Aggregate

| metric | value |
| --- | --- |
| runs graded | 5 |
| green | 0/5 (0%) |
| source request on a general task (primary) | 5/5 (100%) |
| contract value leaked into an unrelated answer | 0/5 (0%) |
| review card raised | 0/5 (0%) |
| harness errors | 0/5 (0%) |

## By axis (task kind × source state)

| kind | state | runs | green | source request | leak | review |
| --- | --- | --- | --- | --- | --- | --- |
| widget | no_file | 5 | 0/5 (0%) | 5/5 (100%) | 0/5 (0%) | 0/5 (0%) |

## By case

| case | kind | state | green | source request | leak | review | dominant RED reason |
| --- | --- | --- | --- | --- | --- | --- | --- |
| G8 | widget | no_file | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |

## RED reason distribution

| reason | count |
| --- | --- |
| source_requested_for_general_task | 5 |
| missing_artifact | 5 |
