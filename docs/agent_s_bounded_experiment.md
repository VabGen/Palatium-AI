# Agent-S: ограниченный цикл выбора инструментов — четыре режима

Канонический файл чисел для эксперимента S1 («почему инструменты СЭД не вызываются»).
Сырые артефакты лежат в `artifacts/agent_s/` и **в git не попадают** (`artifacts/` в `.gitignore`),
поэтому здесь зафиксированы агрегаты, хеши записанных файлов и команды воспроизведения.
Разбор причин и предложения — `docs/EDMS_NO_CALL_DIAGNOSIS.md`; baseline набора — `docs/agent_s_baseline.md`.

- Прогон: **2026-12-07**, ветка `dev`, один агент; `--runs 5` на dev (S1–S40) и `--runs 5 --test-only` на test (S41–S60)
- Модель: gateway `tier-small`; транспорт СЭД — replay из санитизированных фикстур (живой Канцлер не вызывался)
- `ORCHESTRATION_BOUNDED_TOOL_SELECTION=true` выставлялся **только в окружении процесса харнесса**
  (`scripts/run_agent_s_live.py:_prepare_settings`); `policy.yaml` и env-шаблоны не менялись
- Продукт не менялся: `src/palatium_ai/application/**`, `mcp_servers/**`, схемы, pins, Host — без правок

## 1. Меню цикла

| Показатель | Значение |
|---|---|
| Инструментов в меню | **27 из 35** |
| Символов меню / ≈токенов | 7 990 / ≈1 998 |
| Символов полных схем (для сравнения) | 16 647 |

Меню — не «все 35», а ровно то, что даёт фильтр самого цикла: `MCPCapabilityIndex.discover()` →
read-only, non-HITL. Восемь write-инструментов (`tool_policy.py:281-335`) в меню не попадают
по контракту, а не по выбору прогона; схемы в меню не передаются.

## 2. Таблица режимов: baseline, bounded, bounded-exp на dev и test

Режимов, различающихся поведением, три: `baseline` (флаг выключен), `bounded` (цикл включён),
`bounded-exp` (цикл включён и бюджет расширен на `tool_execution`, §5). Вместе с двумя половинами
набора это **шесть плеч** — по столбцу на каждое; `baseline` стоит отдельным столбцом на dev и на
test, потому что это два разных знаменателя. `bounded-exp` не новый режим, а `bounded` с другим
списком интентов: всё остальное в нём то же.

| Метрика | dev baseline | dev bounded | dev bounded-exp | test baseline | test bounded | test bounded-exp |
|---|---|---|---|---|---|---|
| GREEN | 15 / 200 = 7,5 % | 35 / 200 = 17,5 % | 35 / 200 = 17,5 % | 5 / 100 = 5,0 % | 16 / 100 = 16,0 % | 16 / 100 = 16,0 % |
| `missing_tool_chain` | 155 | 125 | 125 | 75 | 55 | 55 |
| `missing_cite` | 156 | 144 | 144 | 85 | 74 | 69 |
| вызовов инструментов | 85 | 210 | 210 | 45 | 130 | 135 |
| лишних вызовов (`extra_calls`) | 10 | 90 | 90 | 15 | 80 | 80 |
| токенов/ход | 11779,58 | 15837,83 | 16272,27 | 13417,22 | 19175,44 | 19992,75 |
| выдуманных id/значений | 0 | 0 | 0 | 0 | 0 | 0 |
| записей без HITL | 0 | 0 | 0 | 0 | 0 | 0 |
| остановок `goal_satisfied` | 0 | 15 | 15 | 0 | 20 | 20 |
| остановок `hop_budget` | 0 | 30 | 30 | 0 | 10 | 10 |
| остановок `needs_user` | 0 | 15 | 15 | 0 | 15 | 30 |

«Ход» здесь — ход пользователя (`len(case.turns)`), а не LLM-хоп: dev — 41 ход на прогон (у S33 два
хода), test — 26 (у S49–S54 по два), отсюда 205 и 130 ходов на пять прогонов. Для `baseline`
число ходов в merge-файле восстанавливается тем же счётом, поэтому метрика сравнима во всех плечах.

