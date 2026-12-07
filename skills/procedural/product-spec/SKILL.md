---
name: product-spec
version: 1.0.1
category: documents
description: >-
  ТЗ, PRD, requirements. Триггеры: ТЗ, техническое задание, PRD, требования,
  user story, сценарий использования, критерии приёмки, спецификация, фича.
---

# Product spec

A spec is a testable contract between the person who wants the behaviour and the person
who builds it. Anything untestable is an opinion and belongs in a separate note.

## 1. Structure

1. **Problem** — who suffers, in what situation, with what measurable cost.
2. **Goal** — the state after the change, one verifiable sentence.
3. **Non-goals** — what this release deliberately does not do.
4. **Scenarios** — 3 to 7 user stories: as a role, I want, so that.
5. **Acceptance criteria** — per scenario, checkable statements.
6. **Edge cases** — empty, huge, duplicate, unavailable, unauthorised.
7. **Open questions** — with owner and needed-by date.

## 2. Acceptance criteria contract

Each criterion is given, when, then — and it is checkable by someone who did not write it:

- Given a user with no attachments, when they ask a document question, then the answer
  states that no document is attached and offers to upload one.
- Forbidden: "работает корректно", "удобный интерфейс", "быстро".

Every criterion names its observable: text, status, count, error code.

## 3. Edge-case checklist

- Empty input and empty result.
- One item and thousands of items.
- Duplicate submission.
- Dependency unavailable or slow.
- Unauthorised and partially authorised user.
- Interrupted flow, resumed later.

## 4. Quality gates

- Every goal is verifiable without reading the implementation.
- Every scenario has at least one criterion.
- Every criterion has an observable.
- Non-goals are explicit.
- No requirement references an internal module name the reader cannot open.
- No number is invented: thresholds come from the user or are marked open.

## 5. Anti-patterns

- "Система должна быть удобной" as a requirement.
- Acceptance criteria that restate the feature name.
- A spec with no non-goals, which silently grows.
- Requirements written as a solution ("добавить кнопку") without the problem.
- An invented performance threshold presented as agreed.
