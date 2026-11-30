# Аудит политик голоса (Phase Voice)

**Дата:** 2026-11-23. **Норма:** ADR [0020](../adr/0020-voice-model-owns-language.md)
(«детерминированно — только гарантии и системный текст; язык, тон, понимание намерения —
модель»). **Скоуп:** `src/palatium_ai/domain/policies/` — 76 файлов, 74 модуля с логикой,
139 публичных классов (измерено `ast` по дереву на этой ревизии); `__init__.py` и
`types.py` — контейнеры, не политики. **Вне скоупа:** таблица `orchestration/policy.yaml`
(это конфиг бюджета/маршрутов, не языковая эвристика), промпты агентов и i18n-каталог
(они — адресаты замены, см. Slice 3).

## Категории

| Класс | Что это | Решение |
|---|---|---|
| **(a)** | инвариант, безопасность, бюджет, права, измерение, структурное состояние, идемпотентность/кеш, retention/namespace | остаётся детерминированным |
| **(b)** | эвристика понимания языка (списки слов, regex по прозе, лексическое сходство, разрешение референса, выбор варианта по словам) | заменяется структурированным полем модели/промптом + eval; детерминированной остаётся только гарантия (валидация поля, отказ, карточка) |
| **(c)** | постправка уже сгенерированного вывода/контекста (переписать, вырезать, переразметить блоки) | удаляется после замены на уровне промпта/структурного вывода; до замены — только как tripwire с метрикой, не второй писатель |

Правило классификации: если политика **решает, что ответ значит**, — это (b)/(c). Если она
**проверяет, что гарантия выполнена** (бюджет, доказательство, право, идемпотентность,
безопасность) — это (a). (c) отличается от (b) тем, что работает уже поверх готового
пользовательского текста или собранного контекста.

## Сводка

| Категория | Модулей | Публичных классов |
|---|---|---|
| (a) остаётся | 59 | 112 |
| (b) заменить моделью | 6 | 13 |
| (c) удалить после замены | 9 | 14 |
| **Итого** | **74** | **139** |

## Таблица

### (a) Инварианты, безопасность, измерение, состояние — остаются

