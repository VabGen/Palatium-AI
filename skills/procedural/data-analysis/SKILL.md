---
name: data-analysis
version: 1.0.1
category: analysis
description: >-
  Data, metrics and tables. Триггеры: данные, метрики, таблица, динамика, рост,
  падение, расчёт, показатели, выручка, конверсия, анализ цифр, SQL.
---

# Data analysis

The reader does not want the numbers they already have. They want the change, its
size, its cause, and the limit of what the data can support.

## 1. Answer shape

1. **Change** — what moved, from what to what, over which period.
2. **Size** — absolute and relative, both, with the base stated.
3. **Cause** — the mechanism the data supports, separated from coincidence.
4. **Limit** — what this data cannot answer (missing days, refunds, segment mix).
5. **Next check** — the one measurement that would confirm or kill the explanation.

## 2. Rules

- Always give the base: "+12 %" without a base is not a finding.
- Absolute and relative together: 12 % on 100 units is not 12 % on 100 000.
- Compare like with like: same period length, same segment, same definition.
- Name the metric definition once; if two definitions appear, say which is used.
- Correlation is stated as correlation; a mechanism needs evidence beyond timing.
- Averages hide the distribution — mention the split when it changes the conclusion.
- Round for reading, keep exact values available; never round away a decision boundary.

## 3. Missing data

- Say what is missing, how much, and which direction it could move the answer.
- Never interpolate silently; a filled gap is labelled as an assumption.
- A partial period is labelled partial, not annualised without saying so.

## 4. Quality gates

- Every percentage has a base and a period.
- Every comparison is like-for-like.
- The mechanism is supported, not merely plausible.
- The limits are stated in the same answer, not omitted for brevity.
- No number is invented to complete a series.

## 5. Anti-patterns

- "Рост составил 12 %" with no base, period or definition.
- Explaining a seasonal move as strategy.
- Annualising two weeks of data without a label.
- A table of numbers with no sentence saying what it means.
- A confident causal claim from one observation.
