# kimi-cli — vendored prompt reference (Apache-2.0)

Вендоренная копия системного промпта официального CLI-агента Kimi. **Не SoT продукта
Palatium**: наши промпты живут в `src/palatium_ai/application/agents/**/prompts.py`, пины —
в `src/palatium_ai/application/agents/evals/prompt_revisions.py`.

## Провенанс

| Поле | Значение |
|------|----------|
| Источник | <https://github.com/MoonshotAI/kimi-cli> (официальный репозиторий Moonshot AI) |
| Коммит | `9ab1286b8fe4e6bcd116949a27ce5e0ac3389c82` (`main`, committer date 2026-09-22) |
| Лицензия | Apache-2.0 (`LICENSE`, `NOTICE` скопированы рядом) |
| Дата вендоринга | 2026-12-05 |

## Что скопировано

| Файл | Оригинал | Роль |
|------|----------|------|
| `system.md` | `src/kimi_cli/agents/default/system.md` | системный промпт агента Kimi Code CLI |
| `agent.yaml` | `src/kimi_cli/agents/default/agent.yaml` | состав инструментов + объявление сабагентов |
| `coder.yaml` | `src/kimi_cli/agents/default/coder.yaml` | персона сабагента coder |
| `explore.yaml` | `src/kimi_cli/agents/default/explore.yaml` | read-only exploration |
| `plan.yaml` | `src/kimi_cli/agents/default/plan.yaml` | read-only planning |
| `LICENSE`, `NOTICE` | корень репозитория | обязательны при распространении Apache-2.0 |

SHA-256 вендоренных файлов (для проверки дрейфа при обновлении):

| Файл | SHA-256 |
|------|---------|
| `system.md` | `7b5d21fe914df1449ccd543c7625612a78c58a63e45421fc4970dd68d38cc641` |
| `agent.yaml` | `115c3d9cfacc506dc5f5ab10ddcec8cae40c27f691738b0ce38515ea10b72078` |
| `coder.yaml` | `e1e36a1c4913067a3be5336569b9855a91564ae83e544e2e56696db0be7a65d6` |
| `explore.yaml` | `99d79ec473c8ae751a63bb722eee77311e5a2e42f6f815ac3f61ffcbcecf11a7` |
| `plan.yaml` | `9d14a92e6aeea16108f83fda92bb62c3d9a319cfe733ec953e6e37c4fb341d4a` |
| `LICENSE` | `58d1e17ffe5109a7ae296caafcadfdbe6a7d176f0bc4ab01e12a689b0499d8bd` |
| `NOTICE` | `6bdd9ca6fd120dcd6ba5e16bf2bacc01f42781fd2d9754ec934c5db05fcdc395` |

## Как можно и как нельзя использовать

**Можно:** сверять структуру (роли, порядок секций, формулировки ограничений), брать
идеи для ревизии собственных промптов, цитировать в обсуждении с указанием источника.

**Нельзя:**
- копировать текст в наши промпты без golden-кейса, пина `prompt_revisions.py`
  и записи в `docs/slo.md` (AGENTS.md: изменение поведения агента = golden + SLO);
- считать `yaml`-список инструментов описанием нашего графа: у нас ToolPolicy + HITL,
  и ADR 0033 (выбор tools внутри Worker) **не реализован**;
- тянуть сюда `.agents/`, `skills/` и прочие каталоги репозитория «за компанию».

## Обновление

Перечитать файлы по новому SHA и заменить этой же папкой; старый SHA фиксировать в
diff-описании. Автоматического синка нет намеренно — источник внешний и недоверенный.