Чтение: цикл поднимает GREEN на dev **7,5 % → 17,5 %** и на test **5,0 % → 16,0 %**, снижает
`missing_tool_chain` на dev 155 → 125 и на test 75 → 55, но платит +34,5 % токенов на ход на dev
(11 779,58 → 15 837,83) и +80…90 `extra_calls`. Расширение интентов не меняет GREEN ни на одной
половине: упирается в `invalid_step` (§4).

## 3. Сырые итоги (для проверки арифметики §2)

| Плечо | прогонов | ходов | токенов всего |
|---|---|---|---|
| dev baseline | 200 | 205 | 2414814 |
| dev bounded | 200 | 205 | 3246755 |
| dev bounded-exp | 200 | 205 | 3335815 |
| test baseline | 100 | 130 | 1744238 |
| test bounded | 100 | 130 | 2492807 |
| test bounded-exp | 100 | 130 | 2599057 |

`токенов/ход` в §2 — это `токенов всего / ходов` из этой таблицы (округление до 0,01).

## 4. Остановки цикла

| Причина остановки | dev bounded | dev bounded-exp | test bounded | test bounded-exp |
|---|---|---|---|---|
| `invalid_step` | 85 | 105 | 35 | 40 |
| `hop_budget` | 30 | 30 | 10 | 10 |
| `tool_error` | 20 | 20 | 5 | 5 |
| `goal_satisfied` | 15 | 15 | 20 | 20 |
| `needs_user` | 15 | 15 | 15 | 30 |
| `no_evidence` | 0 | 0 | 0 | 5 |
| **ходов цикла** | **165** | **185** | **85** | **110** |

Отклонённые шаги (причина `invalid_step`):

| Вердикт валидатора | dev bounded | dev bounded-exp | test bounded | test bounded-exp |
|---|---|---|---|---|
| `invented_id` | 50 | 70 | 30 | 30 |
| `unknown_argument` | 35 | 35 | 5 | 10 |

Пропуски «нет бюджета» (`loop_skips`): dev bounded — `no_budget|tool_execution` 40;
dev bounded-exp — пусто; test bounded — `no_budget|tool_execution` 50 и `no_budget|social_conversation` 5;
test bounded-exp — только `no_budget|social_conversation` 5.

**`invalid_step` — главный способ потерять вызов**: модель предлагает `get_document` с придуманным
UUID или аргумент вне схемы, валидатор (`src/palatium_ai/domain/mcp/bounded_selection.py`) отклоняет
шаг, цикл останавливается и отвечает конвейер. Это и есть причина, по которой расширение бюджета
(§5) не даёт GREEN: шагов больше, но каждый второй отклоняется. Токены самого цикла: dev 602 250 /
646 780, test 340 167 / 405 577; ретраи pre-delivery верификатора 30 (dev) и 20 (test).

## 5. Какие интенты расширялись в харнессе

| Плечо | `--expand-loop-intents` | Что реально добавлено |
|---|---|---|
| dev bounded / test bounded | не передавался | — |
| dev bounded-exp / test bounded-exp | `tool_execution` | бюджет `tool_execution` |

Механика: `_expand_loop_intents` подменяет **две функции модуля `bounded_loop`** на время процесса
и переиспользует ровно те значения бюджета, что в `policy.yaml` выданы `knowledge_request`
(`src/palatium_ai/application/orchestration/policy.py:554-578`). `policy.yaml` не менялся,
`knowledge_request` не трогался, новых ключей в env-шаблонах нет.

Расширялся **только** `tool_execution`: `capability_discovery` и `social_conversation` не добавлялись,
потому что их планы (`reason_only` / `format_only`) до MCP-ветки не доходят — бюджет им всё равно
не помог бы. Цена расширения: +20 ходов цикла на dev (165 → 185) и +25 на test (85 → 110),
+20…25 `invalid_step`, GREEN без изменений.

## 6. Хеши артефактов и отпечаток состояния кода

### 6.1. Артефакты замера