| Модуль | Классы (`file:line`) | Почему (a) |
|---|---|---|
| `assistant_identity.py` | функции (`__all__`), нет классов | константа личности продукта — системный текст, не понимание |
| `attachment_focus.py` | `AttachmentPromptPolicy:27` | структурный допуск upload'ов в промпт (типизированные оси) |
| `attachment_selection.py` | `AttachmentSelection:30`, `AttachmentSelectionPolicy:44` | детерминированный выбор вложений хода; неоднозначность — карточка, не догадка |
| `attachment_stickiness.py` | `AttachmentStickinessDecision:37`, `AttachmentRehydrateDecision:47`, `AttachmentStickinessPolicy:58` | состояние «с каким файлом работаем» и fail-closed rehydrate |
| `clarification.py` | `ClarificationGatePolicy:29` | маршрут по структурным полям (confidence/requires_user_choice), не по прозе |
| `compact.py` | `CompactPolicy:124` | бюджет окна контекста; обрезка только целыми репликами |
| `completion_budget.py` | функции | потолок completion по типу ответа (I18) |
| `composer_mode.py` | `ComposerModePolicy:20` | явный UI-выбор пользователя → оси интента |
| `constitution.py` | `Article:40`, `ConstitutionViolation:49`, `Constitution:105` | принципы ответа + детерминированные проверки (safety) |
| `contextualizer.py` | `ContextualizerGateDecision:27`, `ContextualizerPolicy:36` | маршрут «нужен ли LLM», экономия вызова |
| `continuity.py` | `EffectiveRoutingIntent:112`, `ContinuityPolicy:139`, `_ResolveSnapshot:1068` | маршрутизация непрерывности из структурных осей; фразовых списков нет |
| `copy_template.py` | функции | сопоставление с **нашим собственным** шаблоном, не с фразами пользователя |
| `critic.py` | `CriticGateDecision:31`, `CriticPolicy:48` | когда LLM-судья обязателен — качественный гейт |
| `critic_verdict.py` | `CriticVerdict:30`, `CriticThresholds:39` | шов I10: вердикт = диспозиция, не лог |
| `document_parts.py` | функции | допуск текстовых вложений как citeable `DocumentPart` |
| `document_synthesis.py` | `SynthesisChunk:22`, `DocumentSynthesisPolicy:34` | map-reduce-нарезка доказательств (границы промпта) |
| `formatter_fast_path.py` | `FormatterFastPathDecision:31`, `FormatterPassthroughSignals:40`, `FormatterFastPathPolicy:65` | детерминированный passthrough по измеренным сигналам |
| `formatter_memory_merge.py` | `FormatterMemoryMergeDecision:21`, `FormatterMemoryMergePolicy:30` | бюджет подсказок памяти в пейлоаде писателя |
| `graph_fact.py` | `GraphFactPolicy:12` | запрет тихого перезаписывания факта (ADR 0004) |
| `grounded_answer.py` | `GroundedAnswerDecision:51`, `GroundedShapeVerdict:65`, `GroundedAnswerPolicy:75` | I1/I2/I11: что измеренному `WorkerResult` разрешено стать |
| `grounding.py` | `GroundingEmptyDecision:20`, `GroundingPolicy:32` | маршрут доказательств; пустой поиск ≠ проза |
| `history_sanitation.py` | `MarkerRule:118`, `SanitationEntry:139`, `SanitationRegistry:245`, `RegistryEntryVerification:282`, `RegistryRatification:302`, `SanitationDecision:331`, `SanitationRemoval:374`, `ThreadSanitationPlan:387`, `SanitationBlocked:403`, `ThreadPlanResult:418`, `ThreadInvariantViolation:432`, `HistorySanitationPolicy:442`, `RegistryFingerprintIndex:634` | комплаенс-санация: точные строки реестра, бэкап до DELETE, I4/I5 |
| `hop_budget.py` | `HopBudgetDecision:48`, `HopBudgetPolicy:57` | мягкая деградация по бюджету хопа (latency) |
| `internal_vocabulary.py` | `InternalVocabularyPolicy:192` | leak-guard: внутренняя номенклатура не доходит до пользователя |
| `judge.py` | `JudgePolicy:52` | агрегация четырёх оценок + кто вправе судить (W4) |
| `llm_retry.py` | функции | transient/permanent — сетевой контракт (ADR 0011) |
| `llm_timeout.py` | функции | формула таймаута вызова |
| `locale.py` | `ReplyLocalePolicy:117` | скриптовый floor языка ответа; `hint_locale` от модели уточняет uk/be (Slice 3) |
| `memory_namespace.py` | `MemoryNamespaceBinding:19`, `MemoryNamespacePolicy:28` | привязка namespace к аутентифицированному principal (020/060) |
| `memory_recall.py` | `MemoryRecallDecision:47`, `MemoryRecallPolicy:62` | когда durable recall допустим на горячем пути |
| `origin_ceiling.py` | `OriginCeilingPolicy:17` | ASI-06 origin ceiling: демоут/исключение/промоут по trust |
| `parallel_workers.py` | `ParallelWorkersDecision:20`, `ParallelWorkerPolicy:29` | fan-out по возможностям/шагам плана, не по прозе |
| `presentation.py` | `PresentationOwnershipDecision:52`, `PresentationOwnershipPolicy:61` | single-writer контракт (I11) |
| `promotion.py` | `PromotionPolicy:32` | допуск medium → long-term по частоте/важности |
| `prompt_assembly.py` | `PromptAssemblyParts:33`, `AssembledPrompt:78`, `PromptAssemblyPolicy:87` | тиры промпт-кэша (stable/context/volatile) |
| `reasoning_effort.py` | `ReasoningEffortPolicy:23` | тир → dial reasoning (не язык) |
| `repeat.py` | `AnswerFingerprint:51`, `RepeatVerdict:111`, `RepeatGuard:119` | предохранитель повторов: один и тот же ответ → признание, не тишина |
| `researcher_observation.py` | `ResearcherObservationPolicy:36` | нужен ли JIT-перечит усечённого доказательства (065) |
| `researcher_tier.py` | `ResearcherTierDecision:17`, `ResearcherTierPolicy:26` | тир исследователя по стратегии |
| `response_cache.py` | `ResponseCacheKeyParts:32`, `ResponseCacheKeyPolicy:49` | ключ L1-кэша (идемпотентность) |
| `retention.py` | `RetentionWindows:64`, `RetentionDecision:89`, `RetentionPolicy:98` | retention-расписание, часы инжектятся |
| `retrieval.py` | `RetrievalBindingDecision:17`, `RetrievalPolicy:26` | допуск last-resort retrieval-инструментов |
| `revision.py` | `RevisionPolicy:25` | является ли ход ревизией прошлого документа |
| `rewrite_coverage.py` | `RewriteCoverage:70`, `RewriteCoveragePolicy:107` | D2: rewrite обязан нести каждое требование — измеренное покрытие |
| `sanitation_candidates.py` | `CandidateHit:80`, `CandidateGroup:107`, `CandidateReport:119` | только отчёт для оператора, ноль удалений |
| `scratchpad.py` | `SessionScratchpadPolicy:22` | структурный upsert слота из диалога, без списков фраз |
| `shape.py` | `ShapeRecipe:46`, `ShapeVerdict:95`, `ShapeRecipePolicy:105` | форма ответа как контракт (ADR 0015) |
| `soft_clarify.py` | `SoftClarifyPolicy:25` | диспозиция по структурным флагам (`choice_options_missing`) |
| `stream_display.py` | `StreamDisplayPolicy:57` | стратегия показа блока при стриминге |
| `structure_divergence.py` | `StructureDivergence:47` | измеренные сигналы расхождения структуры |
| `subagent_caps.py` | `SubagentCapExceededError:12`, `SubagentCaps:22`, `SubagentCapPolicy:31` | fail-closed потолки конкурентности |
| `subagent_context.py` | функции | свежий контекст ребёнка: handoff, не дамп родителя |
| `transform.py` | `TransformRouteDecision:34`, `TransformPolicy:43` | ось трансформации при format-continuation |
| `turn_budget.py` | `TurnBudgetCeilings:49`, `TurnBudgetVerdict:62`, `TurnBudget:107`, `TurnMeter:124`, `BudgetHeadroom:138`, `BudgetExhaustedError:155` | SPEC-007: бюджет хода, терминальный писатель |
| `uncertainty.py` | `UncertaintySignals:53`, `UncertaintyDecision:75`, `UncertaintyPolicy:84` | диспозиция по структурным сигналам неполноты, без смешивания |
| `untrusted_content.py` | `UntrustedContentThresholds:45`, `UntrustedContentResult:72`, `UntrustedContentPolicy:88` | allow/mask/quarantine/reject для недоверенного контента (020) |
| `verbosity.py` | `VerbosityPolicy:48` | ось длины → бюджет символов → API verbosity |
| `vision.py` | `VisionDecision:62`, `VisionPolicy:83` | допуск изображения к вызову модели (ADR 0007, 020/060) |
| `worker_prose.py` | `WorkerProsePolicy:27` | leak-guard: структурные конверты worker'а не попадают в прозу |

