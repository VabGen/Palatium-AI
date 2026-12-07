---
name: plan-and-okr
version: 1.0.1
category: planning
description: >-
  Plans, roadmaps and OKR. Триггеры: план, этапы, дорожная карта, roadmap,
  спринт, бэклог, OKR, цели, сроки, зависимости, график, Gantt.
---

# Plan and OKR

A plan is a sequence of verifiable states, not a list of wishes. If a step cannot be
checked as done or not done, it is not a step.

## 1. Plan skeleton

1. **Outcome** — the state at the end, one sentence, verifiable.
2. **Constraints** — deadline, budget, people, dependencies that are fixed.
3. **Steps** — 3 to 7, each with: result, owner, duration, start condition.
4. **Order** — why this sequence; what runs in parallel and what blocks what.
5. **Checkpoints** — where the plan is re-evaluated, with the decision each checkpoint makes.
6. **Risks** — the two or three that would change the sequence, with the trigger signal.

## 2. Step contract

Each step states a result, not an activity:

- Result: "API возвращает 200 на всех 12 сценариях" — checkable.
- Activity: "занимаемся API" — not checkable, not a step.

An owner is a role or a named person, never "команда" alone. Duration is a number with
a unit. Start condition names what must be true before the step begins.

## 3. OKR rules

- Objective: qualitative, one sentence, no numbers.
- Key result: a number with a baseline and a target ("с 2.9 % до 1.5 %"), never an action.
- 2 to 4 key results per objective; more means the objective is not focused.
- No key result that is a task ("запустить X") — that is a step, not an outcome.
- Every key result names how it is measured and by whom.

## 4. Quality gates

- Every step's result is falsifiable by a third party.
- Every step has an owner and a duration.
- Blocking dependencies are named on both sides.
- The critical path is identifiable from the text alone.
- No step depends on an unnamed external party without a checkpoint.
- OKR targets are baselines plus deltas, not invented absolute numbers.

## 5. Anti-patterns

- A list of activities with dates but no results.
- Parallel steps that secretly depend on each other.
- A plan whose steps have no owner, because "everyone" owns it.
- OKR key results that are milestones in disguise.
- A deadline invented because the user did not supply one — mark it `[срок уточнить]`.