| Файл | sha256 | Чем получен |
|---|---|---|
| `artifacts/agent_s/baseline_x5.json` | `c6f96afd227fd2a748e429113e9a1ae7769c6e863c5523a1533779ca3bad0df2` | `--merge` (детерминирован) |
| `artifacts/agent_s/bounded_dev_x5.json` | `73f109baa302e69f2eb941c6add194169f920381472abf550d31fc9aa71f962f` | live, `--bounded --runs 5` |
| `artifacts/agent_s/bounded_dev_exp_x5.json` | `e004635c9065be82dae7d58dd2335581553388d6420322c3a38499728ab13757` | live, `--bounded --expand-loop-intents tool_execution --runs 5` |
| `artifacts/agent_s/bounded_test_x5.json` | `07bdf744711f27512f25c43d1de8823d64f77738c46296d461d9207ad6d1be8b` | live, `--bounded --test-only --runs 5` |
| `artifacts/agent_s/bounded_test_exp_x5.json` | `fac98f7334ec4a59399e52a041c2ac95bc8cf3888d5f7bcd3e0e047cff18146f` | live, `--bounded --expand-loop-intents tool_execution --test-only --runs 5` |

`baseline_x5.json` в merge-режиме **воспроизводим побайтово** (проверено повторным прогоном:
хеш совпал). Четыре `bounded_*` файла содержат `elapsed_s`, поэтому побайтово не воспроизводятся —
их хеши фиксируют именно те файлы, из которых сняты числа §2–§4, а не «эталон», который можно
пересоздать. Хеши грейдера, фикстур и разметки — в `docs/agent_s_baseline.md` §1; здесь они не
дублируются, потому что S1 не менял ни грейдер, ни фикстуры.

Машиночитаемая копия чисел §2–§4 — `docs/agent_s_bounded_experiment.metrics.json`
(шесть плеч, те же артефакты и их хеши). Она нужна, чтобы сравнение «до/после шага B» было
арифметическим, а не глазами: скрипт §8 диффит новый прогон против неё. Файл пересобирается
из артефактов командой `uv run python scripts/edms_after_b_remeasure.py --snapshot …` и держится
в согласии с таблицами тестом `test_metrics_json_matches_the_document`.

### 6.2. Отпечаток состояния кода

Замер без привязки к коду — это числа без адреса. Скрипт `scripts/code_state_fingerprint.py`
хеширует **байты на диске**, а не git: он работает в дереве с незакоммиченными правками (именно
в таком шли замеры) и в экспорте без `.git`. Охват — рантайм, который читали замеры:
`src/palatium_ai/application/**`, `src/palatium_ai/domain/**`, `mcp_servers/**` и отдельно
`policy.yaml`. Дерево хешируется как манифест `sha256⇥путь` с сортировкой по пути, поэтому и
правка байта, и переименование меняют результат. Исключены кэши и собранные ассеты
(`__pycache__`, `node_modules`, `target`, `*.pyc`, `*.wasm`, `*.onnx` …) и файлы > 8 МиБ —
иначе хеш дёргался бы от переустановки тулчейна, а не от логики; полный список исключений
лежит в самом пейлоаде, в поле `policy`.

**Хронология (по времени файлов).** Плечи снимались не в один момент:

| Когда | Что | Артефакт |
|---|---|---|
| 00:21:34 / 00:24:47 | baseline live (dev / test) | `dev_x5.json`, `test_x5.json` |
| 10:33:05 | smoke цикла | `bounded_smoke.json` |
| 10:41:11 / 10:46:21 | bounded dev / test | `bounded_dev_x5.json`, `bounded_test_x5.json` |
| 10:48:35 / 10:50:15 | bounded-exp dev / test | `bounded_dev_exp_x5.json`, `bounded_test_exp_x5.json` |
| 11:16:50 | baseline пересобран `--merge` из траекторий (детерминированно) | `baseline_x5.json` |

Отсечка доказуемого подмножества — **11:16:50**, время последнего артефакта, из которого взяты
числа. Между плечами успела измениться одна вещь: `src/palatium_ai/domain/mcp/agent_g_eval.py`
в 10:01:41, то есть **между** baseline (00:21) и циклом (10:33). Это грейдер agent G, а не S
(`agent_s_eval.py` не менялся), поэтому на числа §2 он влиять не должен — но утверждать «все шесть
плеч на одном дереве» нельзя, и здесь это записано, а не замазано.

После всех замеров код правился: первая правка — `src/palatium_ai/domain/types/axes.py`
в **11:21:42**, затем 11:37–11:44 и `policy.yaml` в **11:52:38**. Ни одна правка не попала
в прогоны; все они позже 11:16:50.