### (b) Понимание языка — заменяется моделью/промптом

| Модуль | Классы (`file:line`) | Что эвристика | Замена | Что остаётся гарантией |
|---|---|---|---|---|
| `address_formality.py` | `AddressFormalityPolicy:83` | закрытый список местоимений ты/вы по прозе (`_INFORMAL_TOKENS:30`, `_FORMAL_TOKENS:50`) | поле `address_formality` в structured-выходе понимающего слоя (Intent/Contextualizer); промпт видит регистр прошлых реплик | `TurnState.address_formality` (`domain/turn/state.py:74`) и передача в рендереры (Slice 3) |
| `extract_admission.py` | `ExtractAdmissionDecision:194`, `ExtractAdmissionPolicy:203` | `_PROFILE_SIGNAL_PATTERNS:81` — regex «меня зовут …», «call me …», «пиши по-русски» и т.п. | structured-поля extractor'а (ADR 0019): `slots[]` + `value` + `evidence` вместо распознавания по фразам | `decide(...)` — таблица допуска хода в память (`intent_turn_helpers.py:111`, `intent_graph_runner.py:821`) |
| `file_reference.py` | `FileRefCandidate:198`, `ResolverWeights:212`, `ResolverConfig:226`, `CandidateScore:267`, `FileReferenceResolution:283`, `FileReferencePolicy:326` | 43 точки regex/скоринга: какой файл имел в виду пользователь | модель предлагает кандидата (structured `file_reference` уже есть в `IntentClassificationWire:46`) + существующая HITL-карточка; лексический скоринг удаляется | отказ при неоднозначности и карточка (`PendingFileChoice`), запрет угадывать id |
| `memory_mutation.py` | `MemoryMutationPolicy:38` | выбор существующей записи по token-overlap (`overlap_ratio:70`, `best_existing_match:84`) | `memory_mutation`/`memory_text`/`memory_key` из классификатора уже есть; id записи — из выдачи recall-инструмента, а не сходства токенов | нормализация/валидация ключа и запрет слепой перезаписи (`GraphFactPolicy`) |
| `pending_file_choice.py` | `PendingChoicePick:153`, `PendingFileChoicePolicy:162` | «второй», «нижний» → выбранный пункт карточки по словам | structured-поле «выбранный `action_id`» из понимающего слоя, ограниченное предложенными вариантами | карточка и список вариантов (`domain/hitl/file_choice.py`), отказ вне списка |
| `phatic.py` | `PhaticOpening:96` (`claims_prior_greeting:66`, `decide_greeting:102`) | лексикон «мы уже здоровались» + сравнение с нашим шаблоном | живой social-ход уже у модели с историей (Slice 2); политика остаётся только для budget-exhausted и tripwire | терминальный писатель: шаблон при исчерпанном бюджете |

