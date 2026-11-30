# Live prompt baseline

- baseline commit: `e9846315b08a8b3e20828352d9cce6b1c6f31096` (e984631)
- prompt source: `ref`
- trials: 3
- generator: gateway/tier-small
- observed models (from provider responses): tier-small
- gateway: litellm 1.109.1 at http://127.0.0.1:4000 (version 1.103.0)
- judge: qwen/qwen-turbo
- ceiling: $2.0000
- spent: $0.0304
- complete: True
- working tree unchanged: True

## Baseline suites

| suite | pass mean | std | trials measured | calls | cost | blocked |
| --- | --- | --- | --- | --- | --- | --- |
| intent_classifier | 0.78 | 0.00 | 3/3 | 27 | $0.0250 | - |
| contextualizer | 1.00 | 0.00 | 3/3 | 12 | $0.0040 | - |
| memory_keeper | 1.00 | 0.00 | 3/3 | 6 | $0.0014 | - |

## A/B (decision on common metrics only)

- disabled (--no-ab): baseline suites only

## Failed cases

- intent_classifier t0: tests.eval.test_voice_addressing_live::test_a_direct_fact_ask_stays_the_fact_read[\u043a\u0430\u043a \u043c\u0435\u043d\u044f \u0437\u043e\u0432\u0443\u0442?]
- intent_classifier t0: tests.eval.test_voice_addressing_live::test_a_direct_fact_ask_stays_the_fact_read[\u043a\u0430\u043a \u043a\u043e \u043c\u043d\u0435 \u043e\u0431\u0440\u0430\u0449\u0430\u0442\u044c\u0441\u044f?]
- intent_classifier t1: tests.eval.test_voice_addressing_live::test_a_direct_fact_ask_stays_the_fact_read[\u043a\u0430\u043a \u043c\u0435\u043d\u044f \u0437\u043e\u0432\u0443\u0442?]
- intent_classifier t1: tests.eval.test_voice_addressing_live::test_a_direct_fact_ask_stays_the_fact_read[\u043a\u0430\u043a \u043a\u043e \u043c\u043d\u0435 \u043e\u0431\u0440\u0430\u0449\u0430\u0442\u044c\u0441\u044f?]
- intent_classifier t2: tests.eval.test_voice_addressing_live::test_a_direct_fact_ask_stays_the_fact_read[\u043a\u0430\u043a \u043c\u0435\u043d\u044f \u0437\u043e\u0432\u0443\u0442?]
- intent_classifier t2: tests.eval.test_voice_addressing_live::test_a_direct_fact_ask_stays_the_fact_read[\u043a\u0430\u043a \u043a\u043e \u043c\u043d\u0435 \u043e\u0431\u0440\u0430\u0449\u0430\u0442\u044c\u0441\u044f?]