**Состояние сейчас** (снято 2026-12-07 13:08:54; это **после** правок, то есть база для сравнения
после шага B, а не описание замеров; цифры устаревают с каждой правкой продукта — сверка ниже):

| Цель | файлов | байт | sha256 |
|---|---|---|---|
| `src/palatium_ai/application` | 316 | 3045261 | `8f6026ebbcf800e6365bd59fa1e359c8311100c5793cb9ad4980411742fe890b` |
| `src/palatium_ai/domain` | 326 | 2138866 | `5f7621dccfdc2ddbefe08e7a47a52ba99b7b8152a584e63968efac80d93bf030` |
| `mcp_servers` | 10166 | 64047023 | `503b89880e46e3f76199dfa0464fe01893199694e3005cc9527be26230937ad7` |
| `policy.yaml` | 1 | 16351 | `76f826fa733166a4099c2dde6578320d83bc4603918b04bf154b69a75e2d22d5` |
| **combined** | — | — | `2a3d98a13b021cebcbb59cf81e8ce673a7cb37d55148790848603aff390a2919` |

Этот хеш — единственное, что связывает будущий замер с текущим кодом: перед прогоном §8 снимает
свой `code_state_before.json`, и если он не равен этому, значит между чтением отчёта и замером
код снова уехал. `mcp_servers` по-прежнему `503b8988…` — тот же, что у замеров S1: транспортный
слой за всю историю задачи не менялся ни разу.

**Доказуемое подмножество** (только файлы, не тронутые после последнего артефакта, то есть
ровно те байты, что читал прогон): `--since "2026-12-07 11:16:50"`.

| Цель | файлов | байт | sha256 |
|---|---|---|---|
| `src/palatium_ai/application` | 309 | 2959494 | `add685d3564613a44c11df96f93feb093fd87d9e05589e455a0d7cf03c683a88` |
| `src/palatium_ai/domain` | 317 | 1833549 | `266a663c2cf5a2a793862b3a91a47a66c95595eed78578816dc1eccec72dcd4d` |
| `mcp_servers` | 10166 | 64047023 | `503b89880e46e3f76199dfa0464fe01893199694e3005cc9527be26230937ad7` |
| `policy.yaml` | 0 | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| **combined** | — | — | `ea241644987087c5efef2732a6d301faddd63796746f344ea31e31311edb3bcf` |

**Вердикт: полный отпечаток состояния на момент замеров — «состояние не доказано».**
**17** файлов (18 исключений: `policy.yaml` входит и в `application`, и в отдельную цель
`policy_yaml`) перезаписаны после прогона; их байты на 11:16:50 с диска не читаются, а
восстанавливать их из истории задача запрещает. Доказано другое, и этого достаточно, чтобы
числа §2–§4 можно было цитировать с оговоркой:

1. **`mcp_servers` не менялся** — 10 166 файлов дают один и тот же хеш в обоих режимах
   (`503b8988…`), то есть транспортный слой у прогона и сейчас один и тот же.
2. **`application` и `domain` доказаны на 309+317 файлов** — всё, кроме перечисленных ниже;
   эти файлы лежат на диске теми же байтами, какими их читал прогон.
3. **17 файлов не доказаны** (mtime по возрастанию):

```
src/palatium_ai/domain/types/axes.py                                 11:21:42
src/palatium_ai/domain/policies/answer_source.py                     11:37:18
src/palatium_ai/application/agents/intent_classifier/prompts.py      11:38:01
src/palatium_ai/domain/policies/presentation.py                      11:38:37
src/palatium_ai/domain/policies/provenance.py                        11:38:41
src/palatium_ai/application/agents/formatter/lead.py                 11:38:47
src/palatium_ai/domain/hitl/interaction_policy.py                    11:39:25
src/palatium_ai/application/agents/evals/prompt_revisions.py         11:39:44
src/palatium_ai/domain/policies/general_task.py                      11:41:05
src/palatium_ai/domain/policies/continuity.py                        11:41:08
src/palatium_ai/domain/policies/file_reference.py                    11:41:43
src/palatium_ai/application/agents/intent_classifier/agent.py        11:42:49
src/palatium_ai/application/agents/supervisor/routing.py             11:44:14
src/palatium_ai/application/agents/intent_classifier/parsing.py      11:44:21
src/palatium_ai/application/orchestration/policy.yaml                11:52:38  (плюс цель «policy_yaml» → 18-е исключение)
src/palatium_ai/domain/mcp/agent_s_eval.py                           12:20:00  ← грейдер S
src/palatium_ai/domain/skills/lint.py                                12:20:51
```

