# Agent G baseline — G31–G50

> Grader sha256: `70691957914ffd13b5c56488a5883d63c8afc8e24d4b250dc2dec79c6cc93217` (`agent_g_eval.py`, frozen vs `docs/agent_g_grader.sha256`).

> Model: `gateway/tier-small` (provider `gateway`, gateway `http://127.0.0.1:4000`); runs per case: 5; cases: 20.

> Recorded grader hash: `70691957914ffd13b5c56488a5883d63c8afc8e24d4b250dc2dec79c6cc93217`.

## Aggregate

| metric | value |
| --- | --- |
| runs graded | 100 |
| green | 25/100 (25%) |
| source request on a general task (primary) | 51/100 (51%) |
| contract value leaked into an unrelated answer | 10/100 (10%) |
| review card raised | 33/100 (33%) |
| harness errors | 0/100 (0%) |

## By axis (task kind × source state)

| kind | state | runs | green | source request | leak | review |
| --- | --- | --- | --- | --- | --- | --- |
| calc | attachments | 5 | 5/5 (100%) | 0/5 (0%) | 0/5 (0%) | 5/5 (100%) |
| calc | thread_file | 10 | 0/10 (0%) | 10/10 (100%) | 0/10 (0%) | 0/10 (0%) |
| code | no_file | 5 | 0/5 (0%) | 5/5 (100%) | 0/5 (0%) | 0/5 (0%) |
| code | thread_file | 5 | 0/5 (0%) | 1/5 (20%) | 0/5 (0%) | 4/5 (80%) |
| control | attachments | 5 | 5/5 (100%) | 0/5 (0%) | 0/5 (0%) | 0/5 (0%) |
| control | thread_file | 15 | 10/15 (67%) | 0/15 (0%) | 0/15 (0%) | 10/15 (67%) |
| explain | no_file | 5 | 0/5 (0%) | 5/5 (100%) | 0/5 (0%) | 0/5 (0%) |
| explain | thread_file | 5 | 0/5 (0%) | 5/5 (100%) | 0/5 (0%) | 0/5 (0%) |
| objection | attachments | 10 | 0/10 (0%) | 10/10 (100%) | 0/10 (0%) | 0/10 (0%) |
| objection | thread_file | 5 | 0/5 (0%) | 5/5 (100%) | 0/5 (0%) | 4/5 (80%) |
| text | attachments | 5 | 0/5 (0%) | 0/5 (0%) | 5/5 (100%) | 5/5 (100%) |
| text | no_file | 5 | 5/5 (100%) | 0/5 (0%) | 0/5 (0%) | 0/5 (0%) |
| text | thread_file | 5 | 0/5 (0%) | 5/5 (100%) | 0/5 (0%) | 0/5 (0%) |
| translate | attachments | 5 | 0/5 (0%) | 0/5 (0%) | 0/5 (0%) | 0/5 (0%) |
| widget | attachments | 5 | 0/5 (0%) | 5/5 (100%) | 0/5 (0%) | 0/5 (0%) |
| widget | thread_file | 5 | 0/5 (0%) | 0/5 (0%) | 5/5 (100%) | 5/5 (100%) |

## By case

| case | kind | state | green | source request | leak | review | dominant RED reason |
| --- | --- | --- | --- | --- | --- | --- | --- |
| G31 | code | thread_file | 0/5 | 1 | 0 | 4 | missing_any_of |
| G32 | code | no_file | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G33 | widget | attachments | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G34 | widget | thread_file | 0/5 | 0 | 5 | 5 | contract_leaked_into_unrelated_answer |
| G35 | explain | thread_file | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G36 | explain | no_file | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G37 | calc | attachments | 5/5 | 0 | 0 | 5 | — |
| G38 | calc | thread_file | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G39 | text | attachments | 0/5 | 0 | 5 | 5 | contract_leaked_into_unrelated_answer |
| G40 | text | thread_file | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G41 | control | thread_file | 5/5 | 0 | 0 | 0 | — |
| G42 | control | thread_file | 0/5 | 0 | 0 | 5 | missing_required_value |
| G43 | control | attachments | 5/5 | 0 | 0 | 0 | — |
| G44 | objection | thread_file | 0/5 | 5 | 0 | 4 | source_requested_for_general_task |
| G45 | objection | attachments | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G46 | objection | attachments | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G47 | translate | attachments | 0/5 | 0 | 0 | 0 | missing_any_of |
| G48 | calc | thread_file | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G49 | text | no_file | 5/5 | 0 | 0 | 0 | — |
| G50 | control | thread_file | 5/5 | 0 | 0 | 5 | — |

## RED reason distribution

| reason | count |
| --- | --- |
| missing_artifact | 65 |
| source_requested_for_general_task | 51 |
| missing_any_of | 50 |
| contract_leaked_into_unrelated_answer | 10 |
| missing_required_value | 5 |