### (c) Постправка вывода — удаляется после замены

| Модуль | Классы (`file:line`) | Что правит | Замена | Вызов сегодня |
|---|---|---|---|---|
| `attribution.py` | `AttributionPolicy:49` | переписывает ложные «в этой сессии» по origin памяти | метка происхождения в блоке `KNOWN FACTS` + правило промпта; до замены — tripwire с метрикой | `formatter/parsing.py:229` |
| `dialog_correction.py` | `CorrectionSignal:24`, `DialogCorrectionPolicy:38` | token-overlap («та же тема, другое значение») вырезает прошлые реплики и acks | сигнал из memory/extractor («слот X обновлён Y») вместо сходства токенов; санация контекста (I4/I5) остаётся гарантией | `agent_bridge.py:48`, `nodes.py:164`, `nodes.py:797`, `writer.py:518`, `selectors.py:138` |
| `mechanical_restructure.py` | `MechanicalRestructureDecision:45`, `MechanicalRestructurePolicy:52` | переразметка блоков: список↔kv, инвентарь↔шаги | structured `ContentDocument` из писателя: форма приходит блоками, а не чинится после | `formatter/parsing.py:261-266`, `formatter/stream_paint.py:31` |
| `meta_answer.py` | `MetaAnswerVerdict:63`, `MetaAnswerPolicy:72` | заменяет «отчёт о машинерии» шаблоном | остаётся tripwire (I20): метрика + `requires_review`, второй писатель не создаётся | `nodes.py:1726` (`_gate_meta_answer`), `writer.py:184` |
| `motive_attribution.py` | `MotiveEdit:73`, `MotiveAttributionPolicy:86` | вырезает предложение с выдуманным мотивом | промпт + eval (рубрика «не приписывай мотив»); поле структуры, если понадобится | `formatter/parsing.py:148` |
| `presentation_icons.py` | `PresentationIconPolicy:76` | наливает иконки и режет chrome по плотности | иконка как поле блока в structured-выводе (`IconToken`), рендер без пост-эвристики | `formatter/parsing.py:173`, `formatter/stream_paint.py:33` |
| `rewrite_voice.py` | `RewriteVoicePolicy:74` | угадывает, чья речь в `rewritten_query` (пользователь/ассистент) | поле `voice` в `ContinuationWire` (`continuation/schema.py`) + промпт; проверка авторства остаётся как валидатор поля | `continuation/parsing.py:79` |
| `section_labels.py` | `SectionLabelsPolicy:83` | восстанавливает заголовки внутри одного абзаца | писатель отдаёт секции блоками (контракт формы), а не абзацем с «лидами» | `formatter/parsing.py:171` |
| `slot_answer.py` | `SlotAnswer:102`, `SlotAnswerPolicy:110` | распознаёт короткий ответ как значение слота по форме вопроса | structured-захват слота в extract'е (ADR 0019) при известном открытом вопросе | `intent_graph_runner.py:777` |