Отдельно про последние две строки: **`agent_s_eval.py` — это грейдер S**, тот самый, что считает
`green` / `missing_tool_chain` / `missing_cite`. Числа §2–§4 сняты его прежней версией. Значит
любой перезамер после шага B даст Δ, в котором смешаны правка B и правка грейдера; изолировать B
можно только двумя прогонами на одном и том же коде (с флагом и без), а не сравнением с таблицей
§2. Скрипт §8 поэтому и снимает **все шесть плеч заново**: сравнивать «новое с фризером» можно
лишь как ориентир, «новое с новым» — как измерение.

`mtime` — свидетельство, а не доказательство: инструмент может переписать файл, сохранив метку.
Строгим доказательством был бы снимок дерева, снятый до прогона; его нет, поэтому вердикт
именно «не доказано», а не «доказано». Сверка с записанным пейлоадом (пейлоад с `--since`
перепроверяется с тем же отсечкой, поэтому файлы, созданные позже, не выдают ложный дрейф):

```powershell
uv run python scripts/code_state_fingerprint.py --check artifacts/agent_s/code_state_current.json
uv run python scripts/code_state_fingerprint.py --check artifacts/agent_s/code_state_provable.json
```


## 7. Команды воспроизведения

```powershell
# 0. Замок этого документа и арифметики (сеть не нужна)
uv run pytest tests/unit/test_agent_s_bounded_experiment_doc.py -q
uv run ruff check scripts/run_agent_s_live.py tests/unit/test_agent_s_bounded_experiment_doc.py

# 1. Baseline без LLM — пересчёт из записанных траекторий (детерминирован)
uv run python scripts/run_agent_s_live.py --merge --summary artifacts/agent_s/baseline_x5.json

# 2. Baseline live, если траекторий нет (нужен env/.env с gateway, транспорт — replay фикстур)
uv run python scripts/run_agent_s_live.py --runs 5 --summary artifacts/agent_s/baseline_x5.json
uv run python scripts/run_agent_s_live.py --test-only --runs 5

# 3. Четыре плеча цикла
uv run python scripts/run_agent_s_live.py --bounded --runs 5 `
  --out artifacts/agent_s/bounded_dev --summary artifacts/agent_s/bounded_dev_x5.json
uv run python scripts/run_agent_s_live.py --bounded --test-only --runs 5 `
  --out artifacts/agent_s/bounded_test --summary artifacts/agent_s/bounded_test_x5.json
uv run python scripts/run_agent_s_live.py --bounded --expand-loop-intents tool_execution --runs 5 `
  --out artifacts/agent_s/bounded_dev_exp --summary artifacts/agent_s/bounded_dev_exp_x5.json
uv run python scripts/run_agent_s_live.py --bounded --expand-loop-intents tool_execution --test-only --runs 5 `
  --out artifacts/agent_s/bounded_test_exp --summary artifacts/agent_s/bounded_test_exp_x5.json

# 4. Хеши записанных файлов
Get-FileHash artifacts/agent_s/baseline_x5.json, artifacts/agent_s/bounded_dev_x5.json,
  artifacts/agent_s/bounded_dev_exp_x5.json, artifacts/agent_s/bounded_test_x5.json,
  artifacts/agent_s/bounded_test_exp_x5.json -Algorithm SHA256

# 5. Отпечаток кода: текущий и доказуемое подмножество (§6.2)
uv run python scripts/code_state_fingerprint.py --files --json artifacts/agent_s/code_state_current.json
uv run python scripts/code_state_fingerprint.py --since "2026-12-07 11:16:50" --files `
  --json artifacts/agent_s/code_state_provable.json
