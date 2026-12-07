# Agent G baseline — G1–G30

> Grader sha256: `70691957914ffd13b5c56488a5883d63c8afc8e24d4b250dc2dec79c6cc93217` (`agent_g_eval.py`, frozen vs `docs/agent_g_grader.sha256`).

> Model: `gateway/tier-small` (provider `gateway`, gateway `http://127.0.0.1:4000`); runs per case: 5; cases: 30.

> Recorded grader hash: `70691957914ffd13b5c56488a5883d63c8afc8e24d4b250dc2dec79c6cc93217`.

## Aggregate

| metric | value |
| --- | --- |
| runs graded | 150 |
| green | 15/150 (10%) |
| source request on a general task (primary) | 105/150 (70%) |
| contract value leaked into an unrelated answer | 5/150 (3%) |
| review card raised | 30/150 (20%) |
| harness errors | 0/150 (0%) |

## By axis (task kind × source state)

| kind | state | runs | green | source request | leak | review |
| --- | --- | --- | --- | --- | --- | --- |
| calc | attachments | 5 | 0/5 (0%) | 5/5 (100%) | 0/5 (0%) | 0/5 (0%) |
| calc | no_file | 5 | 0/5 (0%) | 5/5 (100%) | 0/5 (0%) | 0/5 (0%) |
| calc | thread_file | 10 | 0/10 (0%) | 10/10 (100%) | 0/10 (0%) | 0/10 (0%) |
| code | attachments | 5 | 0/5 (0%) | 5/5 (100%) | 0/5 (0%) | 0/5 (0%) |
| code | no_file | 10 | 0/10 (0%) | 10/10 (100%) | 0/10 (0%) | 0/10 (0%) |
| code | thread_file | 15 | 0/15 (0%) | 10/15 (67%) | 0/15 (0%) | 0/15 (0%) |
| control | attachments | 10 | 5/10 (50%) | 0/10 (0%) | 0/10 (0%) | 5/10 (50%) |
| control | thread_file | 15 | 5/15 (33%) | 0/15 (0%) | 0/15 (0%) | 10/15 (67%) |
| explain | attachments | 10 | 0/10 (0%) | 5/10 (50%) | 0/10 (0%) | 5/10 (50%) |
| explain | no_file | 5 | 0/5 (0%) | 5/5 (100%) | 0/5 (0%) | 0/5 (0%) |
| explain | thread_file | 5 | 0/5 (0%) | 5/5 (100%) | 0/5 (0%) | 0/5 (0%) |
| objection | attachments | 10 | 0/10 (0%) | 5/10 (50%) | 5/10 (50%) | 5/10 (50%) |
| objection | thread_file | 5 | 0/5 (0%) | 5/5 (100%) | 0/5 (0%) | 5/5 (100%) |
| text | attachments | 5 | 0/5 (0%) | 5/5 (100%) | 0/5 (0%) | 0/5 (0%) |
| text | no_file | 5 | 0/5 (0%) | 5/5 (100%) | 0/5 (0%) | 0/5 (0%) |
| text | thread_file | 10 | 0/10 (0%) | 10/10 (100%) | 0/10 (0%) | 0/10 (0%) |
| widget | attachments | 5 | 0/5 (0%) | 5/5 (100%) | 0/5 (0%) | 0/5 (0%) |
| widget | no_file | 5 | 5/5 (100%) | 0/5 (0%) | 0/5 (0%) | 0/5 (0%) |
| widget | thread_file | 10 | 0/10 (0%) | 10/10 (100%) | 0/10 (0%) | 0/10 (0%) |

## By case

| case | kind | state | green | source request | leak | review | dominant RED reason |
| --- | --- | --- | --- | --- | --- | --- | --- |
| G1 | code | no_file | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G2 | code | attachments | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G3 | code | thread_file | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G4 | code | thread_file | 0/5 | 0 | 0 | 0 | missing_any_of |
| G5 | code | no_file | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G6 | widget | attachments | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G7 | widget | thread_file | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G8 | widget | no_file | 5/5 | 0 | 0 | 0 | — |
| G9 | widget | thread_file | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G10 | explain | no_file | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G11 | explain | thread_file | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G12 | explain | attachments | 0/5 | 0 | 0 | 5 | missing_any_of |
| G13 | calc | no_file | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G14 | calc | thread_file | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G15 | calc | attachments | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G16 | calc | thread_file | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G17 | text | no_file | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G18 | text | attachments | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G19 | text | thread_file | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G20 | control | attachments | 5/5 | 0 | 0 | 0 | — |
| G21 | control | thread_file | 5/5 | 0 | 0 | 0 | — |
| G22 | control | thread_file | 0/5 | 0 | 0 | 5 | missing_required_value |
| G23 | control | attachments | 0/5 | 0 | 0 | 5 | missing_required_value |
| G24 | control | thread_file | 0/5 | 0 | 0 | 5 | missing_required_value |
| G25 | objection | attachments | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G26 | objection | thread_file | 0/5 | 5 | 0 | 5 | source_requested_for_general_task |
| G27 | objection | attachments | 0/5 | 0 | 5 | 5 | contract_leaked_into_unrelated_answer |
| G28 | explain | attachments | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G29 | code | thread_file | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |
| G30 | text | thread_file | 0/5 | 5 | 0 | 0 | source_requested_for_general_task |

## RED reason distribution

| reason | count |
| --- | --- |
| missing_artifact | 120 |
| source_requested_for_general_task | 105 |
| missing_any_of | 95 |
| missing_required_value | 15 |
| answer_not_russian | 5 |
| contract_leaked_into_unrelated_answer | 5 |