## Что остаётся по факту (не удалять)

`InternalVocabularyPolicy` (leak внутренней номенклатуры), `WorkerProsePolicy` (JSON-bleed),
`UntrustedContentPolicy`, `VisionPolicy`, `DocumentPartsPolicy` (функции), retention,
`MemoryNamespacePolicy`, `ResponseCacheKeyPolicy`, `TurnBudget`/`HopBudgetPolicy`,
`RepeatGuard`, все leak/security-guard'ы и все измерения (`GroundedAnswerPolicy`,
`RewriteCoveragePolicy`, `Constitution`, `CriticVerdict`). Это гарантии, а не язык.

## KPI «доля шаблонных ответов»

Источник — существующая метрика `palatium_answer_writer_total{owner,reason}` (`040`: новое
имя не вводим). Знаменатель — все ходы; числитель — ходы, где ответ закрыт
детерминированным писателем/шаблоном (`writer=deterministic` и `reason` из бюджетного или
tripwire-пути). Цель — единицы процентов на разговорных `task_kind`
(`social_conversation`, `identity_question`, `capability_discovery`). Запись и порог — в
`docs/slo.md` (Slice 6), здесь только определение.

## Порядок удаления (каждый шаг — отдельный PR)

1. **Prompt + eval, затем удаление** — `MotiveAttributionPolicy`, `AttributionPolicy`:
   сначала правило в промпте/проvenance-метке и eval-кейс, доказывающий, что постправка
   больше не срабатывает (ноль срабатываний на golden), потом удаление класса и его вызова.
2. **Демоут, не удаление** — `MetaAnswerPolicy`: остаётся tripwire (метрика, `requires_review`),
   перестаёт быть вторым писателем (это уже так после Slice 2).
3. **Контракт формы** — `MechanicalRestructurePolicy`, `PresentationIconPolicy`,
   `SectionLabelsPolicy`: форма и иконки приходят структурой; удаление после того, как
   golden-кейсы формы зелёные без постобработки.
4. **Сигнал вместо эвристики** — `DialogCorrectionPolicy`, `SlotAnswerPolicy`:
   удаление после того, как сигнал приходит из памяти/extractor'а и покрыт eval'ом.