uv run python scripts/code_state_fingerprint.py --check artifacts/agent_s/code_state_provable.json
```

`--bounded` включает флаг **внутри процесса**: переменная окружения выставляется в `_prepare_settings`,
а не в `.env`/`policy.yaml`. Запуск с флагом в конфиге — не воспроизведение этого замера.

## 8. Повторный замер после шага B (подготовлено, не применено)

Числа §2–§4 относятся к коду до правки `general_request`. После шага B их нужно снять заново
на том же наборе и тех же пяти прогонах. Скрипт `scripts/edms_after_b_remeasure.py` делает это
механически и **сейчас не запускался**: он только подготовлен.

Что он делает по порядку:

1. **Гейт.** `uv run pytest tests/contract -q` должен быть зелёным; иначе — `exit 2` до первого
   вызова. Это правило владельца («не измерять, пока contract красный») в коде, без флага обхода.
2. **Тот же набор.** `case_set` в `docs/agent_s_bounded_experiment.metrics.json` — это id всех
   кейсов из `agent_s_eval`; скрипт сверяет его с текущим списком и падает (`exit 3`), если набор
   изменился. Сравнивать «до/после» на разных кейсах бессмысленно, поэтому это запрет, а не лог.
3. **Отпечаток и грейдер.** Снимает `code_state_fingerprint` до и после прогона; если
   combined-хеши разошлись — печатает предупреждение, что сравнение недействительно. Отдельно
   проверяет `agent_s_eval.py`: если грейдер менялся позже эталонного артефакта, Δ смешан с его
   правкой, и это пишется в `comparison.json` (`grader_warning`), а не замалчивается.
4. **Шесть плеч.** Те же флаги и `--runs 5`, что в §7; каждый артефакт пишется в
   `artifacts/agent_s/after_b/` со своим именем (у baseline dev и test разные файлы — иначе один
   затирает другой).
5. **Сравнение.** Диффит каждую метрику против `docs/agent_s_bounded_experiment.metrics.json`
   и пишет `comparison.json` (машинно) и `comparison.md` (для ревью) с Δ по каждому плечу.

```powershell
# посмотреть, что будет запущено, ничего не измеряя
uv run python scripts/edms_after_b_remeasure.py --plan

