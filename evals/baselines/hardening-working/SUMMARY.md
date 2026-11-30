# Live prompt baseline

- baseline commit: `e9846315b08a8b3e20828352d9cce6b1c6f31096` (e984631)
- prompt source: `working`
- trials: 3
- generator: gateway/tier-small
- observed models (from provider responses): tier-small
- gateway: litellm 1.109.1 at http://127.0.0.1:4000 (version 1.103.0)
- judge: qwen/qwen-turbo
- ceiling: $2.0000
- spent: $0.0325
- complete: True
- working tree unchanged: True

## Baseline suites

| suite | pass mean | std | trials measured | calls | cost | blocked |
| --- | --- | --- | --- | --- | --- | --- |
| intent_classifier | 1.00 | 0.00 | 3/3 | 27 | $0.0266 | - |
| contextualizer | 1.00 | 0.00 | 3/3 | 12 | $0.0042 | - |
| memory_keeper | 1.00 | 0.00 | 3/3 | 6 | $0.0017 | - |

## A/B (decision on common metrics only)

- disabled (--no-ab): baseline suites only

## Failed cases

- none