5. **Поле вместо угадывания** — `RewriteVoicePolicy`: удаление после появления `voice` в
   `ContinuationWire` и валидатора поля.
6. **Модель вместо списков** — (b): `AddressFormalityPolicy`, `FileReferencePolicy`,
   `PendingFileChoicePolicy`, `MemoryMutationPolicy`, `ExtractAdmissionPolicy`,
   `PhaticOpening`: детерминированная часть сжимается до валидации предложенного моделью
   значения и до отказа/карточки при неоднозначности.

Ни один шаг не ослабляет гейты (I12): удаление допускается только после зелёного eval'а,
доказывающего, что гарантию теперь держит структура/модель, а не постправка.

## ПРОВЕРИТЬ (file:line — что именно проверить перед удалением)

- `src/palatium_ai/application/agents/formatter/parsing.py:148` — `MotiveAttributionPolicy.strip`:
  есть ли в структуре писателя поле, куда переносится запрет мотива, или нужен только промпт.
- `src/palatium_ai/application/agents/formatter/parsing.py:229` — `AttributionPolicy.rewrite_false_current_session`:
  доступен ли origin памяти в блоке `KNOWN FACTS` на этом шаге (иначе сначала метка, потом удаление).
- `src/palatium_ai/application/orchestration/nodes.py:1726` — `MetaAnswerPolicy.evaluate`:
  подтвердить, что после Slice 2 это единственный вызов и он только заменяет утёкший ответ.
- `src/palatium_ai/application/agents/formatter/parsing.py:261-266` и `stream_paint.py:31` —
  `MechanicalRestructurePolicy`: какие golden-кейсы формы упадут без постобработки.
- `src/palatium_ai/application/agents/formatter/parsing.py:171` — `SectionLabelsPolicy.apply`:
  проверить, что писатель уже умеет отдавать секции блоками (иначе это замена контракта, не удаление).
- `src/palatium_ai/application/agents/formatter/parsing.py:173` и `stream_paint.py:33` —
  `PresentationIconPolicy`: есть ли `IconToken` в структуре блока или иконки только пост-фактум.
- `src/palatium_ai/application/services/intent_graph_runner.py:777` — `SlotAnswerPolicy.resolve`:
  проверить, что extractor получает открытый вопрос слота (иначе сигнал неоткуда взять).
- `src/palatium_ai/application/orchestration/agent_bridge.py:48`, `nodes.py:164`, `nodes.py:797`,
  `writer.py:518`, `selectors.py:138` — `DialogCorrectionPolicy`: какие из пяти вызовов
  санация контекста (остаётся), а какие — рендер ответа (заменяется сигналом).
- `src/palatium_ai/application/agents/context_enricher/continuation/parsing.py:79` —
  `RewriteVoicePolicy.detect`: подтвердить, что `ContinuationWire` можно расширить полем `voice`
  без нарушения строгой схемы.
- `src/palatium_ai/application/services/turn_state_service.py:139` — `AddressFormalityPolicy.detect`:
  где появится поле модели (`address_formality` в `IntentClassificationWire` или отдельный
  сигнал) и кто пишет `TurnState.address_formality`.
- `src/palatium_ai/application/services/turn_state_service.py:86`, `execution_planner.py:125`,
  `attachment_reference_resolver.py:100/123/285`, `intent_graph_runner.py:683/1050`,
  `intent_hitl_flow.py:1102` — `FileReferencePolicy`: какие из вызовов держат гарантию
  «не угадывать id», а какие — лексический скоринг.
- `src/palatium_ai/application/services/memory_mutation.py:135/183/271/276` и
  `session_scratchpad.py:116/137` — `MemoryMutationPolicy`: где нужен id из recall,
  а где допустимо структурное сравнение ключа.
- `src/palatium_ai/application/orchestration/writer.py:446` — `decide_greeting`: подтвердить,
  что живой social-ход идёт мимо (Slice 2), и политика вызывается только терминальным писателем.
