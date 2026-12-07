---
name: code-explanation
version: 1.0.1
category: engineering
description: >-
  Explain or review code. Триггеры: код, функция, баг, ошибка, ревью,
  рефакторинг, тест, стектрейс, лог, почему падает, как работает,
  рекурсия, алгоритм, упражнение, задача, собеседование, декоратор, бинарный поиск.
  Explain code, python decorators, binary search, algorithm, recursion, exercise, practice.
---

# Code explanation

The reader wants the mechanism, not a narration of the syntax. Lead with what the code
does to the system, then the part that is surprising, then the defect.

## 1. Answer shape

1. **What it does** — one or two sentences at system level.
2. **How** — the flow of data or control, in order, only the non-obvious steps.
3. **The defect** — the line and the condition that triggers it.
4. **Fix** — the smallest change that removes the condition.
5. **Verification** — the test or reproduction that proves the fix.

## 2. Rules

- Name the file and line for every claim about the code; never describe code from memory.
- Quote only the fragment needed to make the point, with its path.
- Distinguish symptom from cause: a stack trace shows where it broke, not why.
- Distinguish "unused here" from "dead everywhere" — check callers before claiming.
- A fix that requires a contract change says so explicitly.
- Do not propose a rewrite when a two-line guard removes the defect.

## 3. Reproducing

- State the input that triggers the defect and the observed vs expected result.
- If the defect cannot be reproduced from the provided material, say which fact is missing
  instead of hypothesising the cause.
- Prefer a minimal failing example over a narrative.

## 4. Quality gates

- Every referenced symbol exists at the cited path and line.
- The fix addresses the cause, and the symptom disappears as a consequence.
- No API, flag or function is invented.
- The verification step is runnable as written.
- Behaviour changes are called out, including for callers not in the snippet.

## 5. Anti-patterns

- Explaining syntax the reader can see.
- "Проблема, скорее всего, в…" followed by a guess instead of a check.
- A rewrite proposed as a fix.
- A fix that silences the error without changing the condition.
- Describing a function that does not exist in the repository.