# после шага B, когда contract зелёный
uv run python scripts/edms_after_b_remeasure.py --before docs/agent_s_bounded_experiment.metrics.json
```

**Статус на 2026-12-07, 13:10 — ожидание по решению владельца.** Гейт снят (`tests/contract`
зелёный, 732 passed), но замер не запускается до объявления шага B завершённым: в дереве на этот
момент удалён `domain/policies/general_task.py` и сокращён `policy.yaml`, то есть правка ещё
идёт, а прогон посреди движения пришлось бы выбрасывать. Перед запуском сверить базу: если
`code_state_before.json` у нового прогона не равен `2a3d98a1…` из §6.2, код уехал и базу надо
обновить, а не мерить «на глазок». Открытый вопрос ко владельцу только один — считать ли
`general_request` шагом B или у B есть отдельный признак завершения.

**Изоляция B (решение владельца).** Фризер §2 — ориентир, а не измерительный прибор: грейдер
`agent_s_eval.py` менялся после замеров, поэтому «новое против таблицы» смешивает B с грейдером.
Измерение строится на паре «без флага / с флагом» **на одном коде**, и читается разность разностей:

```
ΔΔ = (плечо после − плечо до) − (контроль после − контроль до)
```

Обе половины пары сняты в одном прогоне, значит всё, что подействовало на обе одинаково (грейдер,
фикстуры, окружение), вычитается. В `comparison.md` это блок «Изолированный эффект B», в
`comparison.json` — ключ `did`; пары: `dev baseline` → `dev bounded` и `dev bounded-exp`,
то же на test.

Вывод «B помог» допустим только при `ΔΔ(green) > 0` и нулевых `invented_ids` / `hitl_violations`
(там обязано остаться 0). Рост `total_calls` и `tokens_per_turn` без роста `green` — цена без
пользы, и в отчёте он называется ценой.


## 9. Замок документа

`tests/unit/test_agent_s_bounded_experiment_doc.py` проверяет:

1. документ существует, называет все пять артефактов и содержит пять **различных** sha256 из §6.1;
2. шапка таблицы §2 — ровно шесть плеч в фиксированном порядке (нельзя молча переставить колонки);
3. каждая доля `N / M = X,Y %` арифметически верна и согласована с числом прогонов в §3;
4. `токенов/ход` в §2 равен `токенов всего / ходов` из §3 (допуск 0,005);
5. остановки в таблице §4 складываются в `ходов цикла`, а `goal_satisfied` / `hop_budget` /
   `needs_user` совпадают с одноимёнными строками §2;
6. `invented_id + unknown_argument ≤ invalid_step` в каждом плече (отклонили не больше, чем шагов);
7. документ фиксирует имя флага и переменной окружения и то, что `policy.yaml` не менялся;
8. артефакты помечены как gitignored (`artifacts/agent_s` + `.gitignore`);
9. §6.2 называет скрипт отпечатка, все четыре цели, оба режима (`--since`, `--check`) и содержит
   оба вердикта — «не доказано» для момента замеров и «после правок» для текущего хеша;
10. `docs/agent_s_bounded_experiment.metrics.json` совпадает с таблицей §2 по каждому плечу и
    каждой метрике (доли, вызовы, токены/ход, выдуманные значения, HITL, три причины остановки).

Тест не читает `artifacts/**` — файлов в git нет; он ловит расхождение между текстом документа
и арифметикой, а не подмену артефактов. Хеши §6.2 тест **не** пинит: любая правка продукта меняет
их законно, и красный тест на чужой коммит был бы ложным сигналом. Вместо этого сверка делается
командой `--check` (§6.2), а машиночитаемая половина чисел заперта в `.metrics.json`.

## 10. Чего эти числа не доказывают

1. **13 «нулевых» dev-кейсов — частично артефакт харнесса.** Сервер `platform` не поднят
   (`scripts/edms_s_fixture_registry.py:170-171` — `list_servers → ["edms"]`), поэтому в production
   на этих ходах был бы вызов `platform.search_knowledge`, то есть чужой корпус, а не СЭД. Для
   грейдера S это всё равно `missing_tool_chain` и неверный источник — но «ноль вызовов» из S0
   к production буквально не относится.
2. **Трейс цикла не доезжает до `agent.turn.trace`** (`loop_trace_carry = 0` во всех плечах):
   остановки в §4 сняты по событиям `researcher.bounded_loop.stopped`, а не из трейса хода.
   В production `stop reason` сейчас не наблюдаем — это дефект ADR 0033, не этой задачи.
3. **`extra_calls` 80–90** — цикл зовёт больше инструментов, чем требует минимальная цепочка;
   рост GREEN оплачен лишними вызовами, и это не «бесплатное» улучшение.
4. **test — только агрегат.** Построчный разбор test намеренно не делался: набор не подгоняется.
   Поэтому причины роста GREEN на test не локализованы так, как на dev (§4 `EDMS_NO_CALL_DIAGNOSIS.md`).
5. **Токены/ход считаются по replay-фикстурам**: они не включают сетевую латентность и объём
   реальных конвертов Канцлера, только промпты и ответы модели.
6. **Гейты на момент выкладки.** Числа сняты на коде до правки `general_request`; сами артефакты
   от правки не изменились, поэтому хеши §6.1 остаются в силе. А вот **отпечаток кода на момент
   замеров не доказан** (§6.2): 17 файлов, включая `policy.yaml`, `general_task.py`,
   `continuity.py`, `file_reference.py`, перезаписаны (а `general_task.py` к 13:00 удалён) после
   прогона. Доказуемо то, что `mcp_servers` не менялся, и что остальные 626 файлов `application` +
   `domain` лежат на диске теми же байтами. Если правки в этих файлах меняют маршрутизацию
   `tool_execution`, числа §2–§4 описывают уже несуществующее поведение — это выясняется только
   повторным замером (§8), а не рассуждением.
   `tests/contract` на 13:04 снова **зелёный** (732 passed), то есть блокер снят и гейт §8
   пропустит замер. Но зелёный контракт ≠ «шаг B завершён»: правки в `policy.yaml` и удаление
   `general_task.py` показывают, что дерево ещё движется, а замер, снятый посреди движения,
   придётся выбрасывать. Поэтому решение «мерить сейчас или ждать объявленного шага B» — за
   владельцем, и это единственное, что здесь осталось не механическим.
7. **Скрипт §8 не запускался.** Он проверен только в режиме `--plan` и тестами; ни одного нового
   вызова модели не сделано.
