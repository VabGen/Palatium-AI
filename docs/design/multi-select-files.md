# Multi-select файлов (дизайн → adoption)

Статус: **реализовано** (2026-12-01). Канон: SPEC-002 §8–9, ADR 0021,
`FileChoiceCardPolicy` / `PendingFileChoice`.

## Цель

Когда в треде несколько файлов и ask неоднозначен, пользователь должен мочь:

1. выбрать **один** файл (карточка `filesel_N`);
2. выбрать **все** файлы текущего набора (`filesel_all` / «Все файлы»);
3. выбрать **подмножество** N из M (`selection_mode=multiple` на карточке).

Composer уже принимает `multiple` на `<input type="file">` и шлёт несколько
`attachment_ids` в `/api/intents/process`.

## Контракт

| Поверхность | Поведение |
|---|---|
| HITL file-choice card | `build_actions(..., include_all=True, selection_mode="multiple")` — файлы toggles + «Все файлы» single |
| Resume multi | `HITLResolveRequest.action_ids` + `process_hitl_choice(action_ids=…)` → несколько UUID воркеру |
| `PendingFileChoice` | `names` + `selection_mode`; «все» не входит в `names` |
| Worker | несколько `attachment_ids`; бюджет — `MAX_MULTI_SELECT_ATTACHMENTS` + `budget_untrusted_text` |
| UI | `HitlCards` — checkbox toggles + «Выбрать (N)»; single-click для `filesel_all` |

## Сделано

- `ActionSpec` / `HITLOption.selection_mode`
- mint карточки: `selection_mode=multiple` + framing/title для multi
- resolve: валидация `action_ids` (все на карточке, multi-selectable)
- resume: несколько attachment_ids, cap бюджета
- UI multi-toggle + confirm
