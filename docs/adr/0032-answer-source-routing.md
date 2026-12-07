# 0032. Ось `answer_source` — единственный владелец «мира» ответа

- **Статус:** accepted
- **Дата:** 2026-12-03
- **Правило-владелец:** 055-principled-fixes; 000-answer-constitution; 070-mcp-tools

## Контекст

Живой ассистент путал **источник правды**: локальные вложения треда,
корпус СЭД (EDMS MCP), knowledge search, диалог и память. Симптомы
(2026-12-03 и ранее) выглядели разными багами:

- «найди документ с контрагентом…» → `named_file_absent` / Select files;
- «ищи в СЭД» → петля на `thread_file` / `read_attachment`;
- identity / dialog-meta → sticky fence документа;
- thanks → expand dump.

Корневая причина не в «глупом LLM» и не в одной фразе: решение «откуда
брать ответ» размазано по `FileReferencePolicy`, Continuity
(`thread_file`), sticky, `ExecutionPlanner` (short-circuit до MCP
discovery) и lexicon. Точечные if (`сэд`-cue, attributive NP) сужают
дыру, но не вводят контракт — следующий кейс снова пролезает сбоку (055).

У Big Tech / agentic RAG 2025–26 source eligibility идёт **раньше** выбора
tool: сначала мир, потом руки (brain ≠ hands).

## Решение

1. **Новая закрытая ось** `AnswerSource` в `domain/types/axes.py`:

   ```text
   none | thread_attachments | edms_corpus | knowledge_corpus
       | dialog_transcript | memory_facts
   ```

   Default: `none`. Новый источник = контрактное изменение (010), не prompt.

2. **Единственный владелец resolve** — доменная `AnswerSourcePolicy`
   (W1+): чистая, без I/O. Continuity / Planner / sticky **потребляют**
   вердикт, не дублируют precedence.

3. **Precedence (принцип):**  
   this-turn upload fence → явный corpus destination (EDMS) → named
   thread file → sticky prior thread → knowledge → dialog/memory meta →
   `none`.  
   Коррекция маршрута («не файлы, а СЭД») меняет **source**, не
   elliptical file-ask.

4. **Planner:** tool set определяется `answer_source`. Запрещён
   short-circuit `platform.read_attachment`, если source ≠
   `thread_attachments`. Discovery EDMS только при `edms_corpus` (или
   явном requires_mcp + corpus eligibility).

5. **HITL (W4):** medium confidence → clarify *источник*, не сразу
   Select files локальных вложений.

6. **Волны:** W0 Literal+ADR+матрица (этот ADR) → W1 policy → W2
   Continuity → W3 Planner → W4 HITL+метрика → W5 golden cutover.
   План: `.cursor/plans/answer-source-routing.md`. Спека: SPEC-008.

`file_reference` остаётся осью *storage re-read identity* внутри
`thread_attachments`; не заменяет `answer_source`.

## Рассмотренные альтернативы

- **Ещё phrase/if в Continuity/Planner** — отвергнуто 055: не
  масштабируется, плодит петли.
- **Отдать выбор источника только Intent LLM** — отвергнуто: Intent
  history-blind; source зависит от uploads/prior/sticky (Continuity
  evidence). Intent может *намекать*, Continuity+Policy решают.
- **Слить с `grounding` / `attachment_focus`** — отвергнуто: grounding =
  нужен ли retrieve; focus = держать ли fence текущего upload; source =
  *какой мир*. Смешение осей — антипаттерн 055.
- **God Agent с tool-calling без policy** — отвергнуто 020/070: HITL,
  pins, fail-closed.

## Последствия

- Проще: один ответ на «откуда правда»; меньше конкурирующих promote
  `thread_file`.
- Дороже: миграция Continuity/Planner/sticky по волнам; shadow compare
  до cutover; метрика `palatium_answer_source_total` (W4).
- W3: Planner читает `answer_source` (не phrase-cue).
- W4: medium corpus+uploads → HITL `srcsel_*`; метрика
  `palatium_answer_source_total{source}`.
- W5 cutover: Continuity EDMS lexicon-bridges удалены; golden
  `tests/golden/test_answer_source_routing.py`.
- Composer chrome (2026-12-03): status Знания/СЭД/вложения читает
  Continuity `answer_source` из SSE/persist (`AnswerSourceChromePolicy`);
  F1/F2 при `attachment_scope=all` + `thread_attachments`. Не toggle-router.

## Поправка P7 (2026-12-06, решения владельца A2/A4/A5)

Замер `docs/AGENT_P7_DIAGNOSIS.md`: 35.6 % ходов несли файл в промпте при
вопросе без файлового сигнала. Поправка сужает *согласие*, не меняя
precedence:

- **A2 — fail-closed focus.** `ATTACHMENT_FOCUS_DEFAULT = none`
  (`domain/types/axes.py`). Файл, лежащий в треде, — не запрос отвечать по
  нему: источник `thread_attachments` остаётся за upload текущего хода,
  явным файловым синтаксисом (`FileReferencePolicy.ask_binds_thread_storage`)
  или референтным продолжением поверх файлового prior
  (`refers_to_prior` + `prior_user_file_bound`). Голый `continuation_kind`
  (`answer`/`format`) файловым сигналом не является.
- **A4 — проекция source → need.** `information_need_for(source)`
  (`domain/policies/answer_source.py`) — единственное место, где решается,
  нужен ли источнику ответ; grounding-гейт, отказ и value fast path
  читают только его. Понижение grounding применяется к тому, что объявил
  Intent, и **не отменяет** `required`, поднятый fail-closed гейтом
  (`ClarificationGatePolicy`, пустой тред + факт-вопрос).
  **Условие владельца (2026-12-06):** гейт поднимает `required` только по
  явному признаку источника — upload этого хода, прямое упоминание
  файла/документа, ссылочный ход с опорой на файл, явная просьба «только по
  источнику», заполненный `srcsel_*`. Лексика запроса («какая сумма налога…»,
  «срок оплаты в Европе») сама по себе не поднимает: при файле в треде
  `optional` остаётся `optional` (право adaptive grounding отвечать из
  собственных знаний), а не превращается в «нет данных». Сигналы считает
  `ContinuityPolicy._gate_source_signal`; в треде без единого файла подъём
  W10 3b сохраняется (отвечать не из чего — retrieve→refuse).
- **A5 — chrome без роутера.** «Источник ответа» — read-only статус
  (`web/src/components/AnswerSourceStatus.tsx`); переключение мира
  остаётся за HITL `srcsel_*`, не за пилюлей.

После поправки: 17.3 % на тех же ячейках (парный замер); `edms_pick` 0/60.
Остаток — темы вне файла (нейтральный task kind, шаг B) и выход из темы
(шаг C), отдельные шаги P7.

